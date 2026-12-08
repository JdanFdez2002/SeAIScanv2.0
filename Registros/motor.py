"""Servicio de registros para la interfaz independiente y Principal."""
import csv
import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from Compartido.identificadores import Candidato, Clase, Validacion
from Compartido.integracion import ContextoIntento, ReferenciaVerificada, TrazaIntento
from Compartido.registros import FiltrosRegistros
from Configuracion import registros as configuracion
from Registros.almacen import Almacen, ahora, destino_atomico, ruta_evidencia, serializar
from Registros.evaluacion import EvaluacionCampo
from Registros.registro_principal import RegistroPrincipal
from Registros.seleccion import TIPOS_CAMION, agrupar, codigo_vigente, lectura_incluida

IMAGENES = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".ppm", ".pgm"}
ESTADOS = ("vigente", "obsoleta", "descartada")


def _texto(valor):
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError("Se requiere texto no vacío.")
    return valor


def _confianza(valor):
    if valor is not None and (type(valor) not in (int, float) or not 0 <= valor <= 1):
        raise ValueError("La confianza OCR debe estar entre 0 y 1.")
    return valor


def _utc(fecha):
    return fecha.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _intervalo(f):
    if f.desde and f.hasta and f.desde > f.hasta:
        raise ValueError("La fecha inicial es posterior a la final.")
    minimo = _confianza(f.confianza_min)
    maximo = _confianza(f.confianza_max)
    if minimo is not None and maximo is not None and minimo > maximo:
        raise ValueError("La confianza mínima supera la máxima.")
    inicio = _utc(datetime.combine(f.desde, time.min)) if f.desde else None
    fin = _utc(datetime.combine(f.hasta + timedelta(days=1), time.min)) if f.hasta else None
    return inicio, fin


def _adjunto(repo, lectura, rol, ruta):
    ruta = Path(ruta)
    if ruta.suffix.lower() not in IMAGENES:
        raise ValueError(f"Formato de imagen no admitido: {ruta.name}")
    clave, relativa = repo.archivar(ruta)
    repo.evidencia(lectura, rol, ruta.name, clave, None)
    return relativa


def _sesion_alta(repo, sesion_id, asociar_activa):
    if sesion_id is not None:
        repo.coleccion("sesion", sesion_id)
        return sesion_id
    return repo.activa() if asociar_activa else None


def _preparar_evidencias(repo, candidato, base):
    # Cada región sigue apuntando a su archivo. La copia privada del candidato puede portarse con la BD.
    evidencias = candidato["evidencias"]
    if not isinstance(evidencias, (list, tuple)) or not evidencias:
        raise ValueError("El candidato carece de evidencias textuales.")
    adjuntos = {}
    for evidencia in evidencias:
        _texto(evidencia["texto_original"])
        for region in evidencia["regiones"]:
            archivo = region["archivo"]
            if not isinstance(archivo, str):
                raise ValueError("La ruta de origen debe ser texto.")
            if not archivo:
                continue
            fuente = base / archivo
            nombre = fuente.name
            clave = None
            relativa = None
            if fuente.suffix.lower() in IMAGENES:
                if fuente.is_file():
                    clave, relativa = repo.archivar(fuente)
                adjuntos[("original", nombre, clave, ())] = None
                limites = tuple(region.get("limites") or ())
                if limites:
                    if (len(limites) != 4 or any(type(v) is not int for v in limites)
                            or min(limites[:2]) < 0 or limites[2] <= limites[0] or limites[3] <= limites[1]):
                        raise ValueError("Límites de recorte inválidos.")
                    adjuntos[("recorte", nombre, clave, limites)] = None
            region["archivo"] = relativa or nombre
    return adjuntos


class MotorRegistros:
    def __init__(self, carpeta=None, *, ambito="operacion"):
        if ambito == "laboratorio" and carpeta is None:
            raise ValueError("Indique la carpeta de datos técnicos.")
        self._almacen = Almacen(configuracion.cargar() if carpeta is None else carpeta, ambito=ambito)
        self._ambito = ambito
        self.evaluacion = EvaluacionCampo(self, self._almacen) if ambito == "laboratorio" else None

    @property
    def carpeta(self):
        return self._almacen.carpeta

    def registro_desde_principal(self, destino):
        if self._ambito != "operacion":
            raise ValueError("El origen del registro debe ser operativo.")
        return RegistroPrincipal(self._almacen, destino)

    def iniciar_intento(self, contexto: ContextoIntento, fuente: str, traza: TrazaIntento, *, abrir_inspeccion=False):
        if contexto.evaluacion is not None and self.evaluacion is None:
            raise ValueError("El plan de evaluación requiere el almacén técnico.")
        intento = uuid4().hex
        with self._almacen.transaccion(escribir=True) as repo:
            sesion = _sesion_alta(repo, contexto.inspeccion_id, contexto.asociar_activa)
            if sesion is None and abrir_inspeccion:
                sesion = repo.activa() or repo.crear_coleccion("sesion", "Camión")
            repo.db.execute("""INSERT INTO intentos(id,jornada,objetivo,sesion_id,sesion_original_id,inicio,fuente,estado,traza)
                VALUES (?,?,?,?,?,?,?,'en curso',?)""", (intento, contexto.jornada_id, contexto.objetivo_id,
                sesion, sesion, ahora(), fuente, serializar(asdict(traza))))
            if contexto.evaluacion is not None:
                self.evaluacion.inscribir_captura(repo, intento, contexto)
            repo.intentos_modificados.append(intento)
        return intento, sesion

    def panel_camiones(self, sesion_id=None):
        with self._almacen.transaccion() as repo:
            return self._panel_camiones(repo, sesion_id)

    @staticmethod
    def _panel_camiones(repo, sesion_id):
        sesiones = repo.colecciones("sesion") if sesion_id is None else [repo.coleccion("sesion", sesion_id)]
        condicion = "r.sesion_id IS NOT NULL" if sesion_id is None else "r.sesion_id=?"
        filas = repo.filas(f"""SELECT r.*, i.objetivo, i.jornada, s.incluida
            FROM resumen r LEFT JOIN lecturas_intento li ON li.lectura_id=r.id
            LEFT JOIN intentos i ON i.id=li.intento_id LEFT JOIN seleccion_camion s ON s.lectura_id=r.id
            WHERE {condicion} ORDER BY r.id""", () if sesion_id is None else (sesion_id,))
        return sesiones, agrupar(filas)

    def exportar_operacion(self, ruta, inspecciones, *, incluir_pendientes=True):
        ids = tuple(dict.fromkeys(inspecciones))
        destino = self._almacen.destino_salida(ruta)
        if not ids or destino.suffix.lower() != ".json":
            raise ValueError("Seleccione inspecciones y un destino JSON.")
        salida = []
        with self._almacen.transaccion() as repo:
            for id_ in ids:
                (sesion,), grupos = self._panel_camiones(repo, id_)
                seleccion = [{"tipo": g["tipo"], "codigo": g["codigo"]} for g in grupos if g["seleccionada"]]
                datos = {campo: sesion[campo] for campo in ("id", "nombre", "inicio", "fin")}
                datos["identificadores"] = seleccion
                if incluir_pendientes:
                    datos["pendientes"] = [{"tipo": g["tipo"], "codigo": None}
                                          for g in grupos if g["codigo_pendiente"] and not g["rechazada"]]
                salida.append(datos)
        with destino_atomico(destino) as temporal:
            temporal.write_text(json.dumps({"version": 1, "inspecciones": salida},
                                           ensure_ascii=False, indent=2), encoding="utf-8")
        return len(salida)

    def seleccionar_camion(self, ids, sesion, incluir, *, tipo=None):
        if tipo is not None and (not incluir or tipo not in TIPOS_CAMION):
            raise ValueError("Seleccione un tipo de identificador del camión.")
        with self._almacen.transaccion(escribir=True) as repo:
            if self._almacen.observador and sesion is not None:
                _, grupos = self._panel_camiones(repo, sesion)
                repo.sugerencias_seleccion = {i: g["sugerida"] for g in grupos for i in g["ids"]}
            for lectura in dict.fromkeys(ids):
                fila = repo.lectura(lectura)
                if sesion is None or fila["sesion_id"] != sesion:
                    raise ValueError("Cambió la inspección de la lectura. Actualice el panel.")
                if incluir and (not fila["codigo"].strip() or (tipo or fila["tipo"]) not in TIPOS_CAMION):
                    raise ValueError("Indique el código y su tipo antes de seleccionarlo.")
                if tipo is not None and fila["tipo"] != tipo:
                    self._corregir(repo, lectura, fila["codigo"], tipo, "")
                self._seleccionar(repo, lectura, sesion, incluir)

    @staticmethod
    def _seleccionar(repo, lectura, sesion, incluir):
        if incluir:
            repo.modificar(lectura, {"estado": "vigente"}, "restaurada para el camión")
        previo = repo.db.execute("SELECT incluida FROM seleccion_camion WHERE lectura_id=?", (lectura,)).fetchone()
        if previo is not None and bool(previo[0]) == incluir:
            return
        repo.db.execute("""INSERT INTO seleccion_camion VALUES (?,?)
            ON CONFLICT(lectura_id) DO UPDATE SET incluida=excluded.incluida""", (lectura, int(incluir)))
        repo.anotar("lectura", lectura, "selección para el camión",
                    antes={"incluida": previo[0] if previo else None},
                    despues={"incluida": incluir, "sesion_id": sesion})

    def archivar_foto_intento(self, intento_id, ruta, fecha, *, origen_fecha="aportada", traza=None):
        """Fija una única captura y asigna su ordinal dentro de la jornada y objetivo."""
        ruta = Path(ruta)
        if origen_fecha not in ("ingreso", "aportada"):
            raise ValueError("Origen de fecha desconocido.")
        if ruta.suffix.lower() not in IMAGENES:
            raise ValueError(f"Formato de imagen no admitido: {ruta.name}")
        with self._almacen.transaccion(escribir=True) as repo:
            intento = repo.intento(intento_id)
            if intento["archivo"] is not None:
                raise ValueError("El intento ya tiene una fotografía.")
            if self.evaluacion is not None:
                self.evaluacion.exigir_traza_abierta(repo, intento_id)
            clave, relativa = repo.archivar(ruta)
            numero = repo.db.execute("""SELECT coalesce(max(numero),0)+1 FROM intentos
                WHERE jornada=? AND objetivo=?""", (intento["jornada"], intento["objetivo"])).fetchone()[0]
            repo.db.execute("UPDATE intentos SET archivo=?, fecha_foto=?, origen_fecha=?, numero=? WHERE id=?",
                            (clave, _utc(fecha), origen_fecha, numero, intento_id))
            if self.evaluacion is not None:
                self.evaluacion.numerar_captura(repo, intento_id)
            if traza is not None and (self.evaluacion or self._almacen.observador):
                repo.db.execute("UPDATE intentos SET traza=? WHERE id=?", (serializar(asdict(traza)), intento_id))
            repo.intentos_modificados.append(intento_id)
        return self.ruta_evidencia(relativa), numero

    def guardar_traza(self, intento_id, traza: TrazaIntento, estado):
        if estado not in ("en curso", "finalizado", "con incidencias"):
            raise ValueError("Estado del intento desconocido.")
        with self._almacen.transaccion(escribir=True) as repo:
            if self.evaluacion is not None:
                self.evaluacion.exigir_traza_abierta(repo, intento_id)
            if not repo.db.execute("UPDATE intentos SET traza=?,estado=? WHERE id=?",
                                   (serializar(asdict(traza)), estado, intento_id)).rowcount:
                raise ValueError(f"No existe el intento {intento_id}.")

            if self.evaluacion is not None and estado != "en curso":
                self.evaluacion.fijar_sugerencias(repo, intento_id)
            repo.intentos_modificados.append(intento_id)

    def listar_intentos(self, jornada_id, objetivo_id):
        with self._almacen.transaccion() as repo:
            if self.evaluacion is not None:
                return repo.filas("""SELECT i.id,e.numero,i.sesion_id,i.inicio,i.estado
                    FROM evaluaciones_captura e JOIN intentos i ON i.id=e.intento
                    WHERE i.jornada=?1 AND e.objetivo=?2 AND e.evaluado
                    UNION ALL SELECT i.id,i.numero,i.sesion_id,i.inicio,i.estado FROM intentos i
                    WHERE i.jornada=?1 AND i.objetivo=?2 AND NOT EXISTS
                    (SELECT 1 FROM capturas_campo c WHERE c.intento=i.id) ORDER BY inicio,id""",
                    (jornada_id, objetivo_id))
            return repo.filas("""SELECT id,numero,sesion_id,inicio,estado FROM intentos
                WHERE jornada=? AND objetivo=? ORDER BY inicio,rowid""", (jornada_id, objetivo_id))

    def detalle_intento(self, intento_id):
        with self._almacen.transaccion() as repo:
            intento = repo.intento(intento_id, con_traza=True)
            intento["traza"] = json.loads(intento["traza"])
            intento["lecturas"] = repo.filas("""SELECT lectura_id,candidato,recorte FROM lecturas_intento
                WHERE intento_id=? ORDER BY lectura_id""", (intento_id,))
            if self.evaluacion is not None:
                intento["objetivos"] = repo.filas("SELECT * FROM evaluaciones_captura WHERE intento=?", (intento_id,))
            return intento

    def evidencia_intento(self, intento_id, sesion):
        """Carga la traza y las lecturas de la inspección solicitada para una captura."""
        with self._almacen.transaccion() as repo:
            intento = repo.intento(intento_id, con_traza=True)
            intento["traza"] = json.loads(intento["traza"])
            intento["lecturas"] = repo.filas("""SELECT r.id,r.codigo,r.tipo,r.instante,li.candidato,li.recorte
                FROM lecturas_intento li JOIN resumen r ON r.id=li.lectura_id
                WHERE li.intento_id=? AND r.sesion_id=? ORDER BY r.id""", (intento_id, sesion))
            if intento["sesion_id"] != sesion and not intento["lecturas"]:
                raise ValueError("La captura ya no está vinculada a esta inspección.")
            for lectura in intento["lecturas"]:
                lectura["codigo"] = codigo_vigente(lectura["codigo"], lectura["tipo"])
            return intento

    def evidencias_inspeccion(self, sesion):
        with self._almacen.transaccion() as repo:
            intentos = repo.filas("""SELECT i.id,i.numero,i.fecha_foto,i.inicio,i.estado,COUNT(l.id) AS lecturas
                FROM intentos i LEFT JOIN lecturas_intento li ON li.intento_id=i.id
                LEFT JOIN lecturas l ON l.id=li.lectura_id AND l.sesion_id=?
                GROUP BY i.id HAVING i.sesion_id=? OR COUNT(l.id)>0 ORDER BY i.inicio DESC""", (sesion, sesion))
            lecturas = repo.filas("""SELECT r.id,r.codigo,r.tipo,r.instante FROM resumen r
                WHERE r.sesion_id=? AND NOT EXISTS (SELECT 1 FROM lecturas_intento WHERE lectura_id=r.id)
                ORDER BY r.instante DESC,r.id DESC""", (sesion,))
            for lectura in lecturas:
                lectura["codigo"] = codigo_vigente(lectura["codigo"], lectura["tipo"])
        return intentos, lecturas

    def registrar_referencia(self, referencia: ReferenciaVerificada):
        if self._ambito != "laboratorio":
            raise ValueError("Las referencias verificadas corresponden al almacén de Laboratorio.")
        with self._almacen.transaccion(escribir=True) as repo:
            repo.verificar(referencia)

    def referencias(self, jornada_id, objetivo_id):
        with self._almacen.transaccion() as repo:
            campos = ",estado,intento" if self.evaluacion is not None else ""
            filas = repo.filas(f"""SELECT instante,operador,codigos{campos} FROM verificaciones
                WHERE jornada=? AND objetivo=? ORDER BY id""", (jornada_id, objetivo_id))
            for fila in filas:
                fila["codigos"] = json.loads(fila["codigos"])
            return filas

    def guardar_resultados(self, candidatos: Iterable[Candidato], *, carpeta_fuentes=None,
                           fecha: datetime | None = None, asociar_activa=True,
                           intento_id=None, indice_inicial=0) -> list[int]:
        """Guarda un iterable de Candidato en una transacción y devuelve sus IDs en orden."""
        base = Path(carpeta_fuentes or Path.cwd())
        with self._almacen.transaccion(escribir=True) as repo:
            return self._guardar(repo, (asdict(c) for c in candidatos), base, fecha, asociar_activa,
                                 intento_id=intento_id, indice_inicial=indice_inicial)

    def importar_json(self, ruta, *, carpeta_fuentes=None, fecha=None, asociar_activa=True):
        ruta = Path(ruta)
        contenido = ruta.read_bytes()
        datos = json.loads(contenido.decode("utf-8-sig"))
        if (not isinstance(datos, dict) or type(datos.get("version")) is not int or datos["version"] != 1
                or not isinstance(datos.get("candidatos"), list)):
            raise ValueError("Se esperaba un informe de Identificadores versión 1 con una lista de candidatos.")
        firma = hashlib.sha256(contenido).hexdigest()
        with self._almacen.transaccion(escribir=True) as repo:
            previos = repo.iniciar_importacion(firma)
            if previos is not None:
                return previos
            return self._guardar(repo, datos["candidatos"], Path(carpeta_fuentes or ruta.parent),
                                 fecha, asociar_activa, firma)

    def _guardar(self, repo, candidatos, base, fecha, asociar_activa, firma=None, *,
                 intento_id=None, indice_inicial=0):
        ids = []
        instante = _utc(fecha) if fecha is not None else ahora()
        origen_fecha = "aportada" if fecha else "ingreso"
        if intento_id is None:
            sesion = _sesion_alta(repo, None, asociar_activa)
        else:
            intento = repo.intento(intento_id)
            if intento["foto"] is None:
                raise ValueError("El intento carece de fotografía.")
            sesion, instante, origen_fecha = intento["sesion_id"], intento["fecha_foto"], intento["origen_fecha"]
        for indice, c in enumerate(candidatos, 1):
            try:
                adjuntos = _preparar_evidencias(repo, c, base)
                metodos = {r.get("metodo") for e in c["evidencias"] for r in e["regiones"]}
                datos = dict(instante=instante, origen_fecha=origen_fecha,
                             original=c["evidencias"][0]["texto_original"],
                             normalizado=codigo_vigente(_texto(c["texto_normalizado"]), c["clase"]),
                             tipo=Clase(c["clase"]).value, confianza=_confianza(c["confianza_ocr"]),
                             validacion=Validacion(c["validacion"]).value, candidato=serializar(c),
                             sesion_id=sesion, importacion=firma,
                             origen="manual" if metodos == {"Manual"} else "automática", motivo_fallo=None)
                id_ = repo.insertar_lectura(datos)
                if intento_id is not None:
                    repo.enlazar_intento(id_, intento_id, candidato=indice_inicial + indice - 1)
                for rol, nombre, clave, limites in adjuntos:
                    repo.evidencia(id_, rol, nombre, clave, limites)
                repo.anotar("lectura", id_, "alta de Identificadores", despues={"sesion_id": sesion})
                revision = c.get("revision")
                if revision is not None:
                    self._corregir(repo, id_, revision["texto"], revision["clase"], revision["motivo"])
                ids.append(id_)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Candidato {indice} inválido: {exc}") from exc
        return ids

    def guardar_manual(self, original, tipo, *, normalizado=None, validacion=Validacion.REVISION,
                       confianza=None, fecha=None, foto=None, recorte=None, asociar_activa=True, sesion_id=None,
                       intento_id=None):
        with self._almacen.transaccion(escribir=True) as repo:
            return self._guardar_manual(repo, original, tipo, normalizado=normalizado, validacion=validacion,
                                        confianza=confianza, fecha=fecha, foto=foto, recorte=recorte,
                                        asociar_activa=asociar_activa, sesion_id=sesion_id, intento_id=intento_id)

    def _guardar_manual(self, repo, original, tipo, *, normalizado=None, validacion=Validacion.REVISION,
                        confianza=None, fecha=None, foto=None, recorte=None, asociar_activa=True, sesion_id=None,
                        intento_id=None):
        _texto(original)
        if normalizado is None:
            normalizado = original.strip() if tipo == Clase.PATENTE else original.strip().upper()
        return self._insertar_individual(
            repo, original, codigo_vigente(_texto(normalizado), tipo),
            tipo, validacion, confianza, fecha, foto, recorte, asociar_activa, sesion_id, motivo_fallo=None,
            intento_id=intento_id,
        )

    def guardar_pendiente(self, tipo, motivo, *, foto=None, fecha=None, recorte=None,
                          texto_original="", confianza=None, asociar_activa=True, sesion_id=None,
                          intento_id=None, indice_recorte=None, limites=None):
        """Registra un intento automático sin código y devuelve el ID de la lectura."""
        if (foto is None and intento_id is None) or not isinstance(texto_original, str):
            raise ValueError("Indique la fotografía original y, si existe, el texto OCR.")
        with self._almacen.transaccion(escribir=True) as repo:
            return self._insertar_individual(repo, texto_original, "", tipo, Validacion.REVISION, confianza,
                                             fecha, foto, recorte, asociar_activa, sesion_id,
                                             motivo_fallo=_texto(motivo).strip(), intento_id=intento_id,
                                             indice_recorte=indice_recorte, limites=limites)

    def _insertar_individual(self, repo, original, normalizado, tipo, validacion, confianza, fecha, foto,
                             recorte, asociar_activa, sesion_id, *, motivo_fallo, intento_id=None,
                             indice_recorte=None, limites=None):
        origen_fecha = "aportada" if fecha else "ingreso"
        if intento_id is not None:
            intento = repo.intento(intento_id)
            if intento["foto"] is None:
                raise ValueError("El intento carece de fotografía.")
            sesion = intento["sesion_id"]
            foto = self.ruta_evidencia(intento["foto"])
            fecha = datetime.fromisoformat(intento["fecha_foto"])
            origen_fecha = intento["origen_fecha"]
        else:
            sesion = _sesion_alta(repo, sesion_id, asociar_activa)
        pendiente = motivo_fallo is not None
        id_ = repo.insertar_lectura(dict(instante=_utc(fecha) if fecha else ahora(),
            origen_fecha=origen_fecha, original=original,
            normalizado=normalizado,
            tipo=Clase(tipo).value, confianza=_confianza(confianza), validacion=Validacion(validacion).value,
            candidato=None, sesion_id=sesion, importacion=None, motivo_fallo=motivo_fallo,
            origen="automática" if pendiente else "manual"))
        if intento_id is not None:
            repo.enlazar_intento(id_, intento_id, recorte=indice_recorte)
            if limites:
                repo.evidencia(id_, "recorte", foto.name, intento["archivo"], limites)
        for rol, ruta in (("original", foto), ("recorte", recorte)):
            if ruta is not None:
                _adjunto(repo, id_, rol, ruta)
        repo.anotar("lectura", id_, "alta pendiente" if pendiente else "alta manual",
                    despues={"sesion_id": sesion}, motivo=motivo_fallo or "")
        return id_

    def adjuntar(self, id_, rol, ruta):
        if rol not in ("original", "recorte"):
            raise ValueError("Seleccione original o recorte.")
        with self._almacen.transaccion(escribir=True) as repo:
            repo.lectura(id_)
            relativa = _adjunto(repo, id_, rol, ruta)
            repo.anotar("lectura", id_, "adjuntar evidencia", despues={"rol": rol, "ruta": relativa})

    def listar(self, filtros=FiltrosRegistros(), *, codigo_pendiente=None):
        with self._almacen.transaccion() as repo:
            filas = repo.listar(filtros, *_intervalo(filtros), codigo_pendiente=codigo_pendiente, con_seleccion=True)
            for fila in filas:
                fila["protegida"] = lectura_incluida(fila)
                del fila["incluida"]
            return filas

    def detalle(self, id_):
        with self._almacen.transaccion() as repo:
            return repo.detalle(id_)

    def ruta_evidencia(self, relativa):
        return ruta_evidencia(self.carpeta, relativa)

    def corregir(self, id_, codigo, tipo, motivo="", *, incluir_en_camion=False):
        with self._almacen.transaccion(escribir=True) as repo:
            lectura = repo.lectura(id_)
            if lectura["codigo_pendiente"]:
                self._completar(repo, id_, codigo, tipo, motivo)
            else:
                self._corregir(repo, id_, codigo, tipo, motivo)
            if incluir_en_camion and lectura["sesion_id"] is not None and tipo in TIPOS_CAMION:
                self._seleccionar(repo, id_, lectura["sesion_id"], True)

    def completar_pendiente(self, id_, codigo, *, tipo=None, motivo=""):
        """Completa un intento fallido sin cambiar su sesión ni su evidencia."""
        with self._almacen.transaccion(escribir=True) as repo:
            self._completar(repo, id_, codigo, tipo, motivo)

    @staticmethod
    def _completar(repo, id_, codigo, tipo, motivo):
        lectura = repo.lectura(id_)
        if not lectura["codigo_pendiente"]:
            raise ValueError("La lectura ya tiene un código o no corresponde a un intento pendiente.")
        tipo = Clase(tipo if tipo is not None else lectura["tipo"]).value
        cambios = {"codigo": codigo_vigente(_texto(codigo).strip(), tipo), "tipo": tipo}
        repo.modificar(id_, cambios, "completada manualmente", (motivo or "").strip())

    @staticmethod
    def _corregir(repo, id_, codigo, tipo, motivo):
        cambios = {"codigo": codigo_vigente(_texto(codigo).strip(), tipo), "tipo": Clase(tipo).value}
        return repo.modificar(id_, cambios, "corrección manual", (motivo or "").strip(),
                              confirmar=True, codigo_ingresado=codigo)

    def cambiar_estado(self, ids, estado, motivo=""):
        if estado not in ESTADOS:
            raise ValueError("Estado de lectura desconocido.")
        with self._almacen.transaccion(escribir=True) as repo:
            for id_ in ids:
                repo.modificar(id_, {"estado": estado}, "cambio de estado", motivo)

    def lecturas_eliminables(self, ids):
        """Devuelve las lecturas que se pueden ofrecer para eliminación individual."""
        with self._almacen.transaccion() as repo:
            return self._lecturas_eliminables(repo, ids)

    @staticmethod
    def _lecturas_eliminables(repo, ids):
        return [fila["id"] for fila in repo.lecturas_con_seleccion(tuple(ids)) if not lectura_incluida(fila)]

    def eliminar_lecturas(self, ids):
        """Elimina las lecturas no protegidas y devuelve el total y las rutas que no pudieron retirarse."""
        with self._almacen.transaccion(escribir=True) as repo:
            ids = self._lecturas_eliminables(repo, ids)
            if not ids:
                return 0, []
            rutas = repo.retirar_archivos_huerfanos(repo.eliminar_lecturas(ids))
        return len(ids), self._almacen.retirar_evidencias(rutas)

    def eliminar_inspecciones(self, ids):
        """Devuelve los totales de inspecciones, lecturas y rutas que no se pudieron retirar."""
        ids = tuple(dict.fromkeys(ids))
        with self._almacen.transaccion(escribir=True) as repo:
            for id_ in ids:
                repo.coleccion("sesion", id_)
            lecturas, archivos = repo.eliminar_inspecciones(ids)
            rutas = repo.retirar_archivos_huerfanos(archivos)
        return len(ids), lecturas, self._almacen.retirar_evidencias(rutas)

    def colecciones(self, entidad):
        with self._almacen.transaccion() as repo:
            return repo.colecciones(entidad)

    def historial_coleccion(self, entidad, id_):
        with self._almacen.transaccion() as repo:
            repo.coleccion(entidad, id_)
            return repo.historial(entidad, id_)

    def iniciar_sesion(self, nombre):
        with self._almacen.transaccion(escribir=True) as repo:
            if repo.activa() is not None:
                raise ValueError("Finalice la sesión activa antes de iniciar otra.")
            return repo.crear_coleccion("sesion", _texto(nombre).strip())

    def editar_sesion(self, id_, nombre):
        with self._almacen.transaccion(escribir=True) as repo:
            repo.actualizar_sesion(id_, "nombre", _texto(nombre).strip(), "edición")

    def finalizar_sesion(self, id_):
        with self._almacen.transaccion(escribir=True) as repo:
            if repo.coleccion("sesion", id_)["fin"] is None:
                repo.actualizar_sesion(id_, "fin", ahora(), "cierre")

    def reabrir_sesion(self, id_):
        with self._almacen.transaccion(escribir=True) as repo:
            if repo.activa() not in (None, id_):
                raise ValueError("Finalice la sesión activa antes de reabrir otra.")
            repo.actualizar_sesion(id_, "fin", None, "reapertura")

    def crear_grupo(self, nombre, ids):
        ids = list(ids)
        if not ids:
            raise ValueError("Seleccione las lecturas que desea agrupar.")
        with self._almacen.transaccion(escribir=True) as repo:
            grupo = repo.crear_coleccion("grupo", _texto(nombre).strip())
            for id_ in ids:
                repo.modificar(id_, {"grupo_id": grupo}, "agrupación manual")
            return grupo

    def vincular(self, ids, entidad, destino):
        campo = {"sesion": "sesion_id", "grupo": "grupo_id"}[entidad]
        with self._almacen.transaccion(escribir=True) as repo:
            if destino is not None:
                repo.coleccion(entidad, destino)
            for id_ in ids:
                repo.modificar(id_, {campo: destino}, "cambio de asociación")

    def sugerir(self, id_, minutos=5):
        if minutos < 0:
            raise ValueError("El intervalo debe ser positivo o cero.")
        margen = timedelta(minutes=minutos)
        with self._almacen.transaccion() as repo:
            ancla = repo.lectura(id_)
            fecha = datetime.fromisoformat(ancla["instante"])
            filas = repo.listar(FiltrosRegistros(estado="vigente"), _utc(fecha - margen),
                                _utc(fecha + margen + timedelta(microseconds=1)))
            return [f for f in filas if f["id"] != id_ and f["grupo_id"] is None]

    def exportar(self, ruta, filtros=FiltrosRegistros(), *, codigo_pendiente=None):
        destino = self._almacen.destino_salida(ruta)
        formato = destino.suffix.lower()
        if formato not in (".json", ".csv"):
            raise ValueError("Seleccione un archivo CSV o JSON.")
        with self._almacen.transaccion() as repo, destino_atomico(destino) as tmp:
            filas = repo.listar(filtros, *_intervalo(filtros), codigo_pendiente=codigo_pendiente)
            if formato == ".json":
                with tmp.open("w", encoding="utf-8") as f:
                    json.dump({"version_registros": 1, "lecturas": [repo.detalle(r["id"]) for r in filas]},
                              f, ensure_ascii=False, indent=2)
            else:
                campos = ("id", "instante", "origen_fecha", "tipo", "tipo_original", "texto_original",
                          "texto_normalizado", "codigo", "confianza_ocr", "validacion", "estado",
                          "sesion_id", "sesion", "grupo_id", "grupo", "evidencias",
                          "origen", "modo", "codigo_pendiente", "motivo_fallo")
                with tmp.open("w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.DictWriter(f, campos)
                    writer.writeheader()
                    for fila in filas:
                        fila["evidencias"] = serializar(repo.evidencias(fila["id"]))
                        writer.writerow(fila)
            return len(filas)

    def respaldar(self, ruta):
        return self._almacen.respaldo(ruta)
