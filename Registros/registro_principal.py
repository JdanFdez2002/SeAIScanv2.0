"""Diario de entrega local. Solo la instancia operativa suscrita produce eventos."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from threading import Lock, local
from uuid import uuid4

from Registros.almacen import BASE, Almacen, ahora, serializar
from Registros.evaluacion import EvaluacionCampo, interrumpir_intentos, reserva_productor
from Registros.proyeccion_principal import aplicar


COMPATIBLES = """SELECT j.id,j.nombre,j.fecha,j.estado FROM jornadas j
    LEFT JOIN registro_principal p ON p.jornada=j.id
    WHERE j.estado IN ('creada','activa')
    AND p.cierre IS NULL AND (p.origen IS NULL OR p.origen=?) AND NOT EXISTS (
        SELECT 1 FROM inspecciones_campo c JOIN sesiones s ON s.id=c.sesion_id
        WHERE c.jornada=j.id AND s.principal=0 AND s.fin IS NULL)"""


def _instantanea(repo, origen):
    def filas(sql, ids):
        return repo.filas(sql, (serializar(list(ids)),)) if ids else []

    historial = filas("SELECT * FROM historial WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id",
                      repo.anotaciones)
    lecturas = filas("""SELECT l.*,li.intento_id,li.candidato AS indice,li.recorte,s.incluida FROM lecturas l
        LEFT JOIN lecturas_intento li ON li.lectura_id=l.id LEFT JOIN seleccion_camion s ON s.lectura_id=l.id
        WHERE l.id IN (SELECT value FROM json_each(?))""", {h["lectura_id"] for h in historial if h["lectura_id"]})
    intentos = filas("SELECT * FROM intentos WHERE id IN (SELECT value FROM json_each(?))", repo.intentos_modificados)
    for intento in intentos:
        if intento["estado"] != "en curso" and intento["archivo"]:
            intento["sugeridos"] = EvaluacionCampo.sugerencias_originales(repo, intento["id"])
    sesiones = {h["sesion_id"] for h in historial} | {l["sesion_id"] for l in lecturas}
    sesiones.update(i["sesion_original_id"] for i in intentos)
    archivos = {i["archivo"] for i in intentos}
    for h in historial:
        h["sugerida"] = repo.sugerencias_seleccion.get(h["lectura_id"])
    for l in lecturas:
        l["evidencias"] = repo.filas("SELECT * FROM evidencias WHERE lectura_id=? ORDER BY id", (l["id"],))
        archivos.update(e["archivo"] for e in l["evidencias"])
    return dict(origen=origen, instante=ahora(), intentos=intentos, lecturas=lecturas, historial=historial,
                sesiones=filas("SELECT * FROM sesiones WHERE id IN (SELECT value FROM json_each(?))", sesiones),
                archivos={a["sha256"]: a["ruta"] for a in filas(
                    "SELECT * FROM archivos WHERE sha256 IN (SELECT value FROM json_each(?))", archivos)},
                bajas=repo.bajas)


class RegistroPrincipal:
    def __init__(self, operativo, destino):
        self.operativo = operativo
        self.destino = Path(destino).resolve()
        self.tecnico = None
        self.jornada = self.nombre = self.propiedad = None
        self.error = ""
        self.contadores = (0, 0, 0)
        self._cola = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Entrega a Laboratorio")
        self._mutex = Lock()
        self.escritura = Lock()
        self._captura = local()
        self._enviando = False
        self._generacion = 0
        self._reserva = []
        self._inspecciones_entregadas = set()
        with operativo.transaccion() as repo:
            self.origen = repo.db.execute("SELECT id FROM identidad_operativa").fetchone()[0]
            self.pendientes = self._cantidad(repo)

        if (self.destino / BASE).is_file():
            try:
                self.restaurar()
            except Exception as exc:
                self.error = str(exc)

    def vinculacion_disponible(self):
        ruta = self.destino / BASE
        if not ruta.is_file():
            return None
        with closing(sqlite3.connect(ruta.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            fila = db.execute("""SELECT p.jornada,p.carpeta FROM registro_principal p JOIN jornadas j ON j.id=p.jornada
                WHERE p.origen=? AND p.activo=1 AND j.estado='activa'""", (self.origen,)).fetchone()
            if fila and (not fila[1] or Path(fila[1]) == self.operativo.carpeta):
                return fila[0]
            return None

    def inspecciones_vinculadas(self):
        jornada = self.jornada
        if not jornada:
            return None, set()
        with self._mutex:
            ids = {sesion["id"] for _, id_jornada, datos in self._reserva if id_jornada == jornada
                   for sesion in datos.get("sesiones", ())}
        with self.operativo.transaccion() as repo:
            ids.update(f[0] for f in repo.db.execute("""SELECT DISTINCT json_extract(s.value,'$.id')
                FROM envios_tecnicos e, json_each(e.datos,'$.sesiones') s
                WHERE e.destino=? AND e.jornada=?""", (str(self.destino), jornada)))
        with self._mutex:
            ids.update(self._inspecciones_entregadas)
        return jornada, ids

    def restaurar(self):
        self.propiedad = self._reservar()
        try:
            with self.operativo.transaccion() as repo:
                self.pendientes = self._cantidad(repo)
                finales = {f[0] for f in repo.db.execute("""SELECT jornada FROM envios_tecnicos
                    WHERE destino=? AND json_type(datos,'$.fin') IS NOT NULL""", (str(self.destino),))}
            with self._abrir().transaccion(escribir=True) as repo:
                candidatas = repo.filas("""SELECT j.id,j.nombre,p.cierre,p.carpeta,
                    (SELECT max(id) FROM periodos_principal WHERE jornada=j.id) AS periodo FROM jornadas j
                    JOIN registro_principal p ON j.id=p.jornada
                    WHERE p.origen=? AND p.activo=1 AND j.estado='activa'""", (self.origen,))
                if len(candidatas) == 1:
                    self._cargar_inspecciones(repo, candidatas[0]["id"])
            if len(candidatas) > 1:
                raise ValueError("Hay varias vinculaciones anteriores. Revise las jornadas en Laboratorio.")
            if candidatas and candidatas[0]["id"] not in finales:
                fila = candidatas[0]
                if fila["periodo"] is None:
                    raise ValueError("La vinculación carece de un período técnico recuperable.")
                if fila["carpeta"] and Path(fila["carpeta"]) != self.operativo.carpeta:
                    raise ValueError("La vinculación pertenece a otra ubicación del almacén operativo.")
                if not fila["carpeta"]:
                    with self.tecnico.transaccion(escribir=True) as repo:
                        repo.db.execute("UPDATE registro_principal SET carpeta=? WHERE jornada=?",
                                        (str(self.operativo.carpeta), fila["id"]))
                self.periodo = fila["periodo"]
                self.jornada, self.nombre = fila["id"], fila["nombre"]
                if fila["cierre"]:
                    self._marcar_limite()
                self.operativo.observador = self
            if self.pendientes:
                self.reintentar()
            if self.jornada:
                if self.cierre_solicitado():
                    self.finalizar()
                else:
                    with self.tecnico.transaccion(escribir=True) as repo:
                        interrumpir_intentos(repo, self.jornada, "Principal se interrumpió durante la captura")
                        self._contar(repo, self.jornada)
                    self._incorporar_inspeccion()
        finally:
            if not self.jornada and self.propiedad is not None:
                self.propiedad.close()
                self.propiedad = None

    def _marcar_limite(self):
        with self.operativo.transaccion(escribir=True, observar=False) as repo:
            repo.db.execute("INSERT OR IGNORE INTO cierres_tecnicos VALUES (?,?,?)",
                            (str(self.destino), self.jornada, self.periodo))

    def cierre_solicitado(self):
        with self.operativo.transaccion() as repo:
            return self.jornada if self.jornada and not self._admitir(repo) else None

    def _admitir(self, repo):
        return self.jornada is not None and not repo.db.execute("""SELECT 1 FROM cierres_tecnicos
            WHERE destino=? AND jornada=? AND periodo=?""",
            (str(self.destino), self.jornada, self.periodo)).fetchone()

    @contextmanager
    def captura(self):
        if self.jornada:
            with self.operativo.transaccion() as repo:
                admitida = self._admitir(repo)
        else:
            admitida = False
        self._captura.admitida = admitida
        try:
            yield
        finally:
            del self._captura.admitida

    @property
    def en_memoria(self):
        with self._mutex:
            return len(self._reserva)

    def _cantidad(self, repo):
        return repo.db.execute("SELECT count(*) FROM envios_tecnicos WHERE destino=?", (str(self.destino),)).fetchone()[0]

    def _abrir(self):
        if self.destino.is_relative_to(self.operativo.carpeta) or self.operativo.carpeta.is_relative_to(self.destino):
            raise ValueError("Seleccione almacenes técnicos y operativos en carpetas independientes.")
        if self.tecnico is None:
            self.tecnico = Almacen(self.destino, ambito="laboratorio")
        return self.tecnico

    def compatibles(self):
        with self._abrir().transaccion() as repo:
            return repo.filas(COMPATIBLES + " ORDER BY j.fecha DESC,j.nombre", (self.origen,))

    def _reservar(self):
        try:
            return reserva_productor(self.operativo.carpeta)
        except sqlite3.OperationalError as exc:
            raise RuntimeError(f"No se pudo reservar la entrega técnica de este almacén: {exc}") from exc

    @contextmanager
    def _reserva_entrega(self):
        reserva = None if self.propiedad is not None else self._reservar()
        try:
            yield
        finally:
            if reserva is not None:
                reserva.close()

    def iniciar(self, *, nombre=None, jornada=None, entorno=None):
        if self.jornada or bool(nombre) == bool(jornada):
            raise ValueError("Indique una jornada existente o el nombre de una nueva.")
        self.propiedad = self._reservar()
        try:
            self.reintentar()
            with self._abrir().transaccion(escribir=True) as repo:
                if repo.db.execute("SELECT 1 FROM registro_principal WHERE origen=? AND activo=1",
                                   (self.origen,)).fetchone():
                    raise ValueError("Ya existe un registro técnico activo para este almacén.")
                if nombre:
                    jornada = EvaluacionCampo.crear_en(repo, nombre.strip(), date.today(), **(entorno or {}))
                fila = repo.db.execute(COMPATIBLES + " AND j.id=?", (self.origen, jornada)).fetchone()
                if not fila:
                    raise ValueError("La jornada ya no es compatible con la operación de Principal.")
                if fila["estado"] == "creada":
                    repo.db.execute("UPDATE jornadas SET estado='activa' WHERE id=?", (jornada,))
                    repo.db.execute("INSERT INTO cambios_jornada(jornada,instante,estado) VALUES (?,?,'activa')",
                                    (jornada, ahora()))
                repo.db.execute("""INSERT INTO registro_principal(jornada,origen,activo,carpeta) VALUES (?,?,1,?)
                    ON CONFLICT(jornada) DO UPDATE SET activo=1,cierre=NULL,carpeta=excluded.carpeta""",
                    (jornada, self.origen, str(self.operativo.carpeta)))
                repo.db.execute("""UPDATE periodos_principal SET interrumpido=1
                    WHERE jornada=? AND fin IS NULL""", (jornada,))
                interrumpir_intentos(repo, jornada, "Principal terminó antes de cerrar el intento")
                repo.db.execute("""INSERT INTO periodos_principal(jornada,inicio,entorno)
                    VALUES (?,?,?)""", (jornada, ahora(), serializar(entorno or {})))
                self.periodo = repo.db.execute("SELECT last_insert_rowid()").fetchone()[0]
                self._cargar_inspecciones(repo, jornada)
                self._contar(repo, jornada)
            self.jornada, self.nombre = jornada, fila["nombre"]
            self.operativo.observador = self
            self._incorporar_inspeccion()
        except BaseException:
            self.propiedad.close()
            self.operativo.observador = self.propiedad = self.jornada = self.nombre = None
            raise

    def _incorporar_inspeccion(self):
        with self.escritura:
            with self.operativo.transaccion(escribir=True, observar=False) as repo:
                if not self._admitir(repo) or not (id_ := repo.activa()):
                    return
                datos = _instantanea(repo, self.origen)
                datos["sesiones"] = [repo.coleccion("sesion", id_)]
                evento = f"inspeccion/{self.jornada}/{self.periodo}/{id_}"
                envio = self._preparar_envio(repo, (evento, self.jornada, datos))
            self.publicar(envio)

    def _guardar(self, repo, evento, jornada, datos):
        repo.db.execute("INSERT OR IGNORE INTO envios_tecnicos(evento,jornada,destino,datos) VALUES (?,?,?,?)",
                        (evento, jornada, str(self.destino), serializar(datos)))
        repo.db.executemany("INSERT OR IGNORE INTO archivos_por_enviar VALUES (?,?)",
                            [(evento, clave) for clave in datos.get("archivos", {})])

    def archivos_reservados(self):
        with self._mutex:
            return {clave for _, _, datos in self._reserva for clave in datos.get("archivos", {})}

    def preparar(self, repo):
        if not (repo.intentos_modificados or repo.anotaciones or repo.bajas):
            return None
        admitida = getattr(self._captura, "admitida", None)
        if not (self._admitir(repo) if admitida is None else admitida):
            return None
        evento = (uuid4().hex, self.jornada, _instantanea(repo, self.origen))
        return self._preparar_envio(repo, evento)

    def _preparar_envio(self, repo, evento):
        repo.db.execute("SAVEPOINT envio")
        try:
            with self._mutex:
                if self._reserva:
                    return evento
            self._guardar(repo, *evento)
        except Exception as exc:
            repo.db.execute("ROLLBACK TO envio")
            self.error = f"No se pudo guardar el envío local: {exc}"
            return evento
        finally:
            repo.db.execute("RELEASE envio")
        return True

    def publicar(self, envio):
        with self._mutex:
            if envio is not True:
                self._reserva.append(envio)
            self.pendientes += 1
            self._generacion += 1
        self._programar()

    def _programar(self):
        with self._mutex:
            if not self._enviando and not self.error:
                self._enviando = True
                self._cola.submit(self._entregar)

    def _cargar_inspecciones(self, repo, jornada):
        ids = {r[0] for r in repo.db.execute("SELECT fuente FROM sesiones_principal WHERE jornada=?", (jornada,))}
        with self._mutex:
            self._inspecciones_entregadas = ids

    def _contar(self, repo, jornada):
        self.contadores = tuple(repo.db.execute("""SELECT
            (SELECT count(*) FROM sesiones_principal WHERE jornada=?1),
            (SELECT count(*) FROM intentos WHERE jornada=?1 AND archivo IS NOT NULL),
            (SELECT count(*) FROM lecturas_principal WHERE jornada=?1)""", (jornada,)).fetchone())

    def _entregar(self):
        with self._mutex:
            generacion = self._generacion
        try:
            self._vaciar()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            with self._mutex:
                self._enviando = False
                nuevos = generacion != self._generacion
            # Un commit pudo llegar entre la última consulta y la liberación del trabajador.
            if nuevos and not self.error:
                self._programar()

    def _vaciar(self):
        while True:
            with self.operativo.transaccion() as repo:
                envio = repo.db.execute("""SELECT * FROM envios_tecnicos WHERE destino=?
                    ORDER BY orden LIMIT 1""", (str(self.destino),)).fetchone()
                if envio is None:
                    with self._mutex:
                        self.pendientes = len(self._reserva)
                    return
            datos = json.loads(envio["datos"])
            with self._abrir().transaccion(escribir=True) as repo:
                if "fin" in datos:
                    # Publica la finalización y confirma el último acuse de forma atómica.
                    ruta = (self.operativo.carpeta / BASE).as_uri() + "?mode=rw"
                    repo.db.execute("ATTACH DATABASE ? AS operativo", (ruta,))
                    repo.db.execute("DELETE FROM operativo.envios_tecnicos WHERE evento=?", (envio["evento"],))
                aplicar(repo, envio["evento"], envio["jornada"], datos, self.operativo.carpeta)
                self._contar(repo, envio["jornada"])
            if self.jornada == envio["jornada"]:
                with self._mutex:
                    self._inspecciones_entregadas.update(s["id"] for s in datos.get("sesiones", ()))
            huerfanas = []
            if "fin" not in datos:
                with self.escritura, self.operativo.transaccion(escribir=True, observar=False) as repo:
                    repo.db.execute("DELETE FROM envios_tecnicos WHERE evento=?", (envio["evento"],))
                    repo.archivos_reservados = self.archivos_reservados()
                    huerfanas = repo.retirar_archivos_huerfanos(datos.get("archivos", {}))
            with self._mutex:
                self.pendientes = max(0, self.pendientes - 1)
            self.operativo.retirar_evidencias(huerfanas)

    def recuperar(self):
        try:
            if self.jornada:
                self.reintentar()
            else:
                self.error = ""
                self.restaurar()
        except Exception as exc:
            self.error = str(exc)
            raise

    def reintentar(self):
        def recuperar():
            with self._mutex:
                reserva = self._reserva.copy()
            if reserva:
                with self.operativo.transaccion(escribir=True, observar=False) as repo:
                    for evento in reserva:
                        self._guardar(repo, *evento)
                with self._mutex:
                    del self._reserva[:len(reserva)]
            self._vaciar()
            self.error = ""
        try:
            with self._reserva_entrega():
                self._cola.submit(recuperar).result()
        except Exception as exc:
            self.error = str(exc)
            raise

    def finalizar(self):
        if not self.jornada:
            raise ValueError("No hay una jornada técnica activa.")
        self._marcar_limite()
        with self.operativo.transaccion(escribir=True, observar=False) as repo:
            with self._mutex:
                reserva = self._reserva.copy()
            for evento in reserva:
                self._guardar(repo, *evento)
            self._guardar(repo, uuid4().hex, self.jornada, dict(origen=self.origen, fin=ahora()))
        with self._mutex:
            del self._reserva[:len(reserva)]
            self.pendientes += 1
        self.operativo.observador = self.jornada = self.nombre = None
        try:
            self.reintentar()
        finally:
            self.propiedad.close()
            self.propiedad = None

    def cerrar(self):
        if self.en_memoria:
            raise RuntimeError("Quedan registros técnicos únicamente en memoria.")
        self._cola.shutdown(wait=True)
        self.operativo.observador = None
        if self.propiedad is None:
            return
        try:
            with self.tecnico.transaccion(escribir=True) as repo:
                solicitud = repo.db.execute("""SELECT cierre FROM registro_principal
                    WHERE jornada=? AND activo=1 AND cierre IS NOT NULL""", (self.jornada,)).fetchone()
                if solicitud and not self.pendientes:
                    EvaluacionCampo.cerrar_periodo(repo, self.jornada, ahora())
                # Un cierre solicitado después de este punto encontrará libre al productor.
                self.propiedad.close()
                self.propiedad = None
        finally:
            if self.propiedad is not None:
                self.propiedad.close()
                self.propiedad = None
