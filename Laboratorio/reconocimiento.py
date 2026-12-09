"""Comparaciones con la referencia de terreno y auditoría de intervenciones."""
from collections import defaultdict

from Compartido.estadisticas import Punto
from Compartido.identificadores import Clase, Validacion
from Compartido.laboratorio import AccionCampo
from Identificadores.reglas import SEPARADORES_PATENTE
from Laboratorio.cohorte import captura_fisica, clave_json
from Registros.seleccion import TIPOS_CAMION, codigo_comparable, lectura_incluida


def codigos(obj):
    ref = obj.get("referencia")
    if not ref or ref["estado"] != "verificado":
        return set()
    return {codigo_comparable(v, obj["tipo"]) for v in ref["codigos"]}


def motivo_referencia(obj):
    if obj["estado_referencia"] != "verificado":
        return obj["estado_referencia"]
    if not codigos(obj):
        return "ausencia de código verificada"
    return None


def acierto_intento(i, obj, esperados, *, sugerencia=False):
    """Existencia de al menos un código exacto atribuible. Un competidor sin
    asignación que podría ser el acierto impide confirmar un negativo."""
    if i["estado"] not in ("finalizado", "con incidencias") or (sugerencia and i["sugeridos"] is None):
        return None
    traza = i["traza"]
    candidatos = traza.get("candidatos")
    if candidatos is None:
        return None
    incierto = False
    if sugerencia:
        ids_con_candidato = {l["id"] for indice, l in i["por_indice"].items() if 0 <= indice < len(candidatos)}
        incierto = not set(i["sugeridos"]).issubset(ids_con_candidato)
    for indice, candidato in enumerate(candidatos):
        lectura = i["por_indice"].get(indice)
        if sugerencia and (not lectura or lectura["id"] not in i["sugeridos"]):
            continue
        if (candidato["clase"] != obj["tipo"]
                or codigo_comparable(candidato["texto_normalizado"], obj["tipo"]) not in esperados):
            continue
        asignado = i["asignaciones"][indice]
        if asignado == obj["id"]:
            return True
        if asignado is None:
            incierto = True
    if (incierto or traza.get("procesamiento") is None
            or any(e["etapa"] in ("clasificación", "clasificación conjunta", "reconocimiento")
                   for e in traza.get("incidencias", ()))):
        return None
    oid = obj["id"]
    presencia_confirmada = (
        i["revisados"].get(oid, {}).get("evaluado")
        or oid in i["asignaciones"].values()
        or any(d["estado"] == "confirmada" and d["objetivo"] == oid for d in i["dictamenes"].values())
    )
    return False if presencia_confirmada else None


def unir(valores):
    if True in valores:
        return True
    return None if None in valores or not valores else False


def resultado_final(c, obj, esperados):
    incluidas = [l for l in c.lecturas_objetivo[obj["id"]] if lectura_incluida(l)]
    if not incluidas:
        return None, "sin resultado incluido y asociado"
    actuales = {(l["tipo"], codigo_comparable(l["codigo"], l["tipo"])) for l in incluidas}
    referencia = {(obj["tipo"], v) for v in esperados}
    if actuales < referencia and any((l["tipo"], codigo_comparable(l["codigo"], l["tipo"])) in referencia - actuales
                                    for l in c.incluidas_sin_objetivo[obj["sesion_id"]]):
        return None, "resultado con asociación pendiente"
    return actuales == referencia, None


def proporcion(s, id_, nombre, descripcion, resultados):
    validos = [(r, acierto) for r, acierto, _ in resultados if acierto is not None]
    excluidos = defaultdict(list)
    for ref, valor, motivo in resultados:
        if valor is None:
            excluidos[motivo].append(ref)
    n, d = sum(int(v) for _, v in validos), len(validos)
    return s.medir(id_, nombre, descripcion, "%", 100*n/d if d else None, [r for r, _ in validos],
                   numerador=n, denominador=d, exclusiones=excluidos, motivo=None if d else "sin muestra verificable")


def reconocimiento(c, s):
    grupos = defaultdict(list)
    por_contexto = defaultdict(lambda: defaultdict(list))
    confusiones = defaultdict(list)
    letras = defaultdict(list)
    sin_letras = defaultdict(lambda: defaultdict(list))
    for obj in c.objetivos.values():
        oid = obj["id"]
        motivo = motivo_referencia(obj)
        esperados = codigos(obj)
        fisicos = defaultdict(list)
        for i in c.pares[oid]:
            fisicos[c.ordinales[oid, i["id"]]].append(i)
        candidatos, sugerencias = [], []
        ordinales = sorted(fisicos)
        for numero in ordinales:
            solicitudes = fisicos[numero]
            exactos, sugeridos = [], []
            for i in solicitudes:
                exacto = None if motivo else acierto_intento(i, obj, esperados)
                sugerido = None if motivo else acierto_intento(i, obj, esperados, sugerencia=True)
                exactos.append(exacto)
                sugeridos.append(sugerido)
                rid = f"{oid}/{i['id']}"
                par = c.registrar("evaluacion", dict(id=rid), i["jornada"], inspeccion=obj["sesion_id"],
                                  objetivo=oid, intento=i["id"], ordinal=numero, exacto=exacto, sugerido=sugerido)
                for dimension in ("condiciones", "fuentes", "configuraciones", "versiones", "hardware"):
                    por_contexto[dimension, i["contexto"][dimension], obj["tipo"]][oid, numero, captura_fisica(i)].append(
                        (par, exacto, motivo or "resultado o asociación indeterminados"))
                if len(esperados) == 1:
                    n = comparar_caracteres(c, i, obj, next(iter(esperados)), confusiones)
                    if n:
                        letras[obj["tipo"]].append((par["ref"], n))
                    else:
                        sin_letras[obj["tipo"]]["sin región completa alineable"].append(par["ref"])
                else:
                    sin_letras[obj["tipo"]][motivo or "varios códigos de referencia"].append(par["ref"])
            candidatos.append(unir(exactos))
            sugerencias.append(unir(sugeridos))
        exacto, sugerido = unir(candidatos), unir(sugerencias)
        motivo_auto = motivo or ("sin captura asociada" if not fisicos else "resultado o asociación indeterminados")
        final, motivo_final = (None, motivo) if motivo else resultado_final(c, obj, esperados)
        # Un ordinal desconocido anterior a un acierto impide afirmar cuál fue el primero.
        indice = candidatos.index(True) if True in candidatos else None
        prefijo = candidatos if indice is None else candidatos[:indice]
        curva_resuelta = bool(candidatos) and None not in prefijo
        primero = ordinales[indice] if indice is not None and curva_resuelta else None
        seleccionados = {i["id"] for i in c.pares[oid]}
        historia_visible = primero is not None and all(
            iid in seleccionados for numero, iid in c.solicitudes_por_objetivo[oid] if numero <= primero)
        detalle = dict(exacto=exacto, sugerido=sugerido, final=final, intentos=len(fisicos),
                       primero=primero, primer_ordinal_comprobado=primero if historia_visible else None,
                       ordinales=ordinales, curva_resuelta=curva_resuelta,
                       motivo_auto=motivo_auto, motivo_final=motivo_final)
        c.registros[obj["ref"]]["reconocimiento"] = detalle
        grupos[obj["tipo"]].append((obj, detalle))
    for tipo in TIPOS_CAMION:
        base = f"reconocimiento.{tipo.lower()}"
        filas = grupos[tipo]
        proporcion(s, base+".cobertura_verificacion", f"Cobertura de verificación ({tipo})",
                   "Objetivos con referencia verificada, incluso ausencia constatada, / inventario seleccionado.",
                   [(o["ref"], o["estado_referencia"] == "verificado", None) for o, _ in filas])
        for campo, nombre in (("exacto", "Código exacto entre candidatos"), ("sugerido", "Sugerencia automática correcta"),
                              ("final", "Resultado final correcto")):
            proporcion(s, base+"."+campo, f"{nombre} ({tipo})", "Objetivos con acierto / objetivos con dictamen evaluable.",
                       [(o["ref"], d[campo], d["motivo_final" if campo == "final" else "motivo_auto"]) for o, d in filas])
        for clave, nombre, seleccion in (
            ("sin_captura", "Objetivos sin captura asociada", [o for o, d in filas if not d["intentos"]]),
            ("ilegibles", "Objetivos ilegibles", [o for o, _ in filas if o["estado_referencia"] == "ilegible"]),
            ("sin_verificar", "Objetivos pendientes de verificación", [o for o, _ in filas if o["estado_referencia"] == "no verificado"]),
            ("sin_codigo", "Ausencia de código verificada", [o for o, _ in filas if o["estado_referencia"] == "verificado" and not codigos(o)]),
            ("indeterminados", "Reconocimiento indeterminado", [o for o, d in filas if d["exacto"] is None and d["intentos"] and codigos(o)]),
        ):
            s.contar(base+"."+clave, f"{nombre} ({tipo})", "Inventario físico seleccionado.", "objetivos", seleccion, muestra=len(filas))
        negativos = [o["ref"] for o, d in filas if d["exacto"] is False]
        evaluables = sum(d["exacto"] is not None for _, d in filas)
        faltan = defaultdict(list)
        for o, d in filas:
            if d["exacto"] is None:
                faltan[d["motivo_auto"]].append(o["ref"])
        s.medir(base+".no_reconocidos", f"Objetivos no reconocidos ({tipo})", "Objetivos evaluables sin acierto en ninguna captura.",
                "objetivos", len(negativos) if evaluables else None, negativos, muestra=evaluables, exclusiones=faltan,
                motivo=None if evaluables else "sin muestra verificable")
        curva(s, base, tipo, filas)

    series = defaultdict(list)
    for (dimension, clave, tipo), oportunidades in sorted(por_contexto.items()):
        valores = []
        for (oid, numero, captura), pares in oportunidades.items():
            obj = c.objetivos[oid]
            identidad = clave_json([dimension, clave, oid, captura])
            ref = c.registrar("oportunidad", dict(id=identidad),
                              obj["jornada"], inspeccion=obj["sesion_id"], objetivo=oid, ordinal=numero,
                              intentos=[c.registros[p["ref"]]["intento"] for p, _, _ in pares])
            valores.append((ref["ref"], unir([v for _, v, _ in pares]), pares[0][2]))
        id_ = proporcion(s, f"contexto.{dimension}.{clave}.{tipo.lower()}", f"Candidatos exactos ({tipo})",
                         "Pares captura–objetivo evaluables con candidato exacto / pares evaluables de este grupo.", valores)
        series[dimension, tipo].append(Punto(clave, c.etiqueta(dimension, clave), id_))
    for (dimension, tipo), puntos in series.items():
        s.serie(f"contexto.{dimension}.{tipo.lower()}", f"Reconocimiento por {dimension} ({tipo})",
                "barras", "%", puntos)
    for tipo in TIPOS_CAMION:
        puntos = []
        total = sum(n for _, n in letras[tipo])
        errores = sum(len(filas) for (clase, _, _), filas in confusiones.items() if clase == tipo)
        s.medir(f"ocr.{tipo.lower()}.sustituciones", f"Sustituciones de caracteres ({tipo})",
                "Diferencias posicionales entre caracteres alfanuméricos en regiones comparables.",
                "sustituciones", errores if total else None, [r for r, _ in letras[tipo]], muestra=total, exclusiones=sin_letras[tipo])
        for (clase, real, observado), filas in sorted(confusiones.items()):
            if clase == tipo:
                etiqueta = f"{real} leído como {observado}"
                id_ = s.contar(f"ocr.{tipo.lower()}.{clave_json([real, observado])}", etiqueta,
                               "Sustitución posicional en texto OCR y referencia de igual longitud.", "sustituciones", filas)
                puntos.append(Punto(id_, etiqueta, id_))
        s.serie(f"ocr.confusiones.{tipo.lower()}", f"Confusiones de caracteres OCR ({tipo})", "tabla", "sustituciones", puntos)
    detector(c, s)
    comparar_jornadas(c, s, grupos)


def curva(s, base, tipo, filas):
    cohorte = [(o, d) for o, d in filas if d["curva_resuelta"] and codigos(o)]
    excluidos = defaultdict(list)
    for o, d in filas:
        if not d["curva_resuelta"] or not codigos(o):
            excluidos[d["motivo_auto"]].append(o["ref"])
    d = len(cohorte)
    puntos, exposicion, exposicion_total, primeros = [], [], [], []
    for k in sorted({n for _, v in filas for n in v["ordinales"]}):
        aciertos = [o for o, v in cohorte if v["primero"] is not None and v["primero"] <= k]
        alcanzan = [o for o, v in cohorte if k in v["ordinales"]]
        n = len(aciertos)
        clave = s.medir(f"{base}.acumulado.{k}", f"Acierto hasta el intento {k} ({tipo})",
                        "Objetivos con primer acierto hasta k / cohorte verificable fija.", "%",
                        100*n/d if d else None, [o["ref"] for o, _ in cohorte], numerador=n, denominador=d,
                        exclusiones=excluidos, motivo=None if d else "sin cohorte")
        puntos.append(Punto(str(k), str(k), clave, k))
        clave = s.contar(f"{base}.expuestos.{k}", f"Objetivos observados en el intento {k}", "Exposición real de la cohorte fija.",
                         "objetivos", alcanzan, muestra=d)
        exposicion.append(Punto(str(k), str(k), clave, k))
        alcance_total = [o for o, v in filas if k in v["ordinales"]]
        clave = s.contar(f"{base}.expuestos_inventario.{k}", f"Objetivos del inventario observados en el intento {k}",
                         "Incluye objetivos sin referencia o con dictamen indeterminado.", "objetivos",
                         alcance_total, muestra=len(filas))
        exposicion_total.append(Punto(str(k), str(k), clave, k))
        casos = [o["ref"] for o, v in cohorte if v["primero"] == k]
        clave = s.medir(f"{base}.primero.{k}", f"Primer acierto observado en el intento {k}",
                        "Objetivos cuyo primer acierto de la selección ocurrió en este ordinal físico.",
                        "objetivos", len(casos) if d else None, casos, muestra=d, exclusiones=excluidos)
        primeros.append(Punto(str(k), str(k), clave, k))
    s.serie(base+".acumulado", f"Reconocimiento acumulado ({tipo})", "líneas", "%", puntos, "Intento físico", "intento")
    s.serie(base+".expuestos", f"Exposición por intento ({tipo})", "barras", "objetivos", exposicion)
    s.serie(base+".expuestos_inventario", f"Exposición del inventario ({tipo})", "barras", "objetivos", exposicion_total)
    s.serie(base+".primero", f"Primer acierto ({tipo})", "distribución", "objetivos", primeros)


def comparar_caracteres(c, i, o, real, grupos):
    # Una única región completa permite comparar caracteres efectivamente observados.
    # Un candidato reconstruido, una alternativa o una edición no son texto OCR.
    vistos = set()
    caracteres = 0
    tipo = o["tipo"]
    if tipo == Clase.PATENTE:
        real = SEPARADORES_PATENTE.sub("", real)
    candidatos = i["traza"].get("candidatos", ())
    for indice, oid in i["asignaciones"].items():
        if oid != o["id"]:
            continue
        for evidencia in candidatos[indice].get("evidencias", ()):
            regiones = evidencia.get("regiones", ())
            if len(regiones) != 1:
                continue
            r = regiones[0]
            texto = codigo_comparable(r["texto"], o["tipo"])
            if texto != codigo_comparable(candidatos[indice]["texto_normalizado"], tipo):
                continue
            if tipo == Clase.PATENTE:
                texto = SEPARADORES_PATENTE.sub("", texto)
            if len(real) != len(texto):
                continue
            origen = (r.get("recorte"), r.get("metodo"), r.get("grados"), r["indice_region"])
            if origen in vistos:
                continue
            vistos.add(origen)
            for pos, (a, b) in enumerate(zip(real, texto)):
                if not (a.isalnum() and b.isalnum()):
                    continue
                caracteres += 1
                if a != b:
                    fila = c.registrar("sustitucion", dict(id=clave_json([i["id"], o["id"], origen, pos])),
                                       i["jornada"], inspeccion=o["sesion_id"], objetivo=o["id"], intento=i["id"],
                                       lectura=i["por_indice"].get(indice, {}).get("id"), posicion=pos, real=a, observado=b)
                    grupos[o["tipo"], a, b].append(fila)
    return caracteres


def detector(c, s):
    cajas = defaultdict(list)
    candidatos = defaultdict(list)
    contrastes = defaultdict(list)
    for i in c.intentos.values():
        for caja in i["cajas_visibles"]:
            indice = caja["indice"]
            rev = i["dictamenes"].get(indice, {})
            fila = c.registrar("caja", dict(id=f"{i['id']}/{indice}"), i["jornada"],
                               inspeccion=i["sesion_id"], intento=i["id"], objetivo=rev.get("objetivo"),
                               indice=indice, etiqueta=caja["label"], dictamen=rev)
            tipo = c.objetivos[rev["objetivo"]]["tipo"] if rev.get("objetivo") in c.objetivos else caja["label"].strip().capitalize()
            cajas[tipo].append((fila["ref"], rev.get("estado")))
        for cand in i["candidatos_visibles"]:
            indice = cand["indice"]
            lectura = i["por_indice"].get(indice, {})
            oid = i["asignaciones"][indice]
            fila = c.registrar("candidato", dict(id=f"{i['id']}/{indice}"), i["jornada"],
                               inspeccion=i["sesion_id"], intento=i["id"], objetivo=oid,
                               indice=indice, lectura=lectura.get("id"), codigo=cand["texto_normalizado"],
                               clase=cand["clase"], validacion=cand["validacion"], alternativas=cand.get("sugerencias", ()))
            candidatos[cand["clase"]].append((fila, cand["validacion"]))
            obj = c.objetivos.get(oid)
            tipo = obj["tipo"] if obj else cand["clase"]
            motivo = motivo_referencia(obj) if obj else "sin asociación física revisada"
            if obj and not motivo and oid not in i["objetivos_evaluados"]:
                motivo = "captura sin asociación de evaluación vigente"
            esperado = codigos(obj) if obj else set()
            observado = codigo_comparable(cand["texto_normalizado"], tipo)
            if motivo:
                clase = None
            elif cand["clase"] == tipo and observado in esperado:
                clase = "exacto"
            elif cand["clase"] == tipo and observado and any(observado != v and observado in v for v in esperado):
                clase = "fragmento"
            else:
                clase = "incorrecto"
            contrastes[tipo].append((fila["ref"], clase, motivo))
    for tipo in sorted(set(TIPOS_CAMION) | cajas.keys() | candidatos.keys() | contrastes.keys()):
        filas = cajas[tipo]
        pendientes = [r for r, e in filas if e not in ("confirmada", "falso positivo")]
        positivos = [r for r, e in filas if e == "falso positivo"]
        muestra = len(filas) - len(pendientes)
        s.medir(f"yolo.{tipo.lower()}.falsos_positivos", f"Falsos positivos YOLO ({tipo})",
                "Cajas cuyo último dictamen explícito es falso positivo.", "cajas", len(positivos) if muestra else None,
                positivos, muestra=muestra, exclusiones={"caja sin dictamen definitivo": pendientes}, motivo=None if muestra else "sin cajas revisadas")
        fn, evaluados, excluidos = [], 0, defaultdict(list)
        for o in c.objetivos.values():
            if o["tipo"] != tipo:
                continue
            for i in c.pares[o["id"]]:
                par = f"evaluacion/{o['id']}/{i['id']}"
                proc = i["traza"].get("procesamiento") or {}
                revisiones = i["dictamenes"]
                if any(r["objetivo"] == o["id"] and r["estado"] == "confirmada" for r in revisiones.values()):
                    evaluados += 1
                    continue
                rev = i["revisados"].get(o["id"], {})
                if not rev.get("evaluado") or rev["operador"] == "Sistema":
                    excluidos["presencia en la foto sin revisión explícita"].append(par)
                elif (i["estado"] not in ("finalizado", "con incidencias") or proc.get("segundos_deteccion") is None
                      or proc.get("error_recortes") or proc.get("detecciones_originales") is None):
                    excluidos["detección sin ejecución comprobable"].append(par)
                elif any(revisiones.get(n, {}).get("estado") not in ("confirmada", "falso positivo")
                         for n in range(len(proc["detecciones_originales"]))):
                    excluidos["cajas pendientes de revisión"].append(par)
                else:
                    evaluados += 1
                    fn.append(par)
        s.medir(f"yolo.{tipo.lower()}.falsos_negativos", f"Falsos negativos YOLO ({tipo})",
                "Evaluaciones con presencia revisada y ninguna caja atribuida tras revisar toda la detección.",
                "evaluaciones", len(fn) if evaluados else None, fn, muestra=evaluados, exclusiones=excluidos,
                motivo=None if evaluados else "sin evaluaciones comprobables")
        for clave, estado in (("incompletos", Validacion.INCOMPLETO), ("incorrectos", Validacion.INCORRECTO)):
            s.contar(f"candidatos.{tipo.lower()}.{clave}", f"Candidatos {clave} ({tipo})",
                     "Diagnóstico original del clasificador.", "candidatos", [x for x, v in candidatos[tipo] if v == estado],
                     muestra=len(candidatos[tipo]))
        for clave in ("fragmento", "incorrecto"):
            resultados = contrastes[tipo]
            validos = sum(estado is not None for _, estado, _ in resultados)
            seleccion = [r for r, estado, _ in resultados if estado == clave]
            faltan = defaultdict(list)
            for r, estado, motivo in resultados:
                if estado is None:
                    faltan[motivo].append(r)
            s.medir(f"contraste.{tipo.lower()}.{clave}", f"Candidato {clave} frente a terreno ({tipo})",
                    "Comparación de clase y código con la referencia independiente del objetivo evaluado.",
                    "candidatos", len(seleccion) if validos else None, seleccion, muestra=validos, exclusiones=faltan)


def comparar_jornadas(c, s, grupos):
    por_jornada = defaultdict(list)
    for i in c.intentos.values():
        por_jornada[i["jornada"]].append(i)
    puntos = []
    for j in c.jornadas.values():
        id_ = s.contar("comparacion.solicitudes."+j["id"], j["nombre"], "Solicitudes seleccionadas de la jornada.",
                       "solicitudes", por_jornada[j["id"]])
        puntos.append(Punto(j["id"], j["nombre"], id_))
    s.serie("comparacion.solicitudes", "Actividad entre jornadas", "barras", "solicitudes", puntos)
    finales = defaultdict(list)
    for filas in grupos.values():
        for obj, detalle in filas:
            finales[obj["sesion_id"]].append(detalle["final"])
    dictamenes = []
    for sesion in c.inspecciones.values():
        estados = finales[sesion["id"]]
        valor = False if False in estados else True if estados and None not in estados else None
        dictamenes.append((sesion["ref"], valor, "sin inventario evaluable" if not estados else "inventario con resultados pendientes"))
    proporcion(s, "contraste.inspecciones_inventario", "Inspecciones con inventario seleccionado correcto",
               "Visitas con todos sus objetivos seleccionados correctos / visitas con dictamen determinable.", dictamenes)
    for tipo in TIPOS_CAMION:
        puntos = []
        por_jornada = defaultdict(list)
        for o, d in grupos[tipo]:
            por_jornada[o["jornada"]].append((o["ref"], d["exacto"], d["motivo_auto"]))
        for j in c.jornadas.values():
            id_ = proporcion(s, f"comparacion.exacto.{tipo.lower()}.{j['id']}", j["nombre"],
                             "Reconocimiento exacto en los objetivos evaluables de la jornada.", por_jornada[j["id"]])
            puntos.append(Punto(j["id"], j["nombre"], id_))
        s.serie(f"comparacion.exacto.{tipo.lower()}", f"Reconocimiento entre jornadas ({tipo})", "barras", "%", puntos)


NOMBRES = {
    "sugerencia_correcta": "Sugerencia correcta aceptada",
    "candidato_correcto": "Selección de otro candidato correcto",
    "caracteres": "Corrección de caracteres",
    "formato": "Cambio exclusivamente de formato",
    "clasificacion": "Cambio de clasificación",
    "manual": "Ingreso manual completo",
    "descarte": "Descarte",
    "reasociacion": "Reasociación",
    "asociacion": "Asociación inicial",
    "inclusion": "Inclusión revisada",
    "seleccion_incorrecta": "Selección comprobada incorrecta",
    "seleccion_indeterminada": "Selección sin comprobación suficiente",
    "otra": "Otra intervención registrada",
}


def clasificar_evento(e):
    accion = e["accion"]
    antes, despues = e["anterior"] or {}, e["posterior"] or {}
    if accion == AccionCampo.CORREGIR:
        tipo = despues.get("tipo") or antes.get("tipo")
        categorias = []
        if antes.get("tipo") and tipo != antes["tipo"]:
            categorias.append("clasificacion")
        a, b = antes.get("codigo"), despues.get("codigo")
        if a is not None and b is not None:
            if codigo_comparable(a, tipo) != codigo_comparable(b, tipo):
                categorias.append("caracteres")
            elif not categorias and (a != b or despues.get("tipo_cambio") == "formato"
                                     or despues.get("codigo_ingresado", a) != a):
                categorias.append("formato")
        return categorias or ["otra"]
    if accion in (AccionCampo.SUGERENCIA, AccionCampo.CANDIDATO):
        obj = e["objetivo_evento"]
        candidato = e["candidato_original"]
        if (not obj or motivo_referencia(obj) or not candidato
                or e["era_sugerida"] != (accion == AccionCampo.SUGERENCIA)):
            return ["seleccion_indeterminada"]
        if candidato["clase"] != obj["tipo"] or codigo_comparable(candidato["texto_normalizado"], obj["tipo"]) not in codigos(obj):
            return ["seleccion_incorrecta"]
        return ["sugerencia_correcta" if accion == AccionCampo.SUGERENCIA else "candidato_correcto"]
    return [{AccionCampo.MANUAL: "manual", AccionCampo.CLASIFICAR: "clasificacion",
             AccionCampo.REASOCIAR: "reasociacion", AccionCampo.DESCARTAR: "descarte",
             AccionCampo.INCLUIR: "inclusion", AccionCampo.ASOCIAR: "asociacion"}.get(accion, "otra")]


def intervenciones(c, s):
    eventos = defaultdict(list)
    for e in c.eventos:
        categorias = clasificar_evento(e)
        c.registros[e["ref"]]["categorias"] = categorias
        for categoria in categorias:
            eventos[categoria].append(e)
    s.contar("intervencion.eventos", "Eventos de intervención", "Una fila de historial operativo por ID.",
             "eventos", c.eventos)
    afectados = {o for e in c.eventos for o in e["afectados"]}
    sin_vinculo = [e["ref"] for e in c.eventos if not e["afectados"]]
    s.medir("intervencion.objetivos", "Objetivos afectados", "Objetivos distintos en los extremos documentados de los eventos.",
            "objetivos", len(afectados) if afectados or not sin_vinculo else None, [f"objetivo/{o}" for o in sorted(afectados)],
            exclusiones={"evento sin objetivo documentado": sin_vinculo})
    for clave, nombre in NOMBRES.items():
        filas = eventos[clave]
        excl = {}
        indeterminados = []
        if clave in ("sugerencia_correcta", "candidato_correcto"):
            accion = AccionCampo.SUGERENCIA if clave == "sugerencia_correcta" else AccionCampo.CANDIDATO
            indeterminados = [e for e in eventos["seleccion_indeterminada"] if e["accion"] == accion]
            excl = {"selección sin referencia o asociación verificable": [e["ref"] for e in indeterminados]}
            muestra = sum(e["accion"] == accion for e in c.eventos) - len(indeterminados)
        else:
            muestra = len(c.eventos)
        conocidos = bool(muestra or not indeterminados)
        s.medir(f"intervencion.{clave}.eventos", nombre, "Eventos históricos de esta categoría.",
                "eventos", len(filas) if conocidos else None, [e["ref"] for e in filas], muestra=muestra, exclusiones=excl)
        ids = sorted({o for e in filas for o in e["afectados"]})
        sin_asignar = [e["ref"] for e in filas if not e["afectados"]]
        s.medir(f"intervencion.{clave}.objetivos", f"Objetivos con {nombre.lower()}",
                "Objetivos distintos documentados en los eventos de esta categoría.", "objetivos",
                len(ids) if conocidos and (ids or not sin_asignar) else None, [f"objetivo/{o}" for o in ids],
                exclusiones=dict(excl, **{"evento sin objetivo documentado": sin_asignar}))
    distribucion = defaultdict(list)
    for o in c.objetivos.values():
        lecturas = c.lecturas_objetivo[o["id"]]
        incluidas = [l for l in lecturas if lectura_incluida(l)]
        if not incluidas:
            clave = "descarte" if lecturas and all(l["incluida"] == 0 or l["estado"] == "descartada" for l in lecturas) else "sin_resolver"
        else:
            origenes = set()
            for l in incluidas:
                historia = c.historial[l["id"]]
                cambios, decisiones = [], []
                for e in historia:
                    for cat in clasificar_evento(e):
                        if cat in ("manual", "caracteres", "clasificacion", "formato"):
                            cambios.append(cat)
                        elif cat in ("sugerencia_correcta", "candidato_correcto", "seleccion_incorrecta",
                                     "seleccion_indeterminada", "inclusion"):
                            if cat != "inclusion" and e["objetivo"] != o["id"]:
                                cat = "seleccion_indeterminada"
                            decisiones.append(cat)
                if cambios:
                    origenes.add(next(k for k in ("manual", "caracteres", "clasificacion", "formato") if k in cambios))
                elif l["modo"] == "manual":
                    origenes.add("manual")
                else:
                    origenes.add(decisiones[-1] if decisiones else "incluido_sin_historial")
            clave = origenes.pop() if len(origenes) == 1 else "mixto"
        c.registros[o["ref"]]["categoria_final"] = clave
        distribucion[clave].append(o)
    s.contar("intervencion.sin_resolver", "Objetivos sin resultado incluido",
             "Inventario sin lectura incluida y asociada, incluidos los descartes.", "objetivos",
             distribucion["sin_resolver"] + distribucion["descarte"], muestra=len(c.objetivos))
    etiquetas = dict(NOMBRES, sin_resolver="Sin resolver", mixto="Resultados de distinto origen",
                     incluido_sin_historial="Incluido sin decisión atribuible")
    puntos = []
    for clave, filas in sorted(distribucion.items()):
        id_ = s.contar("intervencion.final."+clave, etiquetas[clave], "Una categoría final por objetivo físico.",
                       "objetivos", filas, muestra=len(c.objetivos))
        puntos.append(Punto(clave, etiquetas[clave], id_))
    s.serie("intervencion.final", "Intervención final por objetivo", "distribución", "objetivos", puntos)
