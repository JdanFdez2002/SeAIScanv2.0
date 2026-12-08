"""Vecindad entre polígonos OCR de una misma pasada y un mismo objeto."""
import re
from collections import defaultdict
from itertools import combinations
from math import hypot

from Compartido.identificadores import Origen
from Identificadores.reglas import BASE, PREFIJO, compactar_iso


def caja(regiones):
    puntos = [p for region in regiones for p in region.puntos]
    if puntos:
        xs, ys = zip(*puntos)
        return min(xs), min(ys), max(xs), max(ys)
    return None


def misma_ubicacion(a, b):
    if not a or not b:
        return False
    izquierda, arriba = max(a[0], b[0]), max(a[1], b[1])
    derecha, abajo = min(a[2], b[2]), min(a[3], b[3])
    interseccion = max(0, derecha - izquierda) * max(0, abajo - arriba)
    area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return area > 0 and interseccion >= 0.6 * area


def _eje(region):
    if len(region.puntos) != 4:
        return None
    (x, y), (u, v) = region.puntos[:2]
    norma = hypot(u - x, v - y)
    if norma:
        return (u - x) / norma, (v - y) / norma
    return None


def _proyectar(region, eje):
    u, v = eje
    xs = [x * u + y * v for x, y in region.puntos]
    ys = [y * u - x * v for x, y in region.puntos]
    return min(xs), min(ys), max(xs), max(ys)


def _vecindad(a, b, eje, *, verificador=False):
    x1, y1, x2, y2 = _proyectar(a, eje)
    u1, v1, u2, v2 = _proyectar(b, eje)
    alto, otro_alto = y2 - y1, v2 - v1
    h = min(alto, otro_alto)
    if h <= 0 or max(alto, otro_alto) > (2.8 if verificador else 1.9) * h:
        return
    if verificador:
        h = alto  # El dígito enmarcado puede ser menor que el número de serie.
    dx, dy = (u1 + u2 - x1 - x2) / 2, (v1 + v2 - y1 - y2) / 2
    hueco = max(u1 - x2, x1 - u2)
    if abs(dy) <= 0.45 * h and -0.25 * h <= hueco <= 1.7 * h:
        yield "línea", dx > 0, (abs(dy) + max(0, hueco)) / h
    vertical = max(v1 - y2, y1 - v2)
    desfase = min(abs(x1 - u1), abs(x2 - u2), abs(dx))
    if desfase <= 0.75 * h and -0.1 * h <= vertical <= 0.85 * h:
        yield "columna", dy > 0, (max(0, vertical) + desfase) / h


def _unico(opciones):
    opciones = sorted(opciones, key=lambda opcion: opcion[0])
    if len(opciones) == 1 or (opciones and opciones[1][0] - opciones[0][0] > 0.35):
        return opciones[0][1]
    return None


def _cadenas(grupo):
    ejes = [_eje(r) for r in grupo]
    vecinos = defaultdict(list)
    for i, j in combinations(range(len(grupo)), 2):
        a, b = ejes[i], ejes[j]
        # La primera arista indica el sentido de lectura de RapidOCR en esa pasada.
        if a and b and a[0] * b[0] + a[1] * b[1] >= 0.94:
            for direccion, adelante, distancia in _vecindad(grupo[i], grupo[j], a):
                inicio, fin = (i, j) if adelante else (j, i)
                vecinos[direccion, inicio, True].append((distancia, fin))
                vecinos[direccion, fin, False].append((distancia, inicio))
    elegidos = {k: _unico(v) for k, v in vecinos.items()}
    for direccion in ("línea", "columna"):
        siguientes = {i: j for (d, i, adelante), j in elegidos.items() if d == direccion and adelante
                      and j is not None and elegidos.get((d, j, False)) == i}
        for inicio in sorted(siguientes.keys() - set(siguientes.values())):
            cadena = [inicio]
            while cadena[-1] in siguientes:
                cadena.append(siguientes[cadena[-1]])
            yield direccion, tuple(grupo[i] for i in cadena)


def _grupos(regiones):
    grupos = defaultdict(list)
    for r in regiones:
        if r.permite_union and len(r.puntos) == 4:
            grupos[r.archivo, r.metodo, r.recorte, r.objeto, r.grados, r.marco, r.clase_yolo].append(r)
    return grupos.values()


def cadenas(regiones: tuple[Origen, ...]):
    for grupo in _grupos(regiones):
        yield from _cadenas(grupo)


def _enlaces_iso(inicios, finales, *, verificador=False):
    ida, vuelta = defaultdict(list), defaultdict(list)
    ejes = {r: _eje(r) for r in (*inicios, *finales)}
    for inicio in inicios:
        a = ejes[inicio]
        if a is None:
            continue
        for fin in finales:
            b = ejes[fin]
            if b is None or abs(a[0] * b[0] + a[1] * b[1]) < 0.94:
                continue
            distancia = min((d for _, _, d in _vecindad(inicio, fin, a, verificador=verificador)), default=None)
            if distancia is not None:
                ida[inicio].append((distancia, fin))
                vuelta[fin].append((distancia, inicio))
    elegidos = {}
    for inicio, opciones in ida.items():
        fin = _unico(opciones)
        if fin is not None and _unico(vuelta[fin]) == inicio:
            elegidos[inicio] = fin
    return elegidos


def bloques_iso(regiones: tuple[Origen, ...]):
    """Une prefijo, serie y verificador en la misma pasada, incluso en filas distintas."""
    for grupo in _grupos(regiones):
        if grupo[0].clase_yolo.casefold().strip() in ("precinto", "patente"):
            continue
        textos = {r: compactar_iso(r.texto) for r in grupo}
        prefijos = [r for r, texto in textos.items() if re.fullmatch(PREFIJO, texto)]
        series = [r for r in grupo if re.fullmatch(r"[0-9]{6,7}", "".join(r.texto.split()))]
        bases = [r for r, texto in textos.items() if BASE.fullmatch(texto)]
        digitos = [r for r in grupo if re.fullmatch(r"[0-9]", r.texto.strip())]
        enlaces = _enlaces_iso(prefijos, series)
        anclajes = [*bases, *(r for r in enlaces.values() if len(textos[r]) == 6)]
        verificadores = _enlaces_iso(anclajes, digitos, verificador=True)
        for prefijo, serie in enlaces.items():
            yield prefijo, serie
            if serie in verificadores:
                yield prefijo, serie, verificadores[serie]
        for base in bases:
            if base in verificadores:
                yield base, verificadores[base]
