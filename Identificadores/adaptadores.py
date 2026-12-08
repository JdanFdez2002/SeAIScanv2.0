"""Lectura offline del contrato OCR y de los archivos del laboratorio."""
from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from dataclasses import asdict, is_dataclass, replace
from math import isfinite
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from Compartido.identificadores import Origen
from Compartido.seguimiento import Detection

if TYPE_CHECKING:
    from Compartido.ocr import ResultadoOCR
    from OCR.coordinador import ProcesamientoFoto


_LIMITE_CSV = Lock()


def _lectura(datos, *, archivo, metodo, grados, recorte, limites, detecciones, clase_yolo, marco):
    orientaciones = datos.get("orientaciones") or ()
    if orientaciones:
        for lectura in orientaciones:
            yield from _lectura(lectura, archivo=archivo, metodo=metodo, grados=int(lectura["grados"]),
                                recorte=recorte, limites=limites, detecciones=detecciones,
                                clase_yolo=clase_yolo, marco=marco)
        return
    for indice, region in enumerate(datos["regiones"]):
        texto = region["texto"]
        confianza = float(region["confianza"])
        puntos = tuple((float(x), float(y)) for x, y in region["puntos"])
        if not isinstance(texto, str) or not 0 <= confianza <= 1 or not all(
            isfinite(v) for punto in puntos for v in punto
        ):
            raise ValueError("Región OCR con texto, confianza o coordenadas inválidos.")
        if not texto.strip():
            continue
        objeto = None
        permite_union = not detecciones
        if puntos and detecciones:
            xs, ys = zip(*puntos)
            centro = sum(xs) / len(xs), sum(ys) / len(ys)
            objetos = [i for i, d in detecciones.items() if d.contains(*centro)]
            if len(objetos) == 1 and recorte in (None, objetos[0]):
                objeto = objetos[0]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            solapes = {i for i, d in detecciones.items()
                       if x1 < d.x2 and d.x1 < x2 and y1 < d.y2 and d.y1 < y2}
            # La foto completa puede mostrar objetos que quedaron fuera del detector.
            # En un recorte, el margen sin asignar no da contexto para unir fragmentos.
            if objeto is not None:
                permite_union = solapes == {objeto}
            elif recorte is None:
                permite_union = not solapes
        deteccion = detecciones.get(recorte if recorte is not None else objeto)
        contexto = detecciones[objeto].label if objeto is not None else clase_yolo
        yield Origen(archivo, metodo, indice, texto, confianza, puntos, grados, recorte, limites,
                     deteccion, objeto, contexto, permite_union, marco)


def adaptar_ocr(resultado: ResultadoOCR | ProcesamientoFoto | dict, *, archivo: str = "",
                clase_yolo: str = "", grados: int | None = None) -> tuple[Origen, ...]:
    """Acepta dataclasses nativas o su representación JSON, sin abrir la foto."""
    datos = asdict(resultado) if is_dataclass(resultado) else resultado
    if not isinstance(datos, dict):
        raise ValueError("Se esperaba un resultado OCR o un informe por foto.")
    informe = "original" in datos or ("recortes" in datos and "regiones" not in datos)
    original = datos.get("original") if informe else None
    resultado_recortes = datos.get("recortes") if informe else datos
    recortes = (resultado_recortes or {}).get("recortes", ())
    sobre_original = datos.get("coordenadas_originales", informe or bool(recortes))
    marco = "foto original" if sobre_original else "entrada OCR"
    detecciones = {i: Detection(**r["deteccion"]) for i, r in enumerate(recortes) if r.get("deteccion")}
    archivo = archivo or next((r["archivo"] for r in recortes if r.get("archivo")), "")
    regiones = []
    if original is None and not informe and not recortes:
        original = datos
    if original is not None:
        regiones.extend(_lectura(original, archivo=archivo, metodo="Original", grados=grados, recorte=None,
                                 limites=(), detecciones=detecciones if sobre_original else {},
                                 clase_yolo=clase_yolo, marco=marco))
    for i, recorte in enumerate(recortes):
        if recorte["resultado"] is not None:
            regiones.extend(_lectura(recorte["resultado"], archivo=recorte.get("archivo") or archivo,
                                     metodo="YOLO + OCR", grados=grados, recorte=i,
                                     limites=tuple(recorte["limites"]), detecciones=detecciones,
                                     clase_yolo=clase_yolo, marco=marco))
    return tuple(regiones)


def _filas(lector, tamano):
    while True:
        # El límite de campo de csv es global. Restituirlo antes de entregar cada foto.
        with _LIMITE_CSV:
            limite = csv.field_size_limit()
            try:
                csv.field_size_limit(max(limite, min(tamano, 2**31 - 1)))
                fila = next(lector, None)
            finally:
                csv.field_size_limit(limite)
        if fila is None:
            return
        yield fila


def cargar_ocr(ruta: Path) -> Iterator[tuple[Origen, ...]]:
    """Entrega una foto por vez. Las etiquetas de referencia nunca entran en el motor."""
    ruta = Path(ruta)
    if ruta.suffix.lower() == ".json":
        datos = json.loads(ruta.read_text(encoding="utf-8-sig"))
        nombre = datos.get("archivo", "") if isinstance(datos, dict) else ""
        regiones = adaptar_ocr(datos, archivo=nombre)
        yield tuple(r if r.archivo else replace(r, archivo=str(ruta)) for r in regiones)
        return
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo)
        if not {"archivo", "regiones_json"}.issubset(lector.fieldnames or ()):
            raise ValueError("Se esperaba un CSV exportado por el módulo OCR.")
        for fila in _filas(lector, ruta.stat().st_size):
            try:
                if fila.get("procesamiento_json"):
                    datos = json.loads(fila["procesamiento_json"])
                else:
                    datos = {"regiones": json.loads(fila["regiones_json"] or "[]"),
                             "orientaciones": json.loads(fila.get("orientaciones_json") or "[]")}
                grados = int(fila["grados"]) if fila.get("grados") else None
                regiones = adaptar_ocr(datos, archivo=fila["archivo"], grados=grados)
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Fila CSV terminada en la línea {lector.line_num}: {exc}") from exc
            yield regiones
