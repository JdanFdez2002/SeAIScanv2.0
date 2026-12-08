"""Extensión del esquema de Registros exclusiva del almacén de Laboratorio."""

CATEGORIAS = ("desenfoque", "reflejo", "suciedad", "lluvia", "oclusión", "movimiento",
              "iluminación", "daño físico", "error OCR", "error YOLO", "error de clasificación")


def instalar(db):
    for sql in (
        """CREATE TABLE jornadas (
            id TEXT PRIMARY KEY, nombre TEXT NOT NULL, fecha TEXT NOT NULL, ubicacion TEXT,
            responsable TEXT, condiciones TEXT, configuracion TEXT, versiones TEXT, hardware TEXT,
            max_intentos INTEGER CHECK(max_intentos>0), estado TEXT NOT NULL)""",
        """CREATE TABLE cambios_jornada (
            id INTEGER PRIMARY KEY, jornada TEXT NOT NULL REFERENCES jornadas,
            instante TEXT NOT NULL, estado TEXT NOT NULL)""",
        """CREATE TABLE inspecciones_campo (
            sesion_id INTEGER PRIMARY KEY REFERENCES sesiones, jornada TEXT NOT NULL REFERENCES jornadas,
            condiciones TEXT)""",
        """CREATE TABLE objetivos (
            id TEXT PRIMARY KEY, sesion_id INTEGER NOT NULL REFERENCES inspecciones_campo,
            tipo TEXT NOT NULL, descripcion TEXT, max_intentos INTEGER CHECK(max_intentos>0))""",
        """CREATE TABLE capturas_campo (
            intento TEXT PRIMARY KEY REFERENCES intentos, entrada TEXT NOT NULL, condiciones TEXT, sugeridos TEXT)""",
        """CREATE TABLE objetivos_intento (
            intento TEXT NOT NULL REFERENCES capturas_campo, objetivo TEXT NOT NULL REFERENCES objetivos,
            numero INTEGER, PRIMARY KEY(intento,objetivo), UNIQUE(objetivo,numero))""",
        """CREATE TABLE revisiones_objetivo (
            id INTEGER PRIMARY KEY, intento TEXT NOT NULL REFERENCES capturas_campo,
            objetivo TEXT NOT NULL REFERENCES objetivos, evaluado INTEGER NOT NULL CHECK(evaluado IN (0,1)),
            instante TEXT NOT NULL, operador TEXT NOT NULL, motivo TEXT NOT NULL)""",
        "CREATE INDEX revisiones_por_par ON revisiones_objetivo(objetivo,intento,id)",
        """CREATE VIEW evaluaciones_captura AS
            WITH pares AS (SELECT intento,objetivo FROM objetivos_intento
                           UNION SELECT intento,objetivo FROM revisiones_objetivo)
            SELECT p.intento,p.objetivo,oi.objetivo IS NOT NULL AS previsto,oi.numero,
                coalesce((SELECT r.evaluado FROM revisiones_objetivo r WHERE r.objetivo=p.objetivo
                    AND r.intento=p.intento ORDER BY r.id DESC LIMIT 1),1) AS evaluado
            FROM pares p LEFT JOIN objetivos_intento oi USING(intento,objetivo)""",
        """CREATE TABLE intervenciones_campo (
            id INTEGER PRIMARY KEY, lectura INTEGER NOT NULL REFERENCES lecturas,
            objetivo TEXT REFERENCES objetivos, intento TEXT REFERENCES capturas_campo,
            instante TEXT NOT NULL, operador TEXT NOT NULL, accion TEXT NOT NULL,
            anterior TEXT, posterior TEXT NOT NULL, motivo TEXT)""",
        "CREATE INDEX intervenciones_lectura ON intervenciones_campo(lectura,id)",
        """CREATE TABLE revisiones_deteccion (
            id INTEGER PRIMARY KEY, intento TEXT NOT NULL REFERENCES capturas_campo, deteccion INTEGER NOT NULL,
            objetivo TEXT REFERENCES objetivos, estado TEXT NOT NULL, operador TEXT NOT NULL, instante TEXT NOT NULL)""",
        "ALTER TABLE verificaciones ADD COLUMN estado TEXT NOT NULL DEFAULT 'verificado'",
        "ALTER TABLE verificaciones ADD COLUMN intento TEXT REFERENCES capturas_campo",
        "CREATE INDEX verificaciones_objetivo ON verificaciones(jornada,objetivo,id)",
        "CREATE TABLE categorias_campo (nombre TEXT PRIMARY KEY)",
        """CREATE TABLE observaciones_campo (
            id INTEGER PRIMARY KEY, jornada TEXT NOT NULL REFERENCES jornadas,
            sesion_id INTEGER REFERENCES inspecciones_campo, objetivo TEXT REFERENCES objetivos,
            intento TEXT REFERENCES capturas_campo, instante TEXT NOT NULL, texto TEXT,
            CHECK ((sesion_id IS NOT NULL)+(objetivo IS NOT NULL)+(intento IS NOT NULL)<=1))""",
        """CREATE TABLE categorias_observacion (
            observacion INTEGER NOT NULL REFERENCES observaciones_campo,
            categoria TEXT NOT NULL REFERENCES categorias_campo, PRIMARY KEY(observacion,categoria))""",
    ):
        db.execute(sql)
    db.executemany("INSERT INTO categorias_campo VALUES (?)", [(c,) for c in CATEGORIAS])


def instalar_origen_principal(db):
    for sql in (
        "ALTER TABLE sesiones ADD COLUMN principal INTEGER NOT NULL DEFAULT 0",
        "DROP INDEX sesion_activa",
        "CREATE UNIQUE INDEX sesion_activa ON sesiones((1)) WHERE fin IS NULL AND principal=0",
        """CREATE TABLE registro_principal (jornada TEXT PRIMARY KEY REFERENCES jornadas,
            origen TEXT NOT NULL, activo INTEGER NOT NULL)""",
        """CREATE TABLE periodos_principal (id INTEGER PRIMARY KEY, jornada TEXT REFERENCES jornadas,
            inicio TEXT NOT NULL, fin TEXT, interrumpido INTEGER NOT NULL DEFAULT 0, entorno TEXT NOT NULL)""",
        """CREATE TABLE sesiones_principal (jornada TEXT REFERENCES jornadas, fuente INTEGER,
            sesion INTEGER UNIQUE REFERENCES sesiones, PRIMARY KEY(jornada,fuente))""",
        """CREATE TABLE lecturas_principal (jornada TEXT REFERENCES jornadas, fuente INTEGER,
            lectura INTEGER UNIQUE REFERENCES lecturas, intento_fuente TEXT, PRIMARY KEY(jornada,fuente))""",
        """CREATE TABLE eventos_principal (evento TEXT PRIMARY KEY, jornada TEXT REFERENCES jornadas)""",
        "ALTER TABLE intervenciones_campo ADD COLUMN evento_principal TEXT REFERENCES eventos_principal",
        "ALTER TABLE intervenciones_campo ADD COLUMN historial_operativo INTEGER",
        """CREATE UNIQUE INDEX intervencion_de_origen ON intervenciones_campo(evento_principal,historial_operativo)
            WHERE evento_principal IS NOT NULL""",
        "ALTER TABLE evidencias ADD COLUMN id_operativo INTEGER",
        """CREATE UNIQUE INDEX evidencia_de_origen ON evidencias(lectura_id,id_operativo)
            WHERE id_operativo IS NOT NULL""",
        """CREATE TABLE bajas_principal (jornada TEXT REFERENCES jornadas, entidad TEXT, fuente INTEGER,
            instante TEXT NOT NULL, PRIMARY KEY(jornada,entidad,fuente))""",
    ):
        db.execute(sql)
