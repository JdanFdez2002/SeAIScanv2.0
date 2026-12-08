"""Persistencia SQLite y archivo inmutable de evidencias. Solo biblioteca estándar."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from Identificadores.reglas import normalizar_patente
from Registros.esquema_campo import instalar as instalar_campo, instalar_origen_principal
from Registros.seleccion import codigo_vigente

BASE = "registros.sqlite3"
FOTOS = "evidencias-registros"
ESQUEMA = (
    """CREATE TABLE sesiones (
        id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, inicio TEXT NOT NULL, fin TEXT)""",
    "CREATE UNIQUE INDEX sesion_activa ON sesiones((1)) WHERE fin IS NULL",
    """CREATE TABLE grupos (
        id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, creacion TEXT NOT NULL)""",
    "CREATE TABLE importaciones (sha256 TEXT PRIMARY KEY)",
    """CREATE TABLE lecturas (
        id INTEGER PRIMARY KEY, instante TEXT NOT NULL, origen_fecha TEXT NOT NULL CHECK(origen_fecha IN ('ingreso','aportada')),
        texto_original TEXT NOT NULL, texto_normalizado TEXT NOT NULL, tipo_original TEXT NOT NULL,
        codigo TEXT NOT NULL, tipo TEXT NOT NULL, confianza_ocr REAL CHECK(confianza_ocr BETWEEN 0 AND 1),
        validacion TEXT NOT NULL, candidato TEXT,
        estado TEXT NOT NULL DEFAULT 'vigente' CHECK(estado IN ('vigente','obsoleta','descartada')),
        sesion_id INTEGER REFERENCES sesiones, grupo_id INTEGER REFERENCES grupos,
        importacion TEXT REFERENCES importaciones)""",
    "CREATE INDEX lecturas_instante ON lecturas(instante)",
    "CREATE INDEX lecturas_sesion ON lecturas(sesion_id)",
    "CREATE INDEX lecturas_grupo ON lecturas(grupo_id)",
    "CREATE INDEX lecturas_importacion ON lecturas(importacion)",
    "CREATE TABLE archivos (sha256 TEXT PRIMARY KEY, ruta TEXT UNIQUE NOT NULL)",
    """CREATE TABLE evidencias (
        id INTEGER PRIMARY KEY, lectura_id INTEGER NOT NULL REFERENCES lecturas,
        rol TEXT NOT NULL CHECK(rol IN ('original','recorte')), nombre TEXT NOT NULL,
        archivo TEXT REFERENCES archivos, limites TEXT)""",
    "CREATE INDEX evidencias_lectura ON evidencias(lectura_id)",
    """CREATE TABLE historial (
        id INTEGER PRIMARY KEY, instante TEXT NOT NULL, accion TEXT NOT NULL, motivo TEXT NOT NULL,
        lectura_id INTEGER REFERENCES lecturas, sesion_id INTEGER REFERENCES sesiones,
        grupo_id INTEGER REFERENCES grupos, anterior TEXT, posterior TEXT,
        CHECK ((lectura_id IS NOT NULL)+(sesion_id IS NOT NULL)+(grupo_id IS NOT NULL)=1))""",
    "CREATE INDEX historial_lectura ON historial(lectura_id)",
)

VISTA_RESUMEN = """CREATE VIEW resumen AS SELECT l.id, l.instante, l.origen_fecha, l.tipo, l.tipo_original,
        l.texto_original, l.texto_normalizado, l.codigo, l.confianza_ocr, l.validacion, l.estado,
        l.sesion_id, s.nombre AS sesion, l.grupo_id, g.nombre AS grupo, l.origen, l.motivo_fallo,
        (l.codigo='' AND l.motivo_fallo IS NOT NULL) AS codigo_pendiente,
        CASE
            WHEN EXISTS (SELECT 1 FROM historial h WHERE h.lectura_id=l.id AND h.accion='corrección manual')
                THEN 'corregida'
            WHEN l.motivo_fallo IS NOT NULL AND l.codigo<>'' THEN 'manual'
            ELSE l.origen
        END AS modo
        FROM lecturas l LEFT JOIN sesiones s ON s.id=l.sesion_id
        LEFT JOIN grupos g ON g.id=l.grupo_id"""


def ahora():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def serializar(valor):
    return json.dumps(valor, ensure_ascii=False, allow_nan=False)


@contextmanager
def destino_atomico(destino):
    with NamedTemporaryFile(dir=destino.parent, prefix=".registros-", suffix=".tmp", delete=False) as f:
        temporal = Path(f.name)
    try:
        yield temporal
        temporal.replace(destino)
    finally:
        temporal.unlink(missing_ok=True)


class Almacen:
    def __init__(self, carpeta, *, ambito="operacion"):
        if ambito not in ("operacion", "laboratorio"):
            raise ValueError("Ámbito de Registros desconocido.")
        self.carpeta = Path(carpeta).resolve()
        self.ambito = ambito
        self.observador = None
        self.carpeta.mkdir(parents=True, exist_ok=True)
        with self.transaccion(escribir=True) as repo:
            db = repo.db
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                for sentencia in ESQUEMA:
                    db.execute(sentencia)
            elif version not in (1, 2, 3, 4, 5, 6, 7, 8, 9) or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='view' AND name='resumen'"
            ).fetchone():
                raise ValueError(f"Base de Registros desconocida o versión incompatible ({version}).")
            if version < 2:
                db.execute("""ALTER TABLE lecturas ADD COLUMN origen TEXT NOT NULL DEFAULT 'automática'
                              CHECK(origen IN ('automática','manual'))""")
                db.execute("ALTER TABLE lecturas ADD COLUMN motivo_fallo TEXT")
                if version == 1:
                    db.execute("""UPDATE lecturas SET origen='manual'
                        WHERE candidato IS NULL OR (
                            EXISTS (SELECT 1 FROM json_each(candidato, '$.evidencias') e,
                                           json_each(e.value, '$.regiones') r)
                            AND NOT EXISTS (SELECT 1 FROM json_each(candidato, '$.evidencias') e,
                                                json_each(e.value, '$.regiones') r
                                            WHERE json_extract(r.value, '$.metodo') IS NOT 'Manual')
                        )""")
                    db.execute("DROP VIEW resumen")
                db.execute(VISTA_RESUMEN)
                db.execute("PRAGMA user_version=2")
            if version < 3:
                db.execute("CREATE TABLE ambito (nombre TEXT PRIMARY KEY)")
                db.execute("INSERT INTO ambito VALUES (?)", (ambito if version == 0 else "operacion",))
                db.execute("""CREATE TABLE intentos (
                    id TEXT PRIMARY KEY, jornada TEXT NOT NULL, objetivo TEXT NOT NULL,
                    sesion_id INTEGER REFERENCES sesiones, inicio TEXT NOT NULL, fuente TEXT NOT NULL,
                    numero INTEGER, archivo TEXT REFERENCES archivos, fecha_foto TEXT, origen_fecha TEXT,
                    estado TEXT NOT NULL, traza TEXT NOT NULL, UNIQUE(jornada, objetivo, numero))""")
                db.execute("""CREATE TABLE lecturas_intento (
                    lectura_id INTEGER PRIMARY KEY REFERENCES lecturas, intento_id TEXT NOT NULL REFERENCES intentos,
                    candidato INTEGER, recorte INTEGER, UNIQUE(intento_id, candidato))""")
                db.execute("CREATE INDEX intento_lecturas ON lecturas_intento(intento_id)")
                db.execute("""CREATE TABLE verificaciones (
                    id INTEGER PRIMARY KEY, jornada TEXT NOT NULL, objetivo TEXT NOT NULL,
                    instante TEXT NOT NULL, operador TEXT NOT NULL, codigos TEXT NOT NULL)""")
                db.execute("PRAGMA user_version=3")
            if db.execute("SELECT nombre FROM ambito").fetchone()[0] != ambito:
                raise ValueError("La carpeta de Registros pertenece al otro ámbito de trabajo.")
            if version < 4:
                db.execute("""CREATE TABLE seleccion_camion (
                    lectura_id INTEGER PRIMARY KEY REFERENCES lecturas, incluida INTEGER NOT NULL
                    CHECK(incluida IN (0,1)))""")
                db.execute("PRAGMA user_version=4")
            if version < 5:
                db.execute("CREATE TABLE secuencias (tabla TEXT PRIMARY KEY, ultimo INTEGER NOT NULL)")
                for tabla in ("lecturas", "sesiones"):
                    db.execute(f"INSERT INTO secuencias SELECT ?,coalesce(max(id),0) FROM {tabla}", (tabla,))
                db.execute("ALTER TABLE intentos ADD COLUMN sesion_original_id INTEGER")
                db.execute("UPDATE intentos SET sesion_original_id=sesion_id")
                db.execute("PRAGMA user_version=5")
            if ambito == "laboratorio" and version < 6:
                instalar_campo(db)
                db.execute("PRAGMA user_version=6")
            if ambito == "laboratorio" and version < 7:
                db.execute("""CREATE TABLE ediciones_jornada (
                    id INTEGER PRIMARY KEY, jornada TEXT NOT NULL REFERENCES jornadas, instante TEXT NOT NULL,
                    operador TEXT NOT NULL, anterior TEXT NOT NULL, posterior TEXT NOT NULL)""")
                db.execute("PRAGMA user_version=7")
            if version < 8:
                if ambito == "laboratorio":
                    instalar_origen_principal(db)
                else:
                    db.execute("CREATE TABLE identidad_operativa (id TEXT PRIMARY KEY)")
                    db.execute("INSERT INTO identidad_operativa VALUES (?)", (uuid4().hex,))
                    db.execute("""CREATE TABLE envios_tecnicos (orden INTEGER PRIMARY KEY AUTOINCREMENT,
                        evento TEXT UNIQUE NOT NULL, jornada TEXT NOT NULL, destino TEXT NOT NULL, datos TEXT NOT NULL)""")
                    db.execute("""CREATE TABLE archivos_por_enviar (evento TEXT REFERENCES envios_tecnicos(evento)
                        ON DELETE CASCADE, archivo TEXT REFERENCES archivos, PRIMARY KEY(evento,archivo))""")
                    db.execute("CREATE INDEX pendientes_archivo ON archivos_por_enviar(archivo)")
                db.execute("PRAGMA user_version=8")
            if version < 9:
                if ambito == "laboratorio":
                    db.execute("ALTER TABLE registro_principal ADD COLUMN cierre TEXT")
                    db.execute("ALTER TABLE registro_principal ADD COLUMN carpeta TEXT")
                    db.execute("CREATE TABLE jornadas_eliminadas (id TEXT PRIMARY KEY)")
                else:
                    db.execute("""CREATE TABLE cierres_tecnicos (destino TEXT, jornada TEXT, periodo INTEGER,
                        PRIMARY KEY(destino,jornada,periodo))""")
                db.execute("PRAGMA user_version=9")

    @contextmanager
    def transaccion(self, *, escribir=False, observar=True):
        observador = self.observador if escribir and observar else None
        with observador.escritura if observador else nullcontext():
            with self._transaccion(escribir, observador) as repo:
                yield repo

    @contextmanager
    def _transaccion(self, escribir, observador):
        with closing(sqlite3.connect(self.carpeta / BASE, timeout=15, isolation_level=None, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if escribir else "BEGIN")
            repo = Repositorio(db, self.carpeta, self.ambito)
            if observador:
                repo.archivos_reservados = observador.archivos_reservados()
            try:
                yield repo
                envio = observador.preparar(repo) if observador else None
                db.commit()
            except BaseException:
                # Aún tenemos el bloqueo de escritura. Ningún otro escritor usa estos archivos.
                if db.in_transaction:
                    try:
                        for ruta in repo.nuevos:
                            ruta.unlink(missing_ok=True)
                    finally:
                        db.rollback()
                raise
        if envio:
            observador.publicar(envio)

    def destino_salida(self, ruta):
        destino = Path(ruta).resolve()
        if destino.parent == self.carpeta and destino.name.lower().startswith(BASE):
            raise ValueError("Seleccione un archivo distinto de la base de datos.")
        if destino.is_relative_to(self.carpeta / FOTOS):
            raise ValueError("Seleccione un destino fuera de las evidencias.")
        return destino

    def respaldo(self, destino):
        destino = self.destino_salida(destino)
        if destino.suffix.lower() != ".zip":
            raise ValueError("El respaldo requiere un destino con extensión .zip.")
        # Protege los archivos del inventario durante la copia y la compresión.
        with self.transaccion(escribir=True), TemporaryDirectory() as tmp, destino_atomico(destino) as salida:
            copia = Path(tmp) / BASE
            with closing(sqlite3.connect(copia)) as bd, closing(sqlite3.connect(self.carpeta / BASE)) as origen:
                origen.backup(bd)
                with ZipFile(salida, "w") as zipfile:
                    zipfile.write(copia, BASE)
                    for (ruta,) in bd.execute("SELECT ruta FROM archivos"):
                        zipfile.write(ruta_evidencia(self.carpeta, ruta), ruta)
        return destino

    def retirar_evidencias(self, rutas):
        """Retira archivos después del commit, comprobando si se volvieron a registrar."""
        fallidas = []
        if rutas:
            with self.transaccion(escribir=True) as repo:
                for ruta in rutas:
                    if repo.db.execute("SELECT 1 FROM archivos WHERE ruta=?", (ruta,)).fetchone():
                        continue
                    try:
                        ruta_evidencia(self.carpeta, ruta).unlink(missing_ok=True)
                    except (OSError, ValueError):
                        fallidas.append(ruta)
        return fallidas


def ruta_evidencia(carpeta, relativa):
    ruta = (carpeta / relativa).resolve()
    if Path(relativa).is_absolute() or not ruta.is_relative_to(carpeta / FOTOS):
        raise ValueError("Ruta de evidencia fuera del almacén.")
    return ruta


class Repositorio:
    def __init__(self, db, carpeta, ambito="operacion"):
        self.db = db
        self.carpeta = carpeta
        self.ambito = ambito
        self.intentos_modificados = []
        self.anotaciones = []
        self.bajas = []
        self.sugerencias_seleccion = {}
        self.archivos_reservados = set()
        self.nuevos = []
        self.fuentes = {}

    def filas(self, sql, params=()):
        return [dict(f) for f in self.db.execute(sql, params)]

    def siguiente_id(self, tabla):
        return self.db.execute("UPDATE secuencias SET ultimo=ultimo+1 WHERE tabla=? RETURNING ultimo",
                               (tabla,)).fetchone()[0]

    def iniciar_importacion(self, firma):
        nueva = self.db.execute("INSERT OR IGNORE INTO importaciones VALUES (?)", (firma,)).rowcount
        if not nueva:
            return [r[0] for r in self.db.execute("SELECT id FROM lecturas WHERE importacion=? ORDER BY id", (firma,))]
        return None

    def archivar(self, fuente):
        fuente = fuente.resolve()
        if fuente in self.fuentes:
            return self.fuentes[fuente]
        raiz = self.carpeta / FOTOS
        if fuente.is_relative_to(raiz) and fuente.is_file():
            relativa = fuente.relative_to(self.carpeta).as_posix()
            fila = self.db.execute("SELECT sha256 FROM archivos WHERE ruta=?", (relativa,)).fetchone()
            if fila:
                return fila[0], relativa
        raiz.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=raiz, delete=False) as f:
            tmp = Path(f.name)
        try:
            with fuente.open("rb") as entrada, tmp.open("wb") as salida:
                firma = hashlib.sha256()
                while bloque := entrada.read(1024 * 1024):
                    firma.update(bloque)
                    salida.write(bloque)
                salida.flush()
                os.fsync(salida.fileno())
            clave = firma.hexdigest()
            fila = self.db.execute("SELECT ruta FROM archivos WHERE sha256=?", (clave,)).fetchone()
            relativa = fila[0] if fila else f"{FOTOS}/{clave[:2]}/{clave}{fuente.suffix.lower()}"
            ruta = ruta_evidencia(self.carpeta, relativa)
            if not fila or not ruta.is_file():
                ruta.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, ruta)
                if not fila:
                    self.nuevos.append(ruta)
                    self.db.execute("INSERT INTO archivos VALUES (?,?)", (clave, relativa))
            self.fuentes[fuente] = (clave, relativa)
            return clave, relativa
        finally:
            tmp.unlink(missing_ok=True)

    def insertar_lectura(self, datos):
        id_ = self.siguiente_id("lecturas")
        return self.db.execute("""INSERT INTO lecturas
            (id,instante,origen_fecha,texto_original,texto_normalizado,tipo_original,codigo,tipo,
             confianza_ocr,validacion,candidato,sesion_id,importacion,origen,motivo_fallo)
            VALUES (:id,:instante,:origen_fecha,:original,:normalizado,:tipo,:normalizado,:tipo,
             :confianza,:validacion,:candidato,:sesion_id,:importacion,:origen,:motivo_fallo)""", dict(datos, id=id_)).lastrowid

    def intento(self, intento_id, *, con_traza=False):
        campos = "i.*" if con_traza else "i.archivo,i.fecha_foto,i.origen_fecha,i.sesion_id,i.jornada,i.objetivo"
        fila = self.db.execute(f"""SELECT {campos}, a.ruta AS foto FROM intentos i
            LEFT JOIN archivos a ON a.sha256=i.archivo WHERE i.id=?""", (intento_id,)).fetchone()
        if fila is None:
            raise ValueError(f"No existe el intento {intento_id}.")
        return dict(fila)

    def enlazar_intento(self, lectura, intento, candidato=None, recorte=None):
        self.db.execute("INSERT INTO lecturas_intento VALUES (?,?,?,?)", (lectura, intento, candidato, recorte))

    def verificar(self, referencia, estado="verificado", intento=None):
        return self.db.execute("""INSERT INTO verificaciones(jornada,objetivo,instante,operador,codigos,estado,intento)
            VALUES (?,?,?,?,?,?,?)""", (referencia.jornada_id, referencia.objetivo_id, ahora(), referencia.operador,
            serializar(referencia.codigos), estado, intento)).lastrowid

    def evidencia(self, lectura_id, rol, nombre, clave, limites):
        self.db.execute("INSERT INTO evidencias(lectura_id,rol,nombre,archivo,limites) VALUES (?,?,?,?,?)",
                        (lectura_id, rol, nombre, clave, serializar(limites) if limites else None))

    def anotar(self, entidad, id_, accion, antes=None, despues=None, motivo=""):
        columna = {"lectura": "lectura_id", "sesion": "sesion_id", "grupo": "grupo_id"}[entidad]
        fila = self.db.execute(f"""INSERT INTO historial(instante,accion,{columna},anterior,posterior,motivo)
            VALUES (?,?,?,?,?,?)""", (ahora(), accion, id_, serializar(antes), serializar(despues), motivo))
        self.anotaciones.append(fila.lastrowid)

    def listar(self, f, inicio=None, fin=None, *, codigo_pendiente=None, con_seleccion=False):
        filtros = []
        params = []
        for campo in ("tipo", "validacion", "estado", "sesion_id", "grupo_id"):
            valor = getattr(f, campo)
            if valor is not None:
                filtros.append(f"{campo}=?")
                params.append(valor)
        for condicion, valor in (("instante>=?", inicio), ("instante<?", fin),
                                 ("confianza_ocr>=?", f.confianza_min), ("confianza_ocr<=?", f.confianza_max)):
            if valor is not None:
                filtros.append(condicion)
                params.append(valor)
        if f.codigo:
            self.db.create_function("normalizar_patente", 1, normalizar_patente, deterministic=True)
            filtros.append("(instr(upper(codigo),upper(?)) OR instr(upper(texto_original),upper(?)) "
                           "OR instr(upper(texto_normalizado),upper(?)) "
                           "OR (tipo='Patente' AND upper(normalizar_patente(codigo))=upper(?)))")
            params.extend([f.codigo] * 3 + [normalizar_patente(f.codigo)])
        if f.vinculada is not None:
            filtros.append("(sesion_id IS NOT NULL OR grupo_id IS NOT NULL)=?")
            params.append(f.vinculada)
        if codigo_pendiente is not None:
            filtros.append("codigo_pendiente=?")
            params.append(codigo_pendiente)
        where = " WHERE " + " AND ".join(filtros) if filtros else ""
        consulta = ("SELECT r.*, s.incluida FROM resumen r LEFT JOIN seleccion_camion s ON s.lectura_id=r.id"
                    if con_seleccion else "SELECT * FROM resumen")
        filas = self.filas(consulta + where + " ORDER BY instante DESC,id DESC", params)
        for fila in filas:
            fila["codigo"] = codigo_vigente(fila["codigo"], fila["tipo"])
        return filas

    def lectura(self, id_):
        fila = self.db.execute("SELECT * FROM resumen WHERE id=?", (id_,)).fetchone()
        if fila is None:
            raise ValueError(f"No existe la lectura {id_}.")
        return dict(fila)

    def lecturas_con_seleccion(self, ids):
        return self.filas("""SELECT l.id,l.sesion_id,l.tipo,l.codigo,l.estado,l.origen,l.motivo_fallo,s.incluida
            FROM lecturas l LEFT JOIN seleccion_camion s ON s.lectura_id=l.id
            WHERE l.id IN (SELECT value FROM json_each(?)) ORDER BY l.id""", (serializar(ids),))

    def eliminar_lecturas(self, ids):
        self.bajas.extend(("lectura", i) for i in ids)
        seleccion = serializar(ids)
        archivos = self.filas("""SELECT DISTINCT archivo FROM evidencias
            WHERE lectura_id IN (SELECT value FROM json_each(?)) AND archivo IS NOT NULL""", (seleccion,))
        importaciones = self.filas("""SELECT DISTINCT importacion FROM lecturas
            WHERE id IN (SELECT value FROM json_each(?)) AND importacion IS NOT NULL""", (seleccion,))
        for tabla in ("seleccion_camion", "lecturas_intento", "evidencias", "historial"):
            self.db.execute(f"DELETE FROM {tabla} WHERE lectura_id IN (SELECT value FROM json_each(?))", (seleccion,))
        self.db.execute("DELETE FROM lecturas WHERE id IN (SELECT value FROM json_each(?))", (seleccion,))
        self.db.executemany("""DELETE FROM importaciones WHERE sha256=? AND NOT EXISTS
            (SELECT 1 FROM lecturas WHERE importacion=importaciones.sha256)""",
            [(fila["importacion"],) for fila in importaciones])
        return {fila["archivo"] for fila in archivos}

    def eliminar_inspecciones(self, ids):
        self.bajas.extend(("sesion", i) for i in ids)
        seleccion = serializar(ids)
        activas = self.filas("""SELECT DISTINCT i.sesion_id AS id FROM intentos i
            WHERE i.estado='en curso' AND i.sesion_id IN (SELECT value FROM json_each(?))
            UNION
            SELECT DISTINCT l.sesion_id FROM intentos i JOIN lecturas_intento li ON li.intento_id=i.id
            JOIN lecturas l ON l.id=li.lectura_id
            WHERE i.estado='en curso' AND l.sesion_id IN (SELECT value FROM json_each(?))""", (seleccion, seleccion))
        if activas:
            nombres = ", ".join(f"#{fila['id']}" for fila in activas)
            raise ValueError(f"Hay procesamientos en curso en las inspecciones {nombres}.")
        lecturas = self.filas("SELECT id FROM lecturas WHERE sesion_id IN (SELECT value FROM json_each(?))", (seleccion,))
        ids_lecturas = [fila["id"] for fila in lecturas]
        intentos_compartidos = self.filas("""SELECT DISTINCT i.id FROM intentos i
            JOIN lecturas_intento li ON li.intento_id=i.id
            WHERE i.sesion_id IS NULL AND i.sesion_original_id IS NOT NULL
            AND li.lectura_id IN (SELECT value FROM json_each(?))""", (serializar(ids_lecturas),))
        archivos = self.eliminar_lecturas(ids_lecturas)
        retirados = self.db.execute("""DELETE FROM intentos
            WHERE (sesion_id IN (SELECT value FROM json_each(?)) OR id IN (SELECT value FROM json_each(?)))
            AND NOT EXISTS (SELECT 1 FROM lecturas_intento WHERE intento_id=intentos.id)
            RETURNING archivo""", (seleccion, serializar([fila["id"] for fila in intentos_compartidos]))).fetchall()
        archivos.update(fila[0] for fila in retirados if fila[0] is not None)
        # Un intento compartido conserva su traza y los vínculos de las lecturas supervivientes.
        for campo, cambio in (("sesion_id", "UPDATE intentos SET sesion_id=NULL"),
                              ("sesion_id", "DELETE FROM historial"), ("id", "DELETE FROM sesiones")):
            self.db.execute(f"{cambio} WHERE {campo} IN (SELECT value FROM json_each(?))", (seleccion,))
        return len(lecturas), archivos

    def retirar_archivos_huerfanos(self, archivos):
        protegidos = ("AND NOT EXISTS (SELECT 1 FROM archivos_por_enviar WHERE archivo=archivos.sha256)"
                      if self.ambito == "operacion" else "")
        return [fila[0] for fila in self.db.execute(f"""DELETE FROM archivos
            WHERE sha256 IN (SELECT value FROM json_each(?))
            AND NOT EXISTS (SELECT 1 FROM evidencias WHERE archivo=archivos.sha256)
            AND NOT EXISTS (SELECT 1 FROM intentos WHERE archivo=archivos.sha256)
            {protegidos} RETURNING ruta""", (serializar(sorted(set(archivos) - self.archivos_reservados)),))]

    def detalle(self, id_):
        fila = self.lectura(id_)
        fila["codigo"] = codigo_vigente(fila["codigo"], fila["tipo"])
        vinculo = self.db.execute("SELECT intento_id FROM lecturas_intento WHERE lectura_id=?", (id_,)).fetchone()
        fila["intento_id"] = vinculo[0] if vinculo else None
        candidato = self.db.execute("SELECT candidato FROM lecturas WHERE id=?", (id_,)).fetchone()[0]
        fila["candidato"] = json.loads(candidato) if candidato else None
        fila["evidencias"] = self.evidencias(id_)
        fila["historial"] = self.historial("lectura", id_)
        return fila

    def evidencias(self, id_):
        evidencias = self.filas("""SELECT e.rol,e.nombre,a.ruta,e.limites FROM evidencias e
            LEFT JOIN archivos a ON a.sha256=e.archivo WHERE lectura_id=? ORDER BY e.id""", (id_,))
        for e in evidencias:
            e["limites"] = json.loads(e["limites"]) if e["limites"] else None
        return evidencias

    def historial(self, entidad, id_):
        columna = {"lectura": "lectura_id", "sesion": "sesion_id", "grupo": "grupo_id"}[entidad]
        filas = self.filas(f"SELECT instante,accion,anterior,posterior,motivo FROM historial WHERE {columna}=? ORDER BY id",
                           (id_,))
        for fila in filas:
            for campo in ("anterior", "posterior"):
                fila[campo] = json.loads(fila[campo])
        return filas

    def modificar(self, id_, cambios, accion, motivo="", *, confirmar=False, codigo_ingresado=None):
        actual = self.lectura(id_)
        antes = {k: actual[k] for k in cambios}
        posterior = cambios
        formato = (accion == "corrección manual" and antes["tipo"] == cambios["tipo"] == "Patente"
                   and codigo_vigente(antes["codigo"], antes["tipo"]) == cambios["codigo"]
                   and (antes["codigo"] != cambios["codigo"] or
                        (codigo_ingresado is not None and codigo_ingresado != antes["codigo"])))
        if formato:
            posterior = dict(cambios, tipo_cambio="formato", codigo_ingresado=codigo_ingresado)
        elif codigo_ingresado is not None and antes["tipo"] == cambios["tipo"] and antes["codigo"] != cambios["codigo"]:
            posterior = dict(cambios, tipo_cambio="caracteres", codigo_ingresado=codigo_ingresado)
        if antes != cambios:
            permitidos = {"codigo", "tipo", "estado", "sesion_id", "grupo_id"}
            if not cambios.keys() <= permitidos:
                raise ValueError("Campo de lectura desconocido.")
            campos = ",".join(f"{k}=?" for k in cambios)
            self.db.execute(f"UPDATE lecturas SET {campos} WHERE id=?", (*cambios.values(), id_))
            self.anotar("lectura", id_, accion, antes, posterior, motivo)
        elif formato:
            self.anotar("lectura", id_, accion, antes, posterior, motivo)
        elif confirmar:
            self.anotar("lectura", id_, "confirmación manual", antes, cambios, motivo)
        return posterior

    def activa(self):
        condicion = " AND principal=0" if self.ambito == "laboratorio" else ""
        fila = self.db.execute("SELECT id FROM sesiones WHERE fin IS NULL" + condicion).fetchone()
        return fila[0] if fila else None

    def colecciones(self, entidad):
        tabla, enlace = {"sesion": ("sesiones", "sesion_id"), "grupo": ("grupos", "grupo_id")}[entidad]
        return self.filas(f"""SELECT c.*, COUNT(l.id) AS lecturas FROM {tabla} c
            LEFT JOIN lecturas l ON l.{enlace}=c.id GROUP BY c.id ORDER BY c.id DESC""")

    def coleccion(self, entidad, id_):
        tabla = {"sesion": "sesiones", "grupo": "grupos"}[entidad]
        fila = self.db.execute(f"SELECT * FROM {tabla} WHERE id=?", (id_,)).fetchone()
        if fila is None:
            raise ValueError(f"No existe {'la sesión' if entidad == 'sesion' else 'el grupo'} {id_}.")
        return dict(fila)

    def crear_coleccion(self, entidad, nombre):
        tabla, fecha = {"sesion": ("sesiones", "inicio"), "grupo": ("grupos", "creacion")}[entidad]
        siguiente = self.siguiente_id(tabla) if entidad == "sesion" else None
        id_ = self.db.execute(f"INSERT INTO {tabla}(id,nombre,{fecha}) VALUES (?,?,?)", (siguiente, nombre, ahora())).lastrowid
        self.anotar(entidad, id_, "creación", despues=self.coleccion(entidad, id_))
        return id_

    def actualizar_sesion(self, id_, campo, valor, accion):
        if campo not in ("nombre", "fin"):
            raise ValueError("Campo de sesión desconocido.")
        anterior = self.coleccion("sesion", id_)[campo]
        if anterior != valor:
            self.db.execute(f"UPDATE sesiones SET {campo}=? WHERE id=?", (valor, id_))
            self.anotar("sesion", id_, accion, {campo: anterior}, {campo: valor})
