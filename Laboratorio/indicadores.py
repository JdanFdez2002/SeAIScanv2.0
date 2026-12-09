"""Indicadores operativos y construcción del contrato de salida."""
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from statistics import fmean, median

from Compartido.estadisticas import Metrica, Punto, ResultadoEstadistico, Serie
from Laboratorio.cohorte import captura_fisica, clave_json
from Laboratorio.reconocimiento import reconocimiento, intervenciones
from Registros.seleccion import TIPOS_CAMION, agrupar, codigo_comparable, lectura_incluida


def refs(filas):
    return [f["ref"] for f in filas]


class Salida:
    def __init__(self, c):
        self.resultado = ResultadoEstadistico(c.filtros, {}, {}, c.registros, dict(c.dimensiones))

    def medir(self, id_, nombre, descripcion, unidad, valor, registros, *, muestra=None,
              numerador=None, denominador=None, exclusiones=None, motivo=None):
        registros = tuple(registros)
        exclusiones = exclusiones or {}
        motivos = {k: len(v) for k, v in exclusiones.items() if v}
        excluidos = sum(motivos.values())
        if valor is None and not (motivos or motivo):
            motivo = "sin muestra evaluable"
        if motivo:
            motivos.setdefault(motivo, 0)
        estado = "no disponible" if valor is None else "parcial" if excluidos else "disponible"
        self.resultado.metricas[id_] = Metrica(
            id_, nombre, descripcion, valor, unidad, numerador, denominador,
            len(registros) if muestra is None else muestra, excluidos, motivos, estado, self.resultado.filtros,
            tuple(dict.fromkeys(registros)), tuple(dict.fromkeys(r for lista in exclusiones.values() for r in lista)))
        return id_

    def contar(self, id_, nombre, descripcion, unidad, filas, **kwargs):
        registros = refs(filas)
        return self.medir(id_, nombre, descripcion, unidad, len(registros), registros, **kwargs)

    def serie(self, id_, nombre, forma, unidad, puntos, eje_x="", unidad_x=""):
        self.resultado.series[id_] = Serie(id_, nombre, forma, unidad, tuple(puntos), eje_x, unidad_x)


def duracion(s):
    if s["fin"] is not None:
        segundos = (datetime.fromisoformat(s["fin"]) - datetime.fromisoformat(s["inicio"])).total_seconds()
        if segundos >= 0:
            return segundos
    return None


def percentil(ordenados, fraccion):
    posicion = (len(ordenados) - 1) * fraccion
    inferior = int(posicion)
    superior = min(inferior + 1, len(ordenados) - 1)
    return ordenados[inferior] + (ordenados[superior] - ordenados[inferior]) * (posicion - inferior)


def resumen(salida, prefijo, nombre, unidad, muestras):
    validos = [(v, r) for v, r in muestras if type(v) in (int, float) and isfinite(v) and v >= 0]
    valores = sorted(v for v, _ in validos)
    faltantes = [r for v, r in muestras if type(v) not in (int, float) or not isfinite(v) or v < 0]
    for clave, funcion in (("media", fmean), ("mediana", median), ("minimo", min), ("maximo", max),
                           ("p90", lambda x: percentil(x, .90)), ("p95", lambda x: percentil(x, .95))):
        salida.medir(f"{prefijo}.{clave}", f"{nombre} ({clave})", f"{clave} de los valores registrados de {nombre.lower()}.",
                     unidad, funcion(valores) if valores else None, [r for _, r in validos],
                     numerador=sum(valores) if clave == "media" else None,
                     denominador=len(valores) if clave == "media" else None,
                     exclusiones={"sin medición válida": faltantes}, motivo=None if valores else "sin muestra")


def operacion(c, s):
    sesiones = list(c.inspecciones.values())
    intentos = list(c.intentos.values())
    lecturas = list(c.lecturas.values())
    capturas = defaultdict(list)
    por_sesion = Counter()
    for i in intentos:
        if i["foto"]:
            capturas[i["jornada"], i["sesion_id"], captura_fisica(i)].append(i)
    for _, sid, _ in capturas:
        por_sesion[sid] += 1

    for clave, nombre, filas, unidad, descripcion in (
        ("jornadas", "Jornadas", c.jornadas.values(), "jornadas", "Jornadas del ámbito seleccionado."),
        ("camiones", "Camiones evaluados", sesiones, "inspecciones", "Una visita por sesión técnica."),
        ("objetivos", "Objetivos inventariados", c.objetivos.values(), "objetivos", "Identidades físicas del inventario seleccionado."),
        ("abiertas", "Inspecciones abiertas", [x for x in sesiones if not x["fin"]], "inspecciones", "Sesiones sin cierre."),
        ("cerradas", "Inspecciones cerradas", [x for x in sesiones if x["fin"]], "inspecciones", "Sesiones con cierre administrativo."),
        ("solicitudes", "Solicitudes de adquisición", intentos, "solicitudes", "UUID distintos, incluidos fallos y reprocesamientos."),
        ("sin_foto", "Solicitudes terminadas sin captura", [i for i in intentos if not i["foto"] and i["estado"] != "en curso"],
         "solicitudes", "Solicitudes terminadas sin original archivado."),
        ("en_curso", "Solicitudes en curso", [i for i in intentos if i["estado"] == "en curso"], "solicitudes", "Estado persistido en la consulta."),
        ("sin_asociacion", "Capturas sin objetivo evaluado", [i for i in intentos if i["foto"] and not i["objetivos_evaluados"]],
         "solicitudes", "Original archivado sin par vigente con un objetivo de inventario."),
        ("incluidas", "Lecturas incluidas", [l for l in lecturas if lectura_incluida(l)], "lecturas", "Decisión vigente según Registros."),
        ("descartadas", "Lecturas descartadas", [l for l in lecturas if l["estado"] != "obsoleta" and
         (l["incluida"] == 0 or l["estado"] == "descartada")], "lecturas", "Decisión negativa vigente o estado descartado."),
        ("pendientes", "Lecturas pendientes", [l for l in lecturas if l["codigo_pendiente"] and l["estado"] == "vigente" and l["incluida"] != 0],
         "lecturas", "Pendiente de código, vigente y sin descarte."),
    ):
        s.contar("operacion."+clave, nombre, descripcion, unidad, filas)
    for clave, nombre, grupos in (
        ("capturas", "Capturas físicas", list(capturas.values())),
        ("independientes", "Capturas independientes", [v for (_, sid, _), v in capturas.items() if sid is None]),
        ("asociadas", "Capturas de inspección", [v for (_, sid, _), v in capturas.items() if sid is not None]),
    ):
        s.medir("operacion."+clave, nombre, "Originales físicos distintos dentro de cada inspección o grupo independiente.",
                "capturas", len(grupos), [i["ref"] for g in grupos for i in g], muestra=len(grupos))
    oportunidades = sum(len({captura_fisica(i) for i in grupo}) for grupo in c.pares.values())
    s.medir("operacion.intentos", "Intentos físicos por objetivo", "Pares distintos de objetivo y captura evaluada.",
            "pares", oportunidades, refs(o for o in c.objetivos.values() if c.pares[o["id"]]), muestra=oportunidades)
    s.medir("operacion.vehiculos_unicos", "Vehículos físicos únicos", "El ID de inspección identifica la visita.",
            "vehículos", None, (), exclusiones={"sin identidad física de vehículo": refs(sesiones)})
    asociadas = sum(por_sesion[x["id"]] for x in sesiones)
    s.medir("operacion.capturas_por_inspeccion", "Capturas por inspección", "Capturas asociadas / inspecciones seleccionadas.",
            "capturas/inspección", asociadas / len(sesiones) if sesiones else None, refs(sesiones),
            numerador=asociadas, denominador=len(sesiones), motivo=None if sesiones else "sin inspecciones")
    tiempos = [(duracion(x), x["ref"]) for x in sesiones]
    resumen(s, "operacion.duracion", "Duración de inspección", "s", tiempos)
    horas = sum(v for v, _ in tiempos if v is not None and v > 0) / 3600
    validas = [r for v, r in tiempos if v is not None and v > 0]
    s.medir("operacion.productividad", "Inspecciones por hora de inspección", "Inspecciones cerradas / suma de sus duraciones en horas.",
            "inspecciones/h", len(validas)/horas if horas else None, validas, numerador=len(validas), denominador=horas,
            exclusiones={"sin duración positiva": [r for v, r in tiempos if v is None or v <= 0]}, motivo=None if horas else "sin exposición")
    codigos = defaultdict(set)
    por_codigo = defaultdict(list)
    por_jornada = defaultdict(list)
    for l in lecturas:
        clave = (l["tipo"], codigo_comparable(l["codigo"], l["tipo"]))
        if lectura_incluida(l):
            codigos[l["sesion_id"]].add(clave)
        if l["codigo"] and l["tipo"] in TIPOS_CAMION and l["estado"] != "obsoleta":
            por_codigo[l["jornada"], l["sesion_id"], clave].append(l)
        captura = c.intentos.get(l["intento_id"])
        serie = captura["entrada"].get("serie_provisional") if captura else None
        if l["estado"] != "obsoleta":
            por_jornada[l["jornada"]].append(dict(l, objetivo=l["objetivo"] or serie))
    incluidos, descartados = [], []
    for grupo in por_codigo.values():
        if any(lectura_incluida(l) for l in grupo):
            incluidos.append(grupo)
        elif all(l["incluida"] == 0 or l["estado"] == "descartada" for l in grupo):
            descartados.append(grupo)
    pendientes = []
    for filas in por_jornada.values():
        for grupo in agrupar(filas):
            if grupo["codigo_pendiente"] and not grupo["rechazada"]:
                pendientes.append([c.lecturas[lid] for lid in grupo["ids"]])
    for clave, nombre, grupos in (("incluidos", "Identificadores incluidos", incluidos),
                                 ("descartados", "Identificadores descartados", descartados),
                                 ("pendientes", "Identificadores pendientes", pendientes)):
        s.medir(f"operacion.identificadores_{clave}", nombre, "Grupos de lecturas del ámbito por decisión vigente.",
                "grupos", len(grupos), [l["ref"] for g in grupos for l in g], muestra=len(grupos))
    distribucion = defaultdict(list)
    for sesion in sesiones:
        distribucion[len(codigos[sesion["id"]])].append(sesion)
        c.registros[sesion["ref"]].update(capturas=por_sesion[sesion["id"]], identificadores=len(codigos[sesion["id"]]))
    puntos = []
    for n, grupo in sorted(distribucion.items()):
        id_ = s.contar(f"operacion.distribucion.{n}", f"Camiones con {n} identificadores",
                       "Pares distintos de clase y código incluidos en la visita.", "inspecciones", grupo)
        puntos.append(Punto(str(n), str(n), id_, n))
    s.serie("operacion.identificadores_camion", "Identificadores incluidos por camión", "distribución", "inspecciones", puntos,
            "Cantidad incluida", "identificadores")


def tecnico(c, s):
    campos = {
        "adquisicion": ("Adquisición y archivo", "s"), "captura_camara": ("Captura de cámara", "s"),
        "yolo": ("Detección YOLO", "s"), "ocr": ("Procesamiento OCR", "s"),
        "identificacion": ("Identificación", "s"), "registro": ("Registro de lecturas", "s"),
        "total": ("Total del coordinador", "s"), "reconocimiento": ("Reconocimiento", "s"),
        "preparacion": ("Preparación con Captura", "s"), "procesamiento": ("Procesamiento de foto", "s"),
        "fps": ("Frecuencia de la fuente", "FPS"), "ancho": ("Ancho de imagen", "px"),
        "alto": ("Alto de imagen", "px"), "canales": ("Canales de imagen", "canales"),
        "confianza_ocr": ("Confianza OCR por candidato", "fracción"),
        "confianza_yolo": ("Confianza YOLO por caja", "fracción"),
    }
    grupos = defaultdict(lambda: defaultdict(list))
    dispersion = []
    histograma = defaultdict(list)
    for i in c.intentos.values():
        t = i["traza"]
        p, seg, config = t.get("procesamiento") or {}, t.get("segundos") or {}, t.get("configuracion") or {}
        res = p.get("resolucion") or config.get("resolucion") or (None, None)
        fps = i["entrada"].get("fps")
        mediciones = dict(adquisicion=seg.get("adquisición"), captura_camara=seg.get("captura_camara"),
                          identificacion=seg.get("clasificación"), registro=seg.get("registro"), total=seg.get("total"),
                          reconocimiento=seg.get("reconocimiento"), yolo=p.get("segundos_deteccion"), ocr=p.get("segundos_ocr"),
                          preparacion=p.get("segundos_captura"), procesamiento=p.get("segundos_total"),
                          fps=config.get("fps") if fps is None else fps, ancho=res[0], alto=res[1],
                          canales=p.get("canales") or config.get("canales"))
        muestras = {k: [(v, i["ref"])] for k, v in mediciones.items()}
        for clave, elementos, campo in (("confianza_ocr", i["candidatos_visibles"], "confianza_ocr"),
                                       ("confianza_yolo", i["cajas_visibles"], "confidence")):
            muestras[clave] = [(e.get(campo), i["ref"]) for e in elementos]
        for grupo in ["total", *(f"{k}.{v}" for k, v in i["contexto"].items())]:
            for clave, valores in muestras.items():
                grupos[grupo][clave].extend(valores)
        total = mediciones["total"]
        if total is not None and isfinite(total) and total >= 0:
            limite = next((v for v in (1, 5, 10, 30, 60) if total < v), None)
            histograma[limite].append(i)
            if p.get("detecciones_originales") is not None:
                cajas = len(i["cajas_visibles"])
                metrica = s.medir(f"tecnica.dispersion.{i['id']}", "Duración de la solicitud",
                                  "Total registrado para el número de cajas del ámbito.", "s", total, (i["ref"],))
                dispersion.append(Punto(i["id"], i["inicio"], metrica, cajas))
    grupos.setdefault("total", defaultdict(list))
    for grupo, muestras in grupos.items():
        for clave, (nombre, unidad) in campos.items():
            resumen(s, f"tecnica.{grupo}.{clave}", nombre, unidad, muestras[clave])
    for clave, (nombre, unidad) in campos.items():
        for dimension in ("fuentes", "condiciones", "configuraciones", "versiones", "hardware"):
            puntos = []
            for grupo in sorted(grupos):
                if grupo.startswith(dimension + "."):
                    categoria = grupo.removeprefix(dimension + ".")
                    puntos.append(Punto(categoria, c.etiqueta(dimension, categoria), f"tecnica.{grupo}.{clave}.media"))
            s.serie(f"tecnica.{dimension}.{clave}", f"{nombre} por {dimension}", "tabla", unidad, puntos)
    s.serie("tecnica.dispersion", "Duración según cantidad de cajas", "dispersión", "s", dispersion, "Cajas", "cajas")
    puntos = []
    inferior = 0
    validos = sum(len(filas) for filas in histograma.values())
    sin_total = [r for v, r in grupos["total"]["total"] if v is None or not isfinite(v) or v < 0]
    for limite in (1, 5, 10, 30, 60, None):
        etiqueta = f"[{inferior}, {limite})" if limite else f"{inferior} o más"
        filas = histograma[limite]
        id_ = s.medir(f"tecnica.histograma.{inferior}", etiqueta, "Solicitudes con total registrado en este intervalo.",
                      "solicitudes", len(filas) if validos or not sin_total else None, refs(filas), muestra=validos,
                      exclusiones={"sin tiempo total válido": sin_total})
        puntos.append(Punto(str(inferior), etiqueta, id_, inferior))
        inferior = limite
    s.serie("tecnica.histograma", "Distribución del tiempo total", "histograma", "solicitudes", puntos, "Duración", "s")


def incidencias(c, s):
    categorias = defaultdict(list)
    for n in c.observaciones:
        for categoria in n["categorias"]:
            categorias[categoria].append(n)
    for clave, titulo, grupos in (("observaciones", "Categorías de observaciones", categorias),
                                  ("incidencias", "Incidencias por etapa", defaultdict(list))):
        if clave == "incidencias":
            for i in c.intentos.values():
                for indice, e in enumerate(i["traza"].get("incidencias", ())):
                    fila = c.registrar("incidencia", dict(id=f"{i['id']}/{indice}"), i["jornada"],
                                       inspeccion=i["sesion_id"], intento=i["id"], **e)
                    grupos[e["etapa"]].append(fila)
        puntos = []
        for categoria, filas in sorted(grupos.items()):
            id_ = s.contar(f"{clave}.{clave_json(categoria)}", categoria, titulo, "eventos", filas)
            puntos.append(Punto(categoria, categoria, id_))
        s.serie(clave, titulo, "barras", "eventos", puntos)
    s.contar("observaciones.total", "Acotaciones", "Una fila por observación en cualquier nivel.", "observaciones", c.observaciones)


def calcular_indicadores(c):
    s = Salida(c)
    operacion(c, s)
    reconocimiento(c, s)
    intervenciones(c, s)
    tecnico(c, s)
    incidencias(c, s)
    s.serie("operacion.indicadores", "Actividad operativa", "indicadores", "según indicador",
            [Punto(m.id, m.nombre, m.id) for m in s.resultado.metricas.values()
             if m.id.startswith("operacion.") and m.id.count(".") == 1])
    return s.resultado
