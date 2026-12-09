"""Selección relacional de la población. La unidad de inventario es el objetivo físico."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json

from Registros.seleccion import lectura_incluida


def admite(valores, valor):
    return not valores or valor in valores


def clave_json(valor):
    texto = json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(texto.encode()).hexdigest()


def presente(fecha, filtros):
    if not (filtros.desde or filtros.hasta):
        return True
    instante = datetime.fromisoformat(fecha)
    return ((filtros.desde is None or instante >= filtros.desde)
            and (filtros.hasta is None or instante < filtros.hasta))


def hardware_del_intento(jornada, intento):
    if intento["entrada"].get("aplicacion") != "Principal":
        return jornada["hardware"]
    for periodo in reversed(jornada["periodos_principal"]):
        if periodo["inicio"] <= intento["inicio"]:
            if periodo["interrumpido"] or (periodo["fin"] and intento["inicio"] >= periodo["fin"]):
                return None
            return periodo["entorno"].get("hardware")
    return None


def captura_fisica(intento):
    """El archivo de una foto reprocesada es el mismo original de Registros."""
    entrada = intento["entrada"]
    fuente = entrada.get("fuente")
    if fuente == "fotografía":
        return (fuente, intento["foto"])
    if fuente == "vídeo" and entrada.get("fotograma") is not None:
        return (fuente, entrada.get("origen"), entrada["fotograma"])
    if fuente == "vídeo":
        return (fuente, entrada.get("origen"), entrada.get("segundos_video"), intento["foto"])
    return (fuente, intento["id"])


def asignacion_por_caja(candidato, recortes, cajas, dictamenes):
    """Los índices de recorte y de detección pertenecen a listas diferentes."""
    regiones = [r for e in candidato.get("evidencias", ()) for r in e.get("regiones", ())]
    objetivos = set()
    for r in regiones:
        recorte = r.get("objeto")
        if recorte is None or not 0 <= recorte < len(recortes):
            return None
        caja = recortes[recorte].get("deteccion")
        indices = [n for n, original in enumerate(cajas) if caja == original]
        if len(indices) != 1:
            return None
        revision = dictamenes.get(indices[0], {})
        if revision.get("estado") != "confirmada":
            return None
        objetivos.add(revision["objetivo"])
    return objetivos.pop() if len(objetivos) == 1 else None


class Cohorte:
    def __init__(self, filtros):
        self.filtros = filtros
        self.jornadas = {}
        self.inspecciones = {}
        self.objetivos = {}
        self.intentos = {}
        self.lecturas = {}
        self.eventos = []
        self.historial = defaultdict(list)
        self.observaciones = []
        self.pares = defaultdict(list)
        self.ordinales = {}
        self.solicitudes_por_objetivo = defaultdict(list)
        self.lecturas_objetivo = defaultdict(list)
        self.incluidas_sin_objetivo = defaultdict(list)
        self.registros = {}
        self.dimensiones = defaultdict(dict)

    def registrar(self, entidad, fila, jornada, *, inspeccion=None, intento=None, objetivo=None, **extra):
        clave = f"{entidad}/{fila['id']}"
        self.registros[clave] = dict(entidad=entidad, id=fila["id"], jornada=jornada,
                                     inspeccion=inspeccion, intento=intento, objetivo=objetivo, **extra)
        return dict(fila, ref=clave, jornada=jornada)

    def _dimension(self, nombre, valor):
        clave = "desconocido" if valor is None else clave_json(valor)
        self.dimensiones[nombre][clave] = valor
        return clave

    def etiqueta(self, dimension, clave):
        valor = self.dimensiones[dimension][clave]
        if valor is None:
            return "Sin dato"
        if dimension == "configuraciones":
            return f"{valor.get('metodo', 'Configuración')} ({clave[:10]})"
        if dimension == "versiones":
            return ", ".join(f"{k} ({str(v)[:10]})" for k, v in sorted(valor.items()))
        if isinstance(valor, str):
            return valor
        return json.dumps(valor, ensure_ascii=False, sort_keys=True)

    def _contexto(self, jornada, intento):
        traza = intento["traza"]
        config = traza.get("configuracion") or {}
        # Excluir observaciones por foto, rutas de entrada y otros datos que no son ajustes.
        ajustes = {k: config[k] for k in ("ambito", "metodo", "ajustes", "automatica", "captura",
                  "ocr", "seguimiento", "identificadores", "camara", "canal_efectivo") if k in config}
        versiones = traza.get("versiones") or {}
        fuente = intento["entrada"].get("fuente") or "desconocido"
        self.dimensiones["fuentes"][fuente] = fuente
        modelos = versiones.get("modelos_sha256") or {}
        return dict(fuentes=fuente, condiciones=self._dimension("condiciones", intento["condiciones"]),
                    configuraciones=self._dimension("configuraciones", ajustes or None),
                    versiones=self._dimension("versiones", modelos if any(modelos.values()) else None),
                    hardware=self._dimension("hardware", hardware_del_intento(jornada, intento)))

    def agregar(self, j):
        f, jid = self.filtros, j["id"]
        sesiones = {s["id"]: s for s in j["inspecciones"]}
        objetivos = {o["id"]: o for o in j["objetivos"]}
        referencias = {r["objetivo"]: r for r in j["referencias"]}
        lecturas_por_intento = defaultdict(list)
        lecturas_por_id = {l["id"]: l for l in j["lecturas"]}
        for l in j["lecturas"]:
            lecturas_por_intento[l["intento_id"]].append(l)
        pares = defaultdict(list)
        por_id = {i["id"]: i for i in j["intentos"]}
        orden_fisico = defaultdict(dict)
        # La proyección está ordenada por inicio y rowid y ya contiene la asociación revisada.
        # Asignar el ordinal antes de aplicar filtros mantiene la posición de una captura tardía.
        for p in j["objetivos_intento"]:
            if p["evaluado"]:
                pares[p["intento"]].append(p)
            if p["numero_revisado"] is not None:
                i = por_id[p["intento"]]
                orden = orden_fisico[p["objetivo"]]
                numero = orden.setdefault(captura_fisica(i), len(orden) + 1)
                self.ordinales[p["objetivo"], i["id"]] = numero
                self.solicitudes_por_objetivo[p["objetivo"]].append((numero, i["id"]))
        dictamenes = defaultdict(dict)
        for d in j["revisiones_deteccion"]:
            dictamenes[d["intento"]][d["deteccion"]] = d
        revisados = defaultdict(dict)
        for revision in j["revisiones_objetivo"]:
            revisados[revision["intento"]][revision["objetivo"]] = revision
        editadas = {e["lectura"] for e in j["intervenciones"] if (e["anterior"] or {}).get("objetivo") or e["objetivo"]}

        def sesion_admitida(sid):
            estado = ("independiente" if sid is None else
                      "cerrada" if sesiones.get(sid, {}).get("fin") else "abierta")
            return admite(f.inspecciones, sid) and admite(f.estados_inspeccion, estado)

        def clase_admitida(obj, tipo):
            estado = obj["estado_referencia"] if obj else "sin asociación"
            return admite(f.tipos, obj["tipo"] if obj else tipo) and admite(f.verificacion, estado)

        def inventario_admitido(s):
            return (not (f.fuentes or f.configuraciones or f.versiones or f.hardware)
                    and presente(s["inicio"], f)
                    and admite(f.condiciones, self._dimension("condiciones", s["condiciones"])))

        intentos = {}
        por_inspeccion = defaultdict(list)
        fisicos = set()
        sesiones_visibles = set()
        for i in j["intentos"]:
            iid, sid = i["id"], i["sesion_id"]
            if not sesion_admitida(sid) or not presente(i["inicio"], f):
                continue
            contexto = self._contexto(j, i)
            if any(not admite(getattr(f, k), v) for k, v in contexto.items()):
                continue
            asociados = {p["objetivo"] for p in pares[iid]}
            asociados.update(d["objetivo"] for d in dictamenes[iid].values() if d["objetivo"])
            asociados.update(l["objetivo"] for l in lecturas_por_intento[iid] if l["objetivo"])
            visibles = {o for o in asociados if o in objetivos and clase_admitida(objetivos[o], None)}
            lecturas = lecturas_por_intento[iid]
            por_indice = {l["candidato"]: l for l in lecturas if l["candidato"] is not None}
            proc = i["traza"].get("procesamiento") or {}
            recortes = (proc.get("recortes") or {}).get("recortes", ())
            originales = proc.get("detecciones_originales", ())
            candidatos = []
            asignaciones = {}
            for indice, candidato in enumerate(i["traza"].get("candidatos", ())):
                lectura = por_indice.get(indice, {})
                oid = lectura.get("objetivo")
                if not oid and lectura.get("id") not in editadas and dictamenes[iid]:
                    oid = asignacion_por_caja(candidato, recortes, originales, dictamenes[iid])
                asignaciones[indice] = oid
                if clase_admitida(objetivos.get(oid), candidato["clase"]):
                    candidatos.append(dict(candidato, indice=indice))
            cajas = []
            for indice, caja in enumerate(originales):
                d = dictamenes[iid].get(indice, {})
                if clase_admitida(objetivos.get(d.get("objetivo")), caja["label"].strip().capitalize()):
                    cajas.append(dict(caja, indice=indice))
            if (f.tipos or f.verificacion) and not (visibles or cajas or candidatos) and not any(
                    clase_admitida(objetivos.get(l["objetivo"]), l["tipo"]) for l in lecturas):
                if asociados or lecturas or not clase_admitida(None, i["traza"]["configuracion"].get("tipo_previsto")):
                    continue
            fila = self.registrar("intento", i, jid, inspeccion=sid, intento=iid, contexto=contexto,
                                  inicio=i["inicio"], estado=i["estado"], foto=i["foto"], versiones=i["traza"].get("versiones"),
                                  serie_provisional=i["entrada"].get("serie_provisional"), fuente=i["entrada"].get("fuente"),
                                  dispositivo_yolo=proc.get("dispositivo_yolo"),
                                  dispositivo_ocr=(proc.get("original") or proc.get("recortes") or {}).get("dispositivo"))
            fila.update(contexto=contexto, por_indice=por_indice, asignaciones=asignaciones, dictamenes=dictamenes[iid],
                        revisados=revisados[iid], objetivos_evaluados=[p["objetivo"] for p in pares[iid]],
                        candidatos_visibles=candidatos, cajas_visibles=cajas)
            intentos[iid] = self.intentos[iid] = fila
            por_inspeccion[sid].append(iid)
            fisicos.update(visibles)
            sesiones_visibles.add(sid)
            for p in pares[iid]:
                if i["foto"] and p["objetivo"] in visibles:
                    self.pares[p["objetivo"]].append(fila)

        for l in j["lecturas"]:
            sid, iid, oid = l["sesion_id"], l["intento_id"], l["objetivo"]
            if not sesion_admitida(sid):
                continue
            if iid is not None:
                if iid not in intentos:
                    continue
            elif (f.fuentes or f.configuraciones or f.versiones or f.hardware
                  or not presente(l["instante"], f)
                  or not admite(f.condiciones, self._dimension("condiciones", sesiones.get(sid, {}).get("condiciones")))):
                continue
            if oid is None and lectura_incluida(l):
                self.incluidas_sin_objetivo[sid].append(l)
            if not clase_admitida(objetivos.get(oid), l["tipo"]):
                continue
            fila = self.registrar("lectura", l, jid, inspeccion=sid, intento=iid, objetivo=oid,
                                  codigo=l["codigo"], tipo=l["tipo"])
            self.lecturas[l["id"]] = fila
            self.lecturas_objetivo[oid].append(fila)
            sesiones_visibles.add(sid)
            if oid:
                fisicos.add(oid)

        for o in objetivos.values():
            oid, sid = o["id"], o["sesion_id"]
            if not sesion_admitida(sid) or not clase_admitida(o, None):
                continue
            # Sin criterio de captura, incluir también inventario sin actividad. Con
            # condiciones/fecha, solo usar la inspección como base si carece de pares.
            if oid not in fisicos and (not inventario_admitido(sesiones[sid])
                                       or (o["capturas"] and (f.condiciones or f.desde or f.hasta))):
                continue
            ref = referencias.get(oid)
            fila = self.registrar("objetivo", o, jid, inspeccion=sid, objetivo=oid, tipo=o["tipo"],
                                  referencia=ref, intentos=[i["id"] for i in self.pares[oid]],
                                  lecturas=[l["id"] for l in self.lecturas_objetivo[oid]])
            self.objetivos[oid] = dict(fila, referencia=ref)
            sesiones_visibles.add(sid)

        for s in sesiones.values():
            sid = s["id"]
            if sid not in sesiones_visibles and (not sesion_admitida(sid) or f.tipos or f.verificacion
                                                 or not inventario_admitido(s)):
                continue
            self.inspecciones[sid] = self.registrar("inspeccion", s, jid, inspeccion=sid,
                                                    inicio=s["inicio"], fin=s["fin"], nombre=s["nombre"], intentos=por_inspeccion[sid])

        limitado = any((f.inspecciones, f.tipos, f.verificacion, f.estados_inspeccion,
                        f.condiciones, f.fuentes, f.configuraciones, f.versiones, f.hardware))
        activa = bool(sesiones_visibles or any(s in self.inspecciones for s in sesiones))
        fechas = any(presente(c["instante"], f) for c in j["cambios"])
        for e in j["intervenciones"]:
            lectura = lecturas_por_id[e["lectura"]]
            sid = lectura["sesion_id"]
            historial = e["lectura"] in self.lecturas
            contexto = por_id.get(e["intento"])
            anterior = (e["anterior"] or {}).get("objetivo")
            extremos = {o for o in (anterior, e["objetivo"]) if o in objetivos}
            afectados = {o for o in extremos if clase_admitida(objetivos[o], None)}
            tipo_evento = (e["posterior"] or {}).get("tipo", lectura["tipo"])
            visible = (sesion_admitida(sid) and presente(e["instante"], f)
                       and (bool(afectados) if extremos else clase_admitida(None, tipo_evento)))
            if visible and (f.fuentes or f.condiciones or f.configuraciones or f.versiones or f.hardware):
                if contexto:
                    dimensiones = intentos[contexto["id"]]["contexto"] if contexto["id"] in intentos else self._contexto(j, contexto)
                    visible = all(admite(getattr(f, k), v) for k, v in dimensiones.items())
                else:
                    visible = (not (f.fuentes or f.configuraciones or f.versiones or f.hardware)
                               and admite(f.condiciones, self._dimension("condiciones", sesiones.get(sid, {}).get("condiciones"))))
            if not visible and not historial:
                continue
            objetivo = objetivos.get(e["objetivo"])
            obj = dict(objetivo, referencia=referencias.get(e["objetivo"])) if objetivo else None
            candidatos = contexto["traza"].get("candidatos", ()) if contexto else ()
            indice = lectura["candidato"]
            candidato = candidatos[indice] if indice is not None and 0 <= indice < len(candidatos) else None
            propuesta = contexto["sugeridos"] if contexto else None
            fila = self.registrar("intervencion", e, jid, inspeccion=sid, intento=e["intento"],
                                  objetivo=e["objetivo"], historial=e)
            fila.update(afectados=afectados, objetivo_evento=obj, candidato_original=candidato,
                        era_sugerida=lectura["id"] in propuesta if propuesta is not None else None)
            if historial:
                self.historial[e["lectura"]].append(fila)
                lectura_ref = self.lecturas[e["lectura"]]["ref"]
                self.registros[lectura_ref].setdefault("intervenciones", []).append(fila["ref"])
            if visible:
                activa = True
                self.eventos.append(fila)
                for oid in afectados:
                    if f"objetivo/{oid}" not in self.registros:
                        self.registrar("objetivo", objetivos[oid], jid, inspeccion=objetivos[oid]["sesion_id"],
                                       objetivo=oid, referencia=referencias.get(oid), tipo=objetivos[oid]["tipo"])
        for n in j["observaciones"]:
            sid, oid, iid = n["sesion_id"], n["objetivo"], n["intento"]
            if not presente(n["instante"], f):
                continue
            if iid is not None:
                captura = por_id[iid]
                sid = captura["sesion_id"]
                if limitado and iid not in intentos:
                    continue
            elif oid is not None:
                sid = objetivos[oid]["sesion_id"]
                if limitado and oid not in self.objetivos:
                    continue
            elif limitado and sid not in self.inspecciones:
                continue
            self.observaciones.append(self.registrar("observacion", n, jid, inspeccion=sid, intento=iid,
                                      objetivo=oid, texto=n["texto"], categorias=n["categorias"], instante=n["instante"]))
            activa = True
        if activa or (not limitado and fechas):
            self.jornadas[jid] = self.registrar("jornada", j, jid, nombre=j["nombre"], fecha=j["fecha"],
                                               configuracion=j["configuracion"], versiones=j["versiones"],
                                               hardware=j["hardware"], condiciones=j["condiciones"],
                                               inspecciones=[sid for sid in sesiones if sid in self.inspecciones],
                                               intentos_independientes=por_inspeccion[None])
