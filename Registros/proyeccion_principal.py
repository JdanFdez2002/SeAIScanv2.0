"""Copia transaccional de un evento de Principal al modelo de evaluación de campo."""
import json

from Compartido.laboratorio import AccionCampo
from Registros.almacen import ruta_evidencia, serializar
from Registros.evaluacion import EvaluacionCampo
from Registros.seleccion import codigo_vigente


def _rutas(datos, equivalencias):
    if isinstance(datos, dict):
        for clave, valor in datos.items():
            if clave == "archivo" and isinstance(valor, str):
                datos[clave] = equivalencias.get(valor, valor)
            else:
                _rutas(valor, equivalencias)
    elif isinstance(datos, list):
        for valor in datos:
            _rutas(valor, equivalencias)


def _sesion(repo, jornada, fila, condiciones):
    params = (jornada, fila["id"])
    previa = repo.db.execute("SELECT sesion FROM sesiones_principal WHERE jornada=? AND fuente=?", params).fetchone()
    if previa:
        id_ = previa[0]
        repo.db.execute("UPDATE sesiones SET nombre=?,fin=? WHERE id=?", (fila["nombre"], fila["fin"], id_))
    else:
        id_ = repo.siguiente_id("sesiones")
        repo.db.execute("INSERT INTO sesiones(id,nombre,inicio,fin,principal) VALUES (?,?,?,?,1)",
                        (id_, fila["nombre"], fila["inicio"], fila["fin"]))
        repo.db.execute("INSERT INTO inspecciones_campo VALUES (?,?,?)", (id_, jornada, condiciones))
        repo.db.execute("INSERT INTO sesiones_principal VALUES (?,?,?)", (*params, id_))
    return id_


def _intento(repo, jornada, fila, sesion, condiciones, rutas):
    traza = json.loads(fila["traza"])
    _rutas(traza, rutas)
    entrada = traza["configuracion"]["entrada_principal"]
    previa = repo.db.execute("SELECT archivo FROM intentos WHERE id=?", (fila["id"],)).fetchone()
    # El UUID operativo identifica la solicitud, aun cuando nunca llegó a adquirir una imagen.
    valores = dict(fila, sesion=sesion, jornada=jornada, traza=serializar(traza),
                   objetivo=f"{fila['jornada']}/{fila['objetivo']}")
    repo.db.execute("""INSERT INTO intentos(id,jornada,objetivo,sesion_id,sesion_original_id,inicio,fuente,
        numero,archivo,fecha_foto,origen_fecha,estado,traza) VALUES (:id,:jornada,:objetivo,:sesion,:sesion,
        :inicio,:fuente,:numero,:archivo,:fecha_foto,:origen_fecha,:estado,:traza)
        ON CONFLICT(id) DO UPDATE SET numero=excluded.numero,archivo=excluded.archivo,fecha_foto=excluded.fecha_foto,
        origen_fecha=excluded.origen_fecha,estado=excluded.estado,traza=excluded.traza""", valores)
    repo.db.execute("""INSERT INTO capturas_campo(intento,entrada,condiciones) VALUES (?,?,?)
        ON CONFLICT(intento) DO NOTHING""", (fila["id"], serializar(entrada), condiciones))
    if fila["archivo"] and (not previa or not previa[0]):
        EvaluacionCampo.numerar_captura(repo, fila["id"])
    if "sugeridos" in fila:
        sugeridos = repo.db.execute("""SELECT p.lectura FROM json_each(?) j JOIN lecturas_principal p
            ON p.fuente=j.value AND p.jornada=? ORDER BY j.key""", (serializar(fila["sugeridos"]), jornada))
        repo.db.execute("UPDATE capturas_campo SET sugeridos=? WHERE intento=?",
                        (serializar([s[0] for s in sugeridos]), fila["id"]))


def _lectura(repo, jornada, fila, sesion, rutas):
    fuente = fila["id"]
    params = (jornada, fuente)
    previa = repo.db.execute("SELECT lectura FROM lecturas_principal WHERE jornada=? AND fuente=?", params).fetchone()
    id_ = previa[0] if previa else repo.siguiente_id("lecturas")
    if not previa:
        candidato = json.loads(fila["candidato"]) if fila["candidato"] else None
        _rutas(candidato, rutas)
        valores = dict(fila, id=id_, sesion_id=sesion, candidato=serializar(candidato) if candidato else None)
        repo.db.execute("""INSERT INTO lecturas(id,instante,origen_fecha,texto_original,texto_normalizado,
            tipo_original,codigo,tipo,confianza_ocr,validacion,candidato,estado,sesion_id,origen,motivo_fallo)
            VALUES (:id,:instante,:origen_fecha,:texto_original,:texto_normalizado,:tipo_original,:codigo,:tipo,
            :confianza_ocr,:validacion,:candidato,:estado,:sesion_id,:origen,:motivo_fallo)""", valores)
        repo.db.execute("INSERT INTO lecturas_principal VALUES (?,?,?,?)", (*params, id_, fila["intento_id"]))
        if repo.db.execute("SELECT 1 FROM intentos WHERE jornada=? AND id=?", (jornada, fila["intento_id"])).fetchone():
            repo.enlazar_intento(id_, fila["intento_id"], fila["indice"], fila["recorte"])
    else:
        repo.db.execute("UPDATE lecturas SET codigo=?,tipo=?,estado=?,sesion_id=? WHERE id=?",
                        (fila["codigo"], fila["tipo"], fila["estado"], sesion, id_))
    if fila["incluida"] is not None:
        repo.db.execute("INSERT OR REPLACE INTO seleccion_camion VALUES (?,?)", (id_, fila["incluida"]))
    for e in fila["evidencias"]:
        repo.db.execute("""INSERT INTO evidencias(lectura_id,rol,nombre,archivo,limites,id_operativo)
            VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            (id_, e["rol"], e["nombre"], e["archivo"], e["limites"], e["id"]))
    return id_


def _accion(h, fila):
    accion = h["accion"]
    if accion in ("alta de Identificadores", "alta pendiente"):
        return None
    if accion in ("completada manualmente", "alta manual"):
        return AccionCampo.MANUAL
    if accion == "corrección manual":
        antes, despues = json.loads(h["anterior"]), json.loads(h["posterior"])
        return AccionCampo.CLASIFICAR if antes.get("tipo") != despues.get("tipo") and antes.get("codigo") == despues.get("codigo") else AccionCampo.CORREGIR
    if accion == "selección para el camión":
        if not json.loads(h["posterior"])["incluida"]:
            return AccionCampo.DESCARTAR
        if (fila["indice"] is not None and h["sugerida"] is not None and fila["tipo"] == fila["tipo_original"]
                and codigo_vigente(fila["codigo"], fila["tipo"]) == codigo_vigente(fila["texto_normalizado"], fila["tipo"])):
            return AccionCampo.SUGERENCIA if h["sugerida"] else AccionCampo.CANDIDATO
        return AccionCampo.INCLUIR
    return accion


def aplicar(repo, evento, jornada, datos, carpeta):
    if repo.db.execute("SELECT 1 FROM jornadas_eliminadas WHERE id=?", (jornada,)).fetchone():
        return
    if not repo.db.execute("INSERT OR IGNORE INTO eventos_principal VALUES (?,?)", (evento, jornada)).rowcount:
        return
    registro = repo.db.execute("""SELECT j.condiciones FROM jornadas j JOIN registro_principal p ON p.jornada=j.id
        WHERE j.id=? AND p.origen=? AND p.activo=1""", (jornada, datos["origen"])).fetchone()
    if not registro:
        raise ValueError("La jornada de destino no está disponible para este registro de Principal.")
    if "fin" in datos:
        EvaluacionCampo.cerrar_periodo(repo, jornada, datos["fin"])
        return

    rutas = {}
    for clave, relativa in datos["archivos"].items():
        copia = repo.db.execute("SELECT ruta FROM archivos WHERE sha256=?", (clave,)).fetchone()
        if copia and ruta_evidencia(repo.carpeta, copia[0]).is_file():
            rutas[relativa] = copia[0]
        else:
            hash_copia, rutas[relativa] = repo.archivar(ruta_evidencia(carpeta, relativa))
            if hash_copia != clave:
                raise ValueError("La huella de la evidencia de origen cambió.")
    sesiones = {s["id"]: _sesion(repo, jornada, s, registro[0]) for s in datos["sesiones"]}
    for i in datos["intentos"]:
        _intento(repo, jornada, i, sesiones.get(i["sesion_original_id"]), registro[0], rutas)
    lecturas = {}
    for l in datos["lecturas"]:
        lecturas[l["id"]] = (_lectura(repo, jornada, l, sesiones.get(l["sesion_id"]), rutas), l)
    for h in datos["historial"]:
        lectura, fila = lecturas.get(h["lectura_id"], (None, None))
        sesion = sesiones.get(h["sesion_id"])
        if lectura is None and sesion is None:
            continue
        repo.db.execute("""INSERT INTO historial(instante,accion,motivo,lectura_id,sesion_id,anterior,posterior)
            VALUES (?,?,?,?,?,?,?)""", (h["instante"], h["accion"], h["motivo"], lectura, sesion,
                                       h["anterior"], h["posterior"]))
        if lectura is not None and (accion := _accion(h, fila)):
            estado = EvaluacionCampo._estado_lectura(repo, lectura)
            repo.db.execute("""INSERT INTO intervenciones_campo
                (lectura,objetivo,intento,instante,operador,accion,anterior,posterior,motivo,
                 evento_principal,historial_operativo)
                VALUES (?,?,?,?,'Principal (operador sin identificar)',?,?,?,?,?,?)""",
                (lectura, estado["objetivo"], estado["intento"], h["instante"], accion,
                 h["anterior"], h["posterior"], h["motivo"], evento, h["id"]))
    for entidad, fuente in datos["bajas"]:
        repo.db.execute("INSERT OR IGNORE INTO bajas_principal VALUES (?,?,?,?)",
                        (jornada, entidad, fuente, datos["instante"]))
        if entidad == "sesion":
            repo.db.execute("""UPDATE sesiones SET fin=coalesce(fin,?) WHERE id=(
                SELECT sesion FROM sesiones_principal WHERE jornada=? AND fuente=?)""",
                (datos["instante"], jornada, fuente))
        elif entidad == "lectura" and (lectura := repo.db.execute(
                "SELECT lectura FROM lecturas_principal WHERE jornada=? AND fuente=?", (jornada, fuente)).fetchone()):
            repo.modificar(lectura[0], {"estado": "obsoleta"}, "eliminación operativa")
