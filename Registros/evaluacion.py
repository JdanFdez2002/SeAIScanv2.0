"""Operaciones de campo sobre la misma transacción y evidencias de Registros."""
from contextlib import closing
from pathlib import Path
import sqlite3
from dataclasses import asdict
from datetime import date
import json
from uuid import uuid4

from Compartido.identificadores import Clase
from Compartido.integracion import ReferenciaVerificada
from Compartido.laboratorio import AccionCampo, EstadoReferencia
from Configuracion import registros as configuracion
from Registros.almacen import BASE, ahora, serializar
from Registros.seleccion import TIPOS_CAMION, agrupar, codigo_vigente


def _json(valor):
    return None if valor is None else serializar(valor)


def _decodificar(fila, *campos):
    for campo in campos:
        if fila[campo] is not None:
            fila[campo] = json.loads(fila[campo])
    return fila


def _una(repo, sql, parametros, entidad):
    fila = repo.db.execute(sql, parametros).fetchone()
    if fila is None:
        raise ValueError(f"No existe {entidad} en este ámbito.")
    return dict(fila)


def _limite(valor):
    if valor is not None and (type(valor) is not int or valor < 1):
        raise ValueError("El máximo de intentos debe ser un entero positivo.")
    return valor


def _jornada(repo, id_):
    fila = _una(repo, "SELECT * FROM jornadas WHERE id=?", (id_,), "la jornada")
    principal = repo.db.execute("SELECT origen,activo,cierre,carpeta FROM registro_principal WHERE jornada=?", (id_,)).fetchone()
    fila["registro_principal"] = dict(principal) if principal else None
    return _decodificar(fila, "condiciones", "configuracion", "versiones", "hardware")


def _exigir_control_local(repo, jornada):
    if repo.db.execute("SELECT 1 FROM registro_principal WHERE jornada=? AND activo=1", (jornada,)).fetchone():
        raise ValueError("Principal está registrando esta jornada. Finalice el registro técnico desde Principal o desde el detalle de la jornada.")


def reserva_productor(carpeta):
    reserva = sqlite3.connect(carpeta / (BASE + ".tecnico-lock"), timeout=0, check_same_thread=False)
    try:
        reserva.execute("BEGIN IMMEDIATE")
    except BaseException:
        reserva.close()
        raise
    return reserva


def _jornadas_pendientes(registro, destino):
    carpeta = Path(registro["carpeta"] or configuracion.cargar())
    uri = (carpeta / BASE).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        identidad = db.execute("SELECT id FROM identidad_operativa").fetchone()
        if not identidad or identidad[0] != registro["origen"]:
            raise ValueError("No se pudo verificar el almacén operativo de origen.")
        return {r[0] for r in db.execute("SELECT DISTINCT jornada FROM envios_tecnicos WHERE destino=?",
                                         (str(destino),))}


def _inspeccion(repo, id_):
    return _una(repo, """SELECT c.*,s.fin,j.estado FROM inspecciones_campo c
        JOIN sesiones s ON s.id=c.sesion_id JOIN jornadas j ON j.id=c.jornada
        WHERE c.sesion_id=?""", (id_,), "la inspección")


def _objetivo(repo, id_):
    return _una(repo, """SELECT o.*,c.jornada FROM objetivos o JOIN inspecciones_campo c
        USING(sesion_id) WHERE o.id=?""", (id_,), "el objetivo")


def _captura(repo, id_):
    return _una(repo, """SELECT c.*,i.sesion_original_id AS sesion_id,i.jornada,i.estado
        FROM capturas_campo c JOIN intentos i ON i.id=c.intento WHERE c.intento=?""", (id_,), "la captura")


def interrumpir_intentos(repo, jornada, motivo):
    for intento in repo.filas("""SELECT i.id,i.traza FROM intentos i
        JOIN capturas_campo c ON c.intento=i.id WHERE i.jornada=? AND i.estado='en curso'
        AND json_extract(c.entrada,'$.aplicacion')='Principal'""", (jornada,)):
        traza = json.loads(intento["traza"])
        traza["incidencias"].append(dict(etapa="interrupción", recorte=None, motivo=motivo))
        repo.db.execute("UPDATE intentos SET estado='interrumpido',traza=? WHERE id=?",
                        (serializar(traza), intento["id"]))


class EvaluacionCampo:
    def __init__(self, motor, almacen):
        self._motor = motor
        self._almacen = almacen

    def crear_jornada(self, nombre, fecha, *, ubicacion=None, responsable=None, condiciones=None,
                      configuracion=None, versiones=None, hardware=None, max_intentos=None):
        with self._almacen.transaccion(escribir=True) as repo:
            return self.crear_en(repo, nombre, fecha, ubicacion=ubicacion, responsable=responsable,
                                 condiciones=condiciones, configuracion=configuracion, versiones=versiones,
                                 hardware=hardware, max_intentos=max_intentos)

    @staticmethod
    def crear_en(repo, nombre, fecha, *, ubicacion=None, responsable=None, condiciones=None,
                 configuracion=None, versiones=None, hardware=None, max_intentos=None):
        if not nombre.strip():
            raise ValueError("Indique el nombre de la jornada.")
        fecha = date.fromisoformat(str(fecha)).isoformat()
        id_ = uuid4().hex
        repo.db.execute("""INSERT INTO jornadas VALUES (?,?,?,?,?,?,?,?,?,?,'creada')""",
                        (id_, nombre, fecha, ubicacion, responsable, _json(condiciones), _json(configuracion),
                         _json(versiones), _json(hardware), _limite(max_intentos)))
        repo.db.execute("INSERT INTO cambios_jornada(jornada,instante,estado) VALUES (?,?,'creada')",
                        (id_, ahora()))
        return id_

    def listar_jornadas(self):
        with self._almacen.transaccion() as repo:
            filas = repo.filas("""SELECT j.id,j.nombre,j.fecha,j.ubicacion,j.responsable,j.estado,
                p.origen,p.carpeta,p.cierre FROM jornadas j LEFT JOIN registro_principal p ON p.jornada=j.id
                ORDER BY fecha,id""")
            por_origen = {}
            for fila in filas:
                fila["pendiente"] = False
                if fila["origen"] and fila["estado"] != "activa":
                    origen = (fila["origen"], fila["carpeta"])
                    if origen not in por_origen:
                        try:
                            por_origen[origen] = _jornadas_pendientes(fila, self._almacen.carpeta)
                        except (sqlite3.Error, ValueError, OSError):
                            por_origen[origen] = None
                    pendientes = por_origen[origen]
                    fila["pendiente"] = pendientes is None or fila["id"] in pendientes
            return filas

    def observar_cambios(self):
        return sqlite3.connect((self._almacen.carpeta / BASE).as_uri() + "?mode=ro", uri=True, timeout=0)

    def eliminar_jornadas(self, ids):
        seleccion = tuple(dict.fromkeys(ids))
        if not seleccion:
            raise ValueError("Seleccione al menos una jornada.")
        with self._almacen.transaccion(escribir=True) as repo:
            archivos = set()
            for jornada in seleccion:
                fila = _jornada(repo, jornada)
                registro = fila["registro_principal"]
                if fila["estado"] == "activa" or (registro and (registro["activo"] or
                        jornada in _jornadas_pendientes(registro, self._almacen.carpeta))):
                    raise ValueError("La selección contiene una jornada activa o con entregas pendientes.")
                archivos.update(self._eliminar_jornada(repo, jornada))
            rutas = repo.retirar_archivos_huerfanos(archivos)
        return self._almacen.retirar_evidencias(rutas)

    @staticmethod
    def _eliminar_jornada(repo, jornada):
        def ejecutar(sql):
            return repo.db.execute(sql, (jornada,))

        sesiones = "SELECT sesion_id FROM inspecciones_campo WHERE jornada=?1"
        intentos = "SELECT id FROM intentos WHERE jornada=?1"
        lecturas = [r[0] for r in ejecutar(f"""SELECT id FROM lecturas WHERE sesion_id IN ({sesiones})
            UNION SELECT lectura FROM lecturas_principal WHERE jornada=?1
            UNION SELECT lectura_id FROM lecturas_intento WHERE intento_id IN ({intentos})""")]
        ids_sesiones = [r[0] for r in ejecutar(sesiones)]
        ejecutar("""DELETE FROM categorias_observacion WHERE observacion IN
            (SELECT id FROM observaciones_campo WHERE jornada=?)""")
        repo.db.execute("DELETE FROM intervenciones_campo WHERE lectura IN (SELECT value FROM json_each(?))",
                        (serializar(lecturas),))
        for tabla in ("observaciones_campo", "verificaciones", "lecturas_principal", "sesiones_principal",
                      "eventos_principal", "bajas_principal", "periodos_principal", "registro_principal",
                      "ediciones_jornada", "cambios_jornada"):
            ejecutar(f"DELETE FROM {tabla} WHERE jornada=?")
        for tabla in ("revisiones_deteccion", "revisiones_objetivo", "objetivos_intento", "capturas_campo"):
            ejecutar(f"DELETE FROM {tabla} WHERE intento IN ({intentos})")
        archivos = repo.eliminar_lecturas(lecturas)
        archivos.update(r[0] for r in ejecutar("DELETE FROM intentos WHERE jornada=? RETURNING archivo") if r[0])
        ejecutar(f"DELETE FROM objetivos WHERE sesion_id IN ({sesiones})")
        ejecutar("DELETE FROM inspecciones_campo WHERE jornada=?")
        _, compartidos = repo.eliminar_inspecciones(ids_sesiones)
        ejecutar("INSERT INTO jornadas_eliminadas VALUES (?)")
        ejecutar("DELETE FROM jornadas WHERE id=?")
        return archivos | compartidos

    def editar_jornada(self, jornada, operador, *, nombre, fecha, ubicacion, responsable, condiciones, max_intentos):
        if not nombre.strip() or not operador.strip():
            raise ValueError("Indique la jornada y quién la corrige.")
        cambios = dict(nombre=nombre.strip(), fecha=date.fromisoformat(str(fecha)).isoformat(),
                       ubicacion=ubicacion, responsable=responsable, condiciones=condiciones,
                       max_intentos=_limite(max_intentos))
        with self._almacen.transaccion(escribir=True) as repo:
            original = _jornada(repo, jornada)
            antes = {campo: original[campo] for campo in cambios}
            if antes != cambios:
                repo.db.execute("""UPDATE jornadas SET nombre=:nombre,fecha=:fecha,ubicacion=:ubicacion,
                    responsable=:responsable,condiciones=:condiciones,max_intentos=:max_intentos WHERE id=:id""",
                    dict(cambios, condiciones=_json(condiciones), id=jornada))
                repo.db.execute("""INSERT INTO ediciones_jornada(jornada,instante,operador,anterior,posterior)
                    VALUES (?,?,?,?,?)""", (jornada, ahora(), operador, serializar(antes), serializar(cambios)))

    def _transicion(self, id_, desde, hasta):
        with self._almacen.transaccion(escribir=True) as repo:
            fila = _jornada(repo, id_)
            registro = fila["registro_principal"]
            if fila["estado"] != desde:
                raise ValueError(f"La jornada debe estar {desde}.")
            if hasta == "finalizada" and registro and registro["activo"]:
                repo.db.execute("UPDATE registro_principal SET cierre=coalesce(cierre,?) WHERE jornada=?",
                                (ahora(), id_))
                carpeta = Path(registro["carpeta"] or configuracion.cargar())
                # La misma transacción publica el límite en origen y la solicitud en destino.
                repo.db.execute("ATTACH DATABASE ? AS operativo", ((carpeta / BASE).as_uri() + "?mode=rw",))
                origen = repo.db.execute("SELECT id FROM operativo.identidad_operativa").fetchone()[0]
                if origen != registro["origen"]:
                    raise ValueError("El almacén operativo no corresponde a la jornada.")
                if repo.db.execute("PRAGMA operativo.user_version").fetchone()[0] >= 9:
                    repo.db.execute("""INSERT OR IGNORE INTO operativo.cierres_tecnicos
                        SELECT ?,jornada,max(id) FROM periodos_principal WHERE jornada=? GROUP BY jornada""",
                        (str(self._almacen.carpeta), id_))
                try:
                    reserva = reserva_productor(carpeta)
                except sqlite3.OperationalError:
                    return
                with closing(reserva):
                    if not repo.db.execute("""SELECT 1 FROM operativo.envios_tecnicos
                            WHERE jornada=? AND destino=? LIMIT 1""", (id_, str(self._almacen.carpeta))).fetchone():
                        self.cerrar_periodo(repo, id_, ahora())
                return
            _exigir_control_local(repo, id_)
            if hasta == "finalizada" and repo.db.execute("""SELECT 1 FROM inspecciones_campo c
                    JOIN sesiones s ON s.id=c.sesion_id WHERE c.jornada=? AND s.fin IS NULL""", (id_,)).fetchone():
                raise ValueError("Finalice la inspección abierta.")
            if desde == "finalizada" and registro:
                if id_ in _jornadas_pendientes(registro, self._almacen.carpeta):
                    raise ValueError("Recupere los envíos pendientes antes de reabrir la jornada.")
                if repo.db.execute("SELECT 1 FROM registro_principal WHERE origen=? AND activo=1",
                                   (registro["origen"],)).fetchone():
                    raise ValueError("El almacén operativo ya está vinculado a otra jornada activa.")
                creado = repo.db.execute("""INSERT INTO periodos_principal(jornada,inicio,entorno)
                    SELECT jornada,?,json_set(entorno,'$.periodo_de_referencia',id) FROM periodos_principal WHERE jornada=?
                    ORDER BY id DESC LIMIT 1""", (ahora(), id_)).rowcount
                if not creado:
                    raise ValueError("La vinculación carece de un período autorizado anterior.")
                repo.db.execute("UPDATE registro_principal SET activo=1,cierre=NULL WHERE jornada=?", (id_,))
            repo.db.execute("UPDATE jornadas SET estado=? WHERE id=?", (hasta, id_))
            repo.db.execute("INSERT INTO cambios_jornada(jornada,instante,estado) VALUES (?,?,?)", (id_, ahora(), hasta))

    @staticmethod
    def cerrar_periodo(repo, jornada, fin):
        interrumpir_intentos(repo, jornada, "No se recibió la traza final de Principal")
        repo.db.execute("""UPDATE periodos_principal SET fin=? WHERE jornada=?
            AND fin IS NULL AND interrumpido=0""", (fin, jornada))
        repo.db.execute("""UPDATE sesiones SET fin=? WHERE fin IS NULL AND id IN
            (SELECT sesion FROM sesiones_principal WHERE jornada=?)""", (fin, jornada))
        repo.db.execute("UPDATE jornadas SET estado='finalizada' WHERE id=?", (jornada,))
        repo.db.execute("INSERT INTO cambios_jornada(jornada,instante,estado) VALUES (?,?,'finalizada')",
                        (jornada, fin))
        repo.db.execute("UPDATE registro_principal SET activo=0,cierre=NULL WHERE jornada=?", (jornada,))

    def iniciar_jornada(self, id_):
        self._transicion(id_, "creada", "activa")

    def finalizar_jornada(self, id_):
        self._transicion(id_, "activa", "finalizada")

    def reabrir_jornada(self, id_):
        self._transicion(id_, "finalizada", "activa")

    def iniciar_inspeccion(self, jornada, nombre, *, condiciones=None):
        with self._almacen.transaccion(escribir=True) as repo:
            datos = _jornada(repo, jornada)
            _exigir_control_local(repo, jornada)
            if datos["estado"] != "activa" or repo.activa() is not None or not nombre.strip():
                raise ValueError("Se requiere jornada activa, nombre de camión y ninguna inspección abierta.")
            id_ = repo.crear_coleccion("sesion", nombre.strip())
            valores = datos["condiciones"] if condiciones is None else condiciones
            repo.db.execute("INSERT INTO inspecciones_campo VALUES (?,?,?)", (id_, jornada, _json(valores)))
            return id_

    def finalizar_inspeccion(self, inspeccion):
        with self._almacen.transaccion(escribir=True) as repo:
            datos = _inspeccion(repo, inspeccion)
            _exigir_control_local(repo, datos["jornada"])
            if datos["fin"] is None:
                if repo.db.execute("SELECT 1 FROM intentos WHERE sesion_id=? AND estado='en curso'",
                                   (inspeccion,)).fetchone():
                    raise ValueError("Espere al cierre de los intentos de la inspección.")
                repo.actualizar_sesion(inspeccion, "fin", ahora(), "cierre")

    def cambiar_condiciones(self, inspeccion, condiciones):
        with self._almacen.transaccion(escribir=True) as repo:
            previa = _inspeccion(repo, inspeccion)
            repo.db.execute("UPDATE inspecciones_campo SET condiciones=? WHERE sesion_id=?", (_json(condiciones), inspeccion))
            repo.anotar("sesion", inspeccion, "condiciones ambientales",
                        _decodificar(previa, "condiciones")["condiciones"], condiciones)

    def registrar_objetivo(self, inspeccion, tipo, descripcion=None, *, max_intentos=None):
        if tipo not in TIPOS_CAMION:
            raise ValueError("Indique patente, contenedor o precinto.")
        with self._almacen.transaccion(escribir=True) as repo:
            _inspeccion(repo, inspeccion)
            id_ = uuid4().hex
            repo.db.execute("INSERT INTO objetivos VALUES (?,?,?,?,?)",
                            (id_, inspeccion, tipo, descripcion, _limite(max_intentos)))
            return id_

    def jornada_de_inspeccion(self, inspeccion):
        with self._almacen.transaccion() as repo:
            return _inspeccion(repo, inspeccion)["jornada"]

    def cerrar_interrumpido(self, intento, operador, motivo=""):
        """Recuperación explícita tras detener el proceso que era propietario del intento."""
        if not operador.strip():
            raise ValueError("Indique el responsable de la recuperación.")
        with self._almacen.transaccion(escribir=True) as repo:
            if _captura(repo, intento)["estado"] != "en curso":
                raise ValueError("El intento ya está cerrado.")
            traza = json.loads(repo.intento(intento, con_traza=True)["traza"])
            traza["incidencias"].append(dict(etapa="interrupción", motivo=motivo, recorte=None,
                                             operador=operador, instante=ahora()))
            repo.db.execute("UPDATE intentos SET estado='interrumpido',traza=? WHERE id=?", (serializar(traza), intento))

    @staticmethod
    def inscribir_captura(repo, intento, contexto):
        _exigir_control_local(repo, contexto.jornada_id)
        inspeccion = _inspeccion(repo, contexto.inspeccion_id)
        if (inspeccion["jornada"] != contexto.jornada_id or inspeccion["fin"] is not None
                or inspeccion["estado"] != "activa"):
            raise ValueError("La captura requiere una inspección abierta de la jornada activa.")
        plan = contexto.evaluacion
        entrada = dict(asdict(plan.entrada), serie_provisional=contexto.objetivo_id if not plan.objetivos else None, disparo=plan.disparo, operador=plan.operador, limites_superados={})
        if not plan.objetivos:
            limite = repo.db.execute("SELECT max_intentos FROM jornadas WHERE id=?", (contexto.jornada_id,)).fetchone()[0]
            usados = repo.db.execute("""SELECT count(*) FROM intentos WHERE sesion_id=? AND objetivo=?
                AND id<>? AND (archivo IS NOT NULL OR estado='en curso')""",
                (contexto.inspeccion_id, contexto.objetivo_id, intento)).fetchone()[0]
            if limite is not None and usados >= limite:
                if plan.disparo != "adicional manual":
                    raise ValueError("La serie de capturas alcanzó su límite.")
                entrada["limite_serie_superado"] = limite
        repo.db.execute("INSERT INTO capturas_campo(intento,entrada,condiciones) VALUES (?,?,?)",
                        (intento, serializar(entrada), inspeccion["condiciones"]))
        for objetivo in plan.objetivos:
            fila = _una(repo, """SELECT coalesce(o.max_intentos,j.max_intentos) AS limite FROM objetivos o
                JOIN inspecciones_campo c USING(sesion_id) JOIN jornadas j ON j.id=c.jornada
                WHERE o.id=? AND o.sesion_id=?""", (objetivo, contexto.inspeccion_id), "el objetivo de la inspección")
            usados = repo.db.execute("""SELECT count(*) FROM evaluaciones_captura e JOIN intentos i ON i.id=e.intento
                WHERE e.objetivo=? AND e.evaluado AND (i.archivo IS NOT NULL OR i.estado='en curso')""", (objetivo,)).fetchone()[0]
            if fila["limite"] is not None and usados >= fila["limite"]:
                if plan.disparo != "adicional manual":
                    raise ValueError(f"Se alcanzó el máximo de intentos del objetivo {objetivo}.")
                entrada["limites_superados"][objetivo] = fila["limite"]
            repo.db.execute("INSERT INTO objetivos_intento(intento,objetivo) VALUES (?,?)", (intento, objetivo))
        if entrada["limites_superados"]:
            repo.db.execute("UPDATE capturas_campo SET entrada=? WHERE intento=?", (serializar(entrada), intento))

    @staticmethod
    def numerar_captura(repo, intento):
        # Un original idéntico dentro del mismo camión conserva las identidades revisadas
        # si todos los dictámenes vigentes sobre ese objetivo coinciden.
        repo.db.execute("""INSERT INTO revisiones_objetivo(intento,objetivo,evaluado,instante,operador,motivo)
            SELECT actual.id,e.objetivo,1,?,'Sistema','Original idéntico en la misma inspección'
            FROM intentos actual JOIN capturas_campo c ON c.intento=actual.id
            JOIN intentos previa ON previa.archivo=actual.archivo AND previa.sesion_id=actual.sesion_id
                AND previa.id<>actual.id
            JOIN evaluaciones_captura e ON e.intento=previa.id
            WHERE actual.id=? AND NOT EXISTS (SELECT 1 FROM objetivos_intento WHERE intento=actual.id)
            AND EXISTS (SELECT 1 FROM revisiones_objetivo r WHERE r.intento=previa.id AND r.objetivo=e.objetivo
                AND r.motivo<>'Original idéntico en la misma inspección')
            GROUP BY actual.id,e.objetivo HAVING min(e.evaluado)=1""", (ahora(), intento))
        repo.db.execute("""UPDATE objetivos_intento AS actual SET numero=(
            SELECT coalesce(max(previo.numero),0)+1 FROM objetivos_intento previo
            WHERE previo.objetivo=actual.objetivo) WHERE intento=?""", (intento,))

    @staticmethod
    def exigir_traza_abierta(repo, intento):
        cerrada = repo.db.execute("""SELECT 1 FROM capturas_campo c JOIN intentos i ON i.id=c.intento
            WHERE c.intento=? AND i.estado!='en curso'""", (intento,)).fetchone()
        if cerrada:
            raise ValueError("La traza automática de esta captura ya está cerrada.")

    @staticmethod
    def sugerencias_originales(repo, intento):
        """Propuesta por captura independiente de ediciones concurrentes."""
        filas = repo.filas("""SELECT l.id,l.tipo_original AS tipo,l.texto_normalizado AS codigo,l.origen,
            l.motivo_fallo,l.validacion,'vigente' AS estado,0 AS codigo_pendiente,NULL AS incluida,
            i.sesion_original_id AS sesion_id,i.objetivo,i.jornada FROM lecturas l
            JOIN lecturas_intento li ON li.lectura_id=l.id JOIN intentos i ON i.id=li.intento_id
            WHERE i.id=? AND li.candidato IS NOT NULL ORDER BY li.candidato""", (intento,))
        return [id_ for g in agrupar(filas) if g["sugerida"] for id_ in g["ids"]]

    @staticmethod
    def fijar_sugerencias(repo, intento):
        if not repo.db.execute("""SELECT 1 FROM capturas_campo c JOIN intentos i ON i.id=c.intento
                WHERE c.intento=? AND c.sugeridos IS NULL AND i.archivo IS NOT NULL""", (intento,)).fetchone():
            return
        sugeridos = EvaluacionCampo.sugerencias_originales(repo, intento)
        repo.db.execute("UPDATE capturas_campo SET sugeridos=? WHERE intento=?", (serializar(sugeridos), intento))

    def verificar(self, objetivo, estado, operador, *, codigos=(), intento=None):
        estado = EstadoReferencia(estado)
        if estado != EstadoReferencia.VERIFICADO and codigos:
            raise ValueError("Solo se admiten códigos comprobados para una referencia verificada.")
        with self._almacen.transaccion(escribir=True) as repo:
            obj = _objetivo(repo, objetivo)
            if intento is not None and _captura(repo, intento)["sesion_id"] != obj["sesion_id"]:
                raise ValueError("La captura pertenece a otra inspección.")
            ref = ReferenciaVerificada(obj["jornada"], objetivo, codigos, operador)
            return repo.verificar(ref, estado, intento)

    def revisar_objetivo_intento(self, intento, objetivo, evaluado, operador, motivo=""):
        """Rectifica el inventario de una foto sin cambiar el plan ni la captura originales."""
        if type(evaluado) is not bool or not operador.strip():
            raise ValueError("Indique si se evaluó el objetivo y el operador.")
        with self._almacen.transaccion(escribir=True) as repo:
            cap = _captura(repo, intento)
            if (cap["estado"] == "en curso" or repo.intento(intento)["archivo"] is None
                    or _objetivo(repo, objetivo)["sesion_id"] != cap["sesion_id"]):
                raise ValueError("Seleccione una captura archivada y un objetivo de la misma inspección.")
            actual = repo.db.execute("SELECT evaluado FROM evaluaciones_captura WHERE intento=? AND objetivo=?",
                                     (intento, objetivo)).fetchone()
            if bool(actual and actual[0]) == evaluado:
                return
            repo.db.execute("""INSERT INTO revisiones_objetivo(intento,objetivo,evaluado,instante,operador,motivo)
                VALUES (?,?,?,?,?,?)""", (intento, objetivo, evaluado, ahora(), operador, (motivo or "").strip()))

    def revisar_deteccion(self, intento, indice, estado, operador, *, objetivo=None):
        """Anota una caja del detector, incluso si no produjo lectura ni recorte."""
        if estado not in ("confirmada", "falso positivo", "sin resolver") or not operador.strip():
            raise ValueError("Indique el dictamen de la detección y su operador.")
        if (estado == "confirmada") != (objetivo is not None):
            raise ValueError("Una detección confirmada requiere su objetivo físico.")
        with self._almacen.transaccion(escribir=True) as repo:
            captura = _captura(repo, intento)
            if captura["estado"] == "en curso":
                raise ValueError("Espere al cierre de la traza automática.")
            if objetivo is not None and _objetivo(repo, objetivo)["sesion_id"] != captura["sesion_id"]:
                raise ValueError("El objetivo pertenece a otra inspección.")
            traza = json.loads(repo.intento(intento, con_traza=True)["traza"])
            cajas = (traza["procesamiento"] or {}).get("detecciones_originales", ())
            if type(indice) is not int or not 0 <= indice < len(cajas):
                raise ValueError("Índice de detección fuera de la traza.")
            return repo.db.execute("""INSERT INTO revisiones_deteccion
                (intento,deteccion,objetivo,estado,operador,instante) VALUES (?,?,?,?,?,?)""",
                (intento, indice, objetivo, estado, operador, ahora())).lastrowid

    @staticmethod
    def _estado_lectura(repo, lectura):
        return _una(repo, """SELECT r.codigo,r.tipo,r.texto_normalizado,r.tipo_original,r.estado,r.codigo_pendiente,r.sesion_id,
            l.intento_id AS intento,l.candidato,s.incluida,
            (SELECT e.objetivo FROM intervenciones_campo e WHERE e.lectura=r.id ORDER BY e.id DESC LIMIT 1) AS objetivo
            FROM resumen r LEFT JOIN lecturas_intento l ON l.lectura_id=r.id
            LEFT JOIN seleccion_camion s ON s.lectura_id=r.id WHERE r.id=?""", (lectura,), "la lectura")

    def intervenir(self, accion, operador, *, lectura=None, objetivo=None, intento=None, codigo=None,
                   tipo=None, motivo=None, inspeccion=None):
        with self._almacen.transaccion(escribir=True) as repo:
            return self._intervenir(repo, accion, operador, lectura, objetivo, intento, codigo, tipo, motivo, inspeccion)

    def descartar_grupo(self, ids, operador, inspeccion):
        with self._almacen.transaccion(escribir=True) as repo:
            for lectura in dict.fromkeys(ids):
                self._intervenir(repo, AccionCampo.DESCARTAR, operador, lectura, None, None, None, None, None, inspeccion)

    def _intervenir(self, repo, accion, operador, lectura, objetivo, intento, codigo, tipo, motivo, inspeccion):
        accion = AccionCampo(accion)
        if not operador.strip() or (lectura is None and accion != AccionCampo.MANUAL):
            raise ValueError("Indique el operador y la lectura que desea revisar.")
        antes = self._estado_lectura(repo, lectura) if lectura is not None else None
        if antes is not None:
            if intento is not None and intento != antes["intento"]:
                raise ValueError("La lectura pertenece a otro intento.")
            intento = antes["intento"]
            if accion != AccionCampo.REASOCIAR and antes["objetivo"] is not None:
                if objetivo is not None and objetivo != antes["objetivo"]:
                    raise ValueError("Use la reasociación para cambiar de objetivo.")
                objetivo = antes["objetivo"]
        captura = _captura(repo, intento) if intento is not None else None
        if captura is not None and captura["estado"] == "en curso":
            raise ValueError("Espere al cierre de la traza automática.")
        obj = _objetivo(repo, objetivo) if objetivo is not None else None
        sesion = antes["sesion_id"] if antes else obj["sesion_id"] if obj else captura["sesion_id"] if captura else inspeccion
        if sesion is None or (captura and captura["sesion_id"] != sesion) or (obj and obj["sesion_id"] != sesion):
            raise ValueError("Seleccione datos de la misma inspección de campo.")
        datos_inspeccion = _inspeccion(repo, sesion)
        if accion not in (AccionCampo.ASOCIAR, AccionCampo.REASOCIAR):
            _exigir_control_local(repo, datos_inspeccion["jornada"])
        if inspeccion is not None and inspeccion != sesion:
            raise ValueError("La lectura pertenece a otra inspección.")
        if obj is None and accion == AccionCampo.ASOCIAR:
            raise ValueError("Identifique el objetivo físico.")
        razon = (motivo or "").strip()
        correccion = {}
        if accion == AccionCampo.MANUAL:
            if not codigo or not codigo.strip():
                raise ValueError("Indique el código manual completo.")
            clase = Clase(tipo or (obj["tipo"] if obj else Clase.DESCONOCIDO))
            if clase not in TIPOS_CAMION:
                raise ValueError("Indique el tipo de identificador físico.")
            if antes is None:
                lectura = self._motor._guardar_manual(repo, codigo, clase, sesion_id=sesion,
                                                     asociar_activa=False, intento_id=intento)
            else:
                self._motor._completar(repo, lectura, codigo, clase, razon)
            self._motor._seleccionar(repo, lectura, sesion, True)
        elif accion == AccionCampo.INCLUIR:
            if not antes["codigo"] or antes["tipo"] not in TIPOS_CAMION:
                raise ValueError("Complete el código y su tipo antes de incluirlo.")
            self._motor._seleccionar(repo, lectura, sesion, True)
        elif accion in (AccionCampo.SUGERENCIA, AccionCampo.CANDIDATO):
            if antes["candidato"] is None or captura is None or captura["sugeridos"] is None:
                raise ValueError("La lectura carece de resultado automático evaluable.")
            if codigo_vigente(antes["codigo"], antes["tipo"]) != codigo_vigente(antes["texto_normalizado"], antes["tipo"]):
                raise ValueError("La lectura ya tiene un resultado corregido.")
            sugerido = lectura in json.loads(captura["sugeridos"])
            if sugerido != (accion == AccionCampo.SUGERENCIA):
                raise ValueError("La acción no coincide con la sugerencia automática original.")
            if sugerido and antes["tipo"] != antes["tipo_original"]:
                raise ValueError("La sugerencia ya tiene una clasificación corregida.")
            if antes["tipo"] not in TIPOS_CAMION:
                raise ValueError("Confirme la clasificación del candidato antes de seleccionarlo.")
            self._motor._seleccionar(repo, lectura, sesion, True)
        elif accion in (AccionCampo.CORREGIR, AccionCampo.CLASIFICAR):
            if accion == AccionCampo.CORREGIR:
                if not antes["codigo"] or not codigo or not codigo.strip() or (codigo == antes["codigo"] and tipo in (None, antes["tipo"])):
                    raise ValueError("Indique el cambio al código anterior.")
                correccion = self._motor._corregir(repo, lectura, codigo, tipo or antes["tipo"], razon)
            else:
                if tipo not in TIPOS_CAMION or tipo == antes["tipo"]:
                    raise ValueError("Indique la nueva clasificación física.")
                repo.modificar(lectura, {"tipo": Clase(tipo).value, "codigo": codigo_vigente(antes["codigo"], tipo)},
                               "corrección manual", razon)
            nueva = repo.lectura(lectura)
            if nueva["codigo"] and nueva["tipo"] in TIPOS_CAMION:
                self._motor._seleccionar(repo, lectura, sesion, True)
        elif accion == AccionCampo.DESCARTAR:
            self._motor._seleccionar(repo, lectura, sesion, False)
        elif accion == AccionCampo.ASOCIAR:
            if antes["objetivo"] is not None:
                raise ValueError("La lectura ya está asociada.")
        elif antes["objetivo"] is None or antes["objetivo"] == objetivo:
            raise ValueError("Indique un cambio de asociación.")
        despues = dict(self._estado_lectura(repo, lectura), objetivo=objetivo, **correccion)
        repo.db.execute("""INSERT INTO intervenciones_campo
            (lectura,objetivo,intento,instante,operador,accion,anterior,posterior,motivo) VALUES (?,?,?,?,?,?,?,?,?)""",
            (lectura, objetivo, intento, ahora(), operador, accion, _json(antes), serializar(despues), motivo))
        return lectura

    def agregar_categoria(self, nombre):
        nombre = nombre.strip()
        if not nombre:
            raise ValueError("Indique la categoría.")
        with self._almacen.transaccion(escribir=True) as repo:
            repo.db.execute("INSERT OR IGNORE INTO categorias_campo VALUES (?)", (nombre,))

    def categorias(self):
        with self._almacen.transaccion() as repo:
            return [f[0] for f in repo.db.execute("SELECT nombre FROM categorias_campo ORDER BY nombre")]

    def anotar(self, jornada, *, inspeccion=None, objetivo=None, intento=None, texto=None, categorias=()):
        categorias = tuple(dict.fromkeys(categorias))
        if not (texto and texto.strip() or categorias) or sum(x is not None for x in (inspeccion, objetivo, intento)) > 1:
            raise ValueError("Indique un nivel de observación y un texto o categorías.")
        with self._almacen.transaccion(escribir=True) as repo:
            _jornada(repo, jornada)
            for entidad, buscar in ((inspeccion, _inspeccion), (objetivo, _objetivo), (intento, _captura)):
                if entidad is not None and buscar(repo, entidad)["jornada"] != jornada:
                    raise ValueError("El elemento pertenece a otra jornada.")
            id_ = repo.db.execute("""INSERT INTO observaciones_campo(jornada,sesion_id,objetivo,intento,instante,texto)
                VALUES (?,?,?,?,?,?)""", (jornada, inspeccion, objetivo, intento, ahora(), texto)).lastrowid
            repo.db.executemany("INSERT INTO categorias_observacion VALUES (?,?)", [(id_, c) for c in categorias])
            return id_

    def consultar_jornada(self, jornada):
        """Instantánea consistente, incluidos camiones, objetivos y adquisiciones sin resultado."""
        with self._almacen.transaccion() as repo:
            datos = _jornada(repo, jornada)

            def filas(sql, *jsons):
                return [_decodificar(f, *jsons) for f in repo.filas(sql, (jornada,))]

            datos["cambios"] = filas("SELECT instante,estado FROM cambios_jornada WHERE jornada=? ORDER BY id")
            datos["ediciones"] = filas("SELECT * FROM ediciones_jornada WHERE jornada=? ORDER BY id", "anterior", "posterior")
            datos["inspecciones"] = filas("""SELECT s.*,c.condiciones,p.fuente AS inspeccion_operativa
                FROM inspecciones_campo c JOIN sesiones s ON s.id=c.sesion_id
                LEFT JOIN sesiones_principal p ON p.sesion=s.id WHERE c.jornada=? ORDER BY s.id""", "condiciones")
            datos["objetivos"] = filas("""SELECT o.*,coalesce((SELECT v.estado FROM verificaciones v
                WHERE v.objetivo=o.id AND v.jornada=c.jornada ORDER BY v.id DESC LIMIT 1),'no verificado') AS estado_referencia,
                (SELECT count(i.archivo) FROM evaluaciones_captura e JOIN intentos i ON i.id=e.intento
                 WHERE e.objetivo=o.id AND e.evaluado) AS capturas
                FROM objetivos o JOIN inspecciones_campo c USING(sesion_id) WHERE c.jornada=? ORDER BY o.rowid""")
            for obj in datos["objetivos"]:
                obj["estado_captura"] = "con captura" if obj["capturas"] else "sin captura"
            datos["intentos"] = filas("""SELECT i.id,i.sesion_original_id AS sesion_id,i.inicio,i.fecha_foto,i.origen_fecha,
                i.estado,i.traza,a.ruta AS foto,c.entrada,c.condiciones,c.sugeridos FROM capturas_campo c
                JOIN intentos i ON i.id=c.intento LEFT JOIN archivos a ON a.sha256=i.archivo
                WHERE i.jornada=? ORDER BY i.inicio""", "entrada", "condiciones", "traza", "sugeridos")
            datos["objetivos_intento"] = filas("""SELECT e.*,CASE WHEN e.evaluado AND i.archivo IS NOT NULL THEN
                sum(e.evaluado AND i.archivo IS NOT NULL) OVER (PARTITION BY e.objetivo ORDER BY i.inicio,i.rowid)
                END AS numero_revisado FROM evaluaciones_captura e JOIN intentos i ON i.id=e.intento
                WHERE i.jornada=? ORDER BY i.inicio,i.rowid,e.objetivo""")
            datos["revisiones_objetivo"] = filas("""SELECT r.* FROM revisiones_objetivo r JOIN intentos i ON i.id=r.intento
                WHERE i.jornada=? ORDER BY r.id""")
            datos["lecturas"] = filas("""SELECT r.*,li.intento_id,li.candidato,li.recorte,s.incluida,
                p.fuente AS lectura_operativa,p.intento_fuente,
                (SELECT e.objetivo FROM intervenciones_campo e WHERE e.lectura=r.id ORDER BY e.id DESC LIMIT 1) AS objetivo
                FROM resumen r LEFT JOIN inspecciones_campo c ON c.sesion_id=r.sesion_id
                LEFT JOIN lecturas_principal p ON p.lectura=r.id
                LEFT JOIN lecturas_intento li ON li.lectura_id=r.id LEFT JOIN seleccion_camion s ON s.lectura_id=r.id
                WHERE coalesce(p.jornada,c.jornada)=? ORDER BY r.id""")
            for lectura in datos["lecturas"]:
                lectura["codigo"] = codigo_vigente(lectura["codigo"], lectura["tipo"])
            datos["intervenciones"] = filas("""SELECT e.* FROM intervenciones_campo e JOIN lecturas l ON l.id=e.lectura
                LEFT JOIN inspecciones_campo c ON c.sesion_id=l.sesion_id LEFT JOIN lecturas_principal p ON p.lectura=l.id
                WHERE coalesce(p.jornada,c.jornada)=? ORDER BY e.id""", "anterior", "posterior")
            datos["bajas_operativas"] = filas("SELECT * FROM bajas_principal WHERE jornada=? ORDER BY instante")
            datos["periodos_principal"] = filas("SELECT * FROM periodos_principal WHERE jornada=? ORDER BY id", "entorno")
            datos["referencias"] = filas("""SELECT v.* FROM verificaciones v WHERE v.jornada=? ORDER BY v.id""", "codigos")
            previas = {}
            for referencia in datos["referencias"]:
                objetivo = referencia["objetivo"]
                referencia["anterior"] = previas.get(objetivo)
                previas[objetivo] = {"estado": referencia["estado"], "codigos": referencia["codigos"]}
            datos["revisiones_deteccion"] = filas("""SELECT d.* FROM revisiones_deteccion d
                JOIN intentos i ON i.id=d.intento WHERE i.jornada=? ORDER BY d.id""")
            datos["observaciones"] = filas("""SELECT o.*, (SELECT json_group_array(categoria) FROM categorias_observacion
                WHERE observacion=o.id) AS categorias FROM observaciones_campo o WHERE jornada=? ORDER BY id""", "categorias")
            return datos
