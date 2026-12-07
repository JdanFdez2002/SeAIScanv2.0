import csv
import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from Compartido.ocr import RegionOCR, ResultadoOCR
from Compartido.seguimiento import Detection
from OCR.coordinador import METODOS, ORIGINAL, LecturaRecorte, ProcesamientoFoto, ResultadoRecortes
from OCR.rotaciones import ORIENTACIONES, LecturaOrientada, ResultadoRotaciones, normalizar_caja

DATOS = Path(__file__).resolve().parents[1] / "Datos" / "OCR"
PARTICIONES = ("Desarrollo", "Evaluación")
ESTADOS = ("Legible", "Ilegible", "Sin texto")
DIFICULTADES = ("Sin clasificar", "Fácil", "Media", "Difícil")
RESULTADOS_CODIGO = ("Completo", "Parcial", "Incorrecto", "Ausente", "Pendiente",
                     "Ilegible", "Sin etiqueta", "Error de procesamiento")


@dataclass(frozen=True)
class Etiqueta:
    codigo: str = ""
    dificultad: str = DIFICULTADES[0]
    estado: str = ESTADOS[0]
    particion: str = PARTICIONES[0]
    adicionales: tuple[str, ...] = ()


@dataclass(frozen=True)
class LecturaImportada:
    etiqueta: Etiqueta
    resultado: ResultadoOCR | None
    error: str
    ajustes: dict[str, str]
    procesamiento: ProcesamientoFoto | None = None


class Etiquetas:
    def __init__(self):
        DATOS.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DATOS / "etiquetas.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS etiquetas
            (ruta TEXT PRIMARY KEY, codigo TEXT, dificultad TEXT, estado TEXT, particion TEXT)""")
        columnas = {fila[1] for fila in self.db.execute("PRAGMA table_info(etiquetas)")}
        if "adicionales" not in columnas:
            self.db.execute("ALTER TABLE etiquetas ADD COLUMN adicionales TEXT NOT NULL DEFAULT '[]'")

    def leer(self, ruta: Path, predeterminada: Etiqueta | None = None) -> Etiqueta:
        fila = self.db.execute("SELECT codigo,dificultad,estado,particion,adicionales FROM etiquetas WHERE ruta=?",
                               (str(ruta.resolve()),)).fetchone()
        return Etiqueta(*fila[:4], tuple(json.loads(fila[4]))) if fila else predeterminada or Etiqueta()

    def guardar(self, ruta: Path, etiqueta: Etiqueta):
        with self.db:
            self.db.execute("""INSERT OR REPLACE INTO etiquetas
                            (ruta,codigo,dificultad,estado,particion,adicionales) VALUES (?,?,?,?,?,?)""",
                            (str(ruta.resolve()), etiqueta.codigo, etiqueta.dificultad, etiqueta.estado,
                             etiqueta.particion, json.dumps(etiqueta.adicionales, ensure_ascii=False)))


def textos_por_lectura(resultado):
    if isinstance(resultado, ResultadoRecortes):
        return tuple(texto for r in resultado.recortes if r.resultado is not None
                     for texto in textos_por_lectura(r.resultado))
    if isinstance(resultado, ResultadoRotaciones):
        return tuple(o.resultado(resultado.dispositivo).texto for o in resultado.orientaciones if not o.error)
    return (resultado.texto,)


def evaluar_codigos(etiqueta: Etiqueta, resultado: ResultadoOCR | None, estado_exacto: str):
    codigos = {}
    if etiqueta.estado == "Legible":
        for codigo in (etiqueta.codigo, *etiqueta.adicionales):
            normalizado = "".join(normalizar_caja(codigo).split())
            if normalizado:
                codigos.setdefault(normalizado, codigo)
    if resultado is None or estado_exacto in ("Error de procesamiento", "Ilegible"):
        return estado_exacto, [], [], None
    # ResultadoOCR.texto separa las regiones consecutivas con saltos de línea.
    lectura = normalizar_caja(resultado.texto)
    lecturas = tuple(normalizar_caja(texto) for texto in textos_por_lectura(resultado))
    if etiqueta.estado == "Sin texto":
        return ("Incorrecto" if lectura.strip() else "Completo"), [], [], 0
    if not codigos:
        return "Sin etiqueta", [], [], None

    reconocidos, omitidos = [], []
    for normalizado, codigo in codigos.items():
        patron = r"(?<![^\W_])" + r"\s*".join(map(re.escape, normalizado)) + r"(?![^\W_])"
        (reconocidos if any(re.search(patron, texto) for texto in lecturas) else omitidos).append(codigo)
    if not omitidos:
        estado = "Completo"
    elif reconocidos:
        estado = "Parcial"
    else:
        estado = "Incorrecto" if lectura.strip() else "Ausente"
    return estado, reconocidos, omitidos, len(codigos)


def distancia(referencia: str, lectura: str) -> int:
    anterior = list(range(len(lectura) + 1))
    for i, esperado in enumerate(referencia, 1):
        fila = [i]
        for j, recibido in enumerate(lectura, 1):
            fila.append(min(fila[-1]+1, anterior[j]+1, anterior[j-1]+(esperado != recibido)))
        anterior = fila
    return anterior[-1]


def evaluar(ruta: Path, etiqueta: Etiqueta, resultado: ResultadoOCR | None, error: str = "") -> dict:
    lectura = resultado.texto if resultado is not None else ""
    referencia = "" if etiqueta.estado == "Sin texto" else etiqueta.codigo
    cambios = None
    if error:
        estado = "Error de procesamiento"
    elif resultado is None:
        estado = "Pendiente"
    elif etiqueta.estado == "Ilegible":
        estado = "Ilegible"
    elif not referencia and etiqueta.estado != "Sin texto":
        estado = "Sin etiqueta"
    else:
        cambios = distancia(referencia, lectura)
        if lectura == referencia:
            estado = "Exacta"
        elif lectura:
            estado = "Incorrecta"
        else:
            estado = "Ausente"
    estado_codigo, reconocidos, omitidos, cantidad = evaluar_codigos(etiqueta, resultado, estado)
    return dict(archivo=str(ruta), particion=etiqueta.particion, dificultad=etiqueta.dificultad,
                estado=etiqueta.estado, referencia=referencia, lectura=lectura, resultado=estado,
                ediciones=cambios, segundos=resultado.segundos if resultado else None,
                dispositivo=resultado.dispositivo if resultado else "", error=error,
                resultado_codigo=estado_codigo, codigos_evaluados=cantidad,
                codigos_reconocidos=len(reconocidos),
                referencias_adicionales_json=json.dumps(etiqueta.adicionales, ensure_ascii=False),
                reconocidos_json=json.dumps(reconocidos, ensure_ascii=False),
                omitidos_json=json.dumps(omitidos, ensure_ascii=False))


def metricas(filas):
    puntuadas = [f for f in filas if f["ediciones"] is not None]
    exactas = sum(f["resultado"] == "Exacta" for f in puntuadas)
    incorrectas = sum(f["resultado"] == "Incorrecta" for f in puntuadas)
    ausentes = sum(f["resultado"] == "Ausente" for f in puntuadas)
    caracteres = sum(len(f["referencia"]) for f in puntuadas)
    tiempos = [f["segundos"] for f in filas if f["segundos"] is not None]
    por_codigo = [f for f in filas if f["codigos_evaluados"] is not None]
    completos, parciales, errores_codigo, ausentes_codigo = (
        sum(f["resultado_codigo"] == estado for f in por_codigo) for estado in RESULTADOS_CODIGO[:4])
    esperados = sum(f["codigos_evaluados"] for f in por_codigo)
    reconocidos = sum(f["codigos_reconocidos"] for f in por_codigo)
    return dict(evaluables=len(puntuadas), total=len(filas), incorrectas=incorrectas, ausentes=ausentes,
                exactitud_pct=100 * exactas / len(puntuadas) if puntuadas else None,
                cer_pct=100 * sum(f["ediciones"] for f in puntuadas) / caracteres if caracteres else None,
                media_segundos=sum(tiempos) / len(tiempos) if tiempos else None,
                fotos_evaluables_codigo=len(por_codigo), completos=completos, parciales=parciales,
                incorrectos_codigo=errores_codigo, ausentes_codigo=ausentes_codigo,
                completo_pct=100 * completos / len(por_codigo) if por_codigo else None,
                codigos_esperados=esperados, codigos_reconocidos=reconocidos,
                codigos_reconocidos_pct=100 * reconocidos / esperados if esperados else None)


def efecto_recorte(original, recortes, respaldo):
    if respaldo and not original["error"] and not recortes["error"]:
        return "Foto completa"
    if original["codigos_evaluados"] is None or recortes["codigos_evaluados"] is None:
        return "Sin evaluar"
    antes = set(json.loads(original["reconocidos_json"]))
    despues = set(json.loads(recortes["reconocidos_json"]))
    if despues - antes and antes - despues:
        return "Mixto"
    if despues - antes:
        return "Mejora"
    if antes - despues:
        return "Empeora"
    if original["ediciones"] is not None and recortes["ediciones"] is not None:
        if recortes["ediciones"] < original["ediciones"]:
            return "Mejora"
        if recortes["ediciones"] > original["ediciones"]:
            return "Empeora"
    return "Sin cambio"


def resumen(filas):
    m = metricas(filas)
    def formato(clave, unidad):
        return "—" if m[clave] is None else f"{m[clave]:.3f} {unidad}"
    return (f"{m['evaluables']}/{m['total']} evaluables · Exactitud {formato('exactitud_pct', '%')} · "
            f"CER {formato('cer_pct', '%')}\nIncorrectas {m['incorrectas']} · Ausentes {m['ausentes']} · "
            f"Tiempo medio {formato('media_segundos', 's')}\n"
            f"Códigos {m['codigos_reconocidos']}/{m['codigos_esperados']} "
            f"({formato('codigos_reconocidos_pct', '%')}) · Completo {formato('completo_pct', '%')}\n"
            f"Completos {m['completos']} · Parciales {m['parciales']} · "
            f"Incorrectos {m['incorrectos_codigo']} · Ausentes {m['ausentes_codigo']}")


def exportar(ruta, filas):
    por_particion = {p: metricas([f for f in filas if f["particion"] == p]) for p in PARTICIONES}
    por_grupo = {(p, d): metricas([f for f in filas if f["particion"] == p and f["dificultad"] == d])
                 for p in PARTICIONES for d in DIFICULTADES}
    filas = [dict(f, **{f"particion_{k}": v for k, v in por_particion[f["particion"]].items()},
                  **{f"grupo_{k}": v for k, v in por_grupo[f["particion"], f["dificultad"]].items()})
             for f in filas]
    with ruta.open("w", newline="", encoding="utf-8-sig") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=filas[0].keys())
        escritor.writeheader()
        escritor.writerows(filas)


CAMPOS_AJUSTES = ("grados", "gris", "contraste", "nitidez", "escala", "binaria",
                  "dispositivo_solicitado", "umbral_deteccion", "umbral_reconocimiento",
                  "rotacion_automatica", "metodo", "confianza_yolo", "resolucion_yolo", "margen_recorte")


def regiones_csv(datos):
    return tuple(RegionOCR(r["texto"], float(r["confianza"]),
                           tuple(tuple(p) for p in r["puntos"])) for r in datos)


def orientaciones_csv(datos):
    orientaciones = tuple(LecturaOrientada(int(o["grados"]), regiones_csv(o["regiones"]),
                                         float(o["segundos"]), o.get("error", "")) for o in datos)
    if tuple(o.grados for o in orientaciones) != ORIENTACIONES:
        raise ValueError("El CSV debe incluir las cuatro orientaciones.")
    return orientaciones


def resultado_csv(datos):
    if datos is None:
        return None
    campos = regiones_csv(datos["regiones"]), float(datos["segundos"]), datos["dispositivo"]
    if "orientaciones" in datos:
        return ResultadoRotaciones(*campos, orientaciones_csv(datos["orientaciones"]))
    if "recortes" in datos:
        recortes = tuple(LecturaRecorte(r["archivo"], tuple(r["limites"]),
                                        Detection(**r["deteccion"]) if r["deteccion"] is not None else None,
                                        resultado_csv(r["resultado"]), r["error"], r.get("segundos"))
                         for r in datos["recortes"])
        return ResultadoRecortes(*campos, recortes)
    return ResultadoOCR(*campos)


@contextmanager
def abrir_csv(ruta):
    with ruta.open(newline="", encoding="utf-8-sig") as archivo:
        limite = csv.field_size_limit()
        try:
            csv.field_size_limit(max(limite, ruta.stat().st_size))
            yield archivo
        finally:
            csv.field_size_limit(limite)


def importar_lecturas(ruta: Path):
    lecturas = {}
    with abrir_csv(ruta) as archivo:
        lector = csv.DictReader(archivo)
        requeridos = {"archivo", "particion", "dificultad", "estado", "referencia",
                     "lectura", "regiones_json", "segundos", "dispositivo", "error"}
        if not requeridos.issubset(lector.fieldnames or ()):
            raise ValueError("El CSV debe ser una exportación del laboratorio OCR.")
        for fila in lector:
            try:
                if not all(fila[k] is not None for k in requeridos) or not fila["archivo"]:
                    raise ValueError("Faltan campos obligatorios.")
                if (fila["estado"] not in ESTADOS or fila["dificultad"] not in DIFICULTADES
                        or fila["particion"] not in PARTICIONES):
                    raise ValueError("Estado, dificultad o partición desconocidos.")
                adicionales = json.loads(fila.get("referencias_adicionales_json") or "[]")
                if not isinstance(adicionales, list) or not all(isinstance(c, str) for c in adicionales):
                    raise ValueError("Los códigos adicionales deben ser una lista de textos.")
                etiqueta = Etiqueta(fila["referencia"], fila["dificultad"], fila["estado"],
                                    fila["particion"], tuple(adicionales))
                metodo = fila.get("metodo") or ORIGINAL
                if metodo not in METODOS:
                    raise ValueError(f"Método OCR desconocido: {metodo}.")
                resultado = None
                if fila["segundos"] and not fila["error"] and not fila.get("procesamiento_json"):
                    regiones = regiones_csv(json.loads(fila["regiones_json"] or "[]"))
                    segundos, dispositivo = float(fila["segundos"]), fila["dispositivo"]
                    if (fila.get("rotacion_automatica") or "").lower() == "true":
                        orientaciones = orientaciones_csv(json.loads(fila.get("orientaciones_json") or "[]"))
                        resultado = ResultadoRotaciones(regiones, segundos, dispositivo, orientaciones)
                    else:
                        resultado = ResultadoOCR(regiones, segundos, dispositivo)
                procesamiento = None
                if fila.get("procesamiento_json"):
                    datos = json.loads(fila["procesamiento_json"])
                    datos["original"] = resultado_csv(datos["original"])
                    datos["recortes"] = resultado_csv(datos["recortes"])
                    datos["detecciones_originales"] = tuple(Detection(**d) for d in datos.get("detecciones_originales", ()))
                    procesamiento = ProcesamientoFoto(**datos)
                    resultado = procesamiento.original if metodo == ORIGINAL else procesamiento.recortes
                if (resultado.texto if resultado is not None else "") != fila["lectura"]:
                    raise ValueError("La lectura y las regiones difieren.")
                foto = Path(fila["archivo"]).resolve()
                lecturas[foto] = LecturaImportada(etiqueta, resultado, fila["error"],
                                                  {k: fila.get(k) or "" for k in CAMPOS_AJUSTES}, procesamiento)
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Fila {lector.line_num}: {exc}") from exc
    return lecturas
