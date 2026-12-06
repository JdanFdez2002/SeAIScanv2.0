from dataclasses import dataclass

import numpy as np

from Compartido.ocr import RegionOCR, ResultadoOCR

ORIENTACIONES = (0, 90, 180, 270)


@dataclass(frozen=True)
class LecturaOrientada:
    grados: int
    regiones: tuple[RegionOCR, ...]
    segundos: float
    error: str = ""

    def resultado(self, dispositivo: str) -> ResultadoOCR:
        return ResultadoOCR(self.regiones, self.segundos, dispositivo)


@dataclass(frozen=True)
class ResultadoRotaciones(ResultadoOCR):
    orientaciones: tuple[LecturaOrientada, ...]

    @property
    def base(self) -> ResultadoOCR:
        return self.orientaciones[0].resultado(self.dispositivo)


def girar(pixels, grados):
    return np.ascontiguousarray(np.rot90(pixels, -grados // 90)) if grados else pixels


def coordenadas_originales(regiones, grados, forma, forma_original):
    alto, ancho = forma[:2]
    escala_x = forma_original[1] / ancho
    escala_y = forma_original[0] / alto

    def invertir(x, y):
        if grados == 90:
            x, y = y, alto - 1 - x
        elif grados == 180:
            x, y = ancho - 1 - x, alto - 1 - y
        elif grados == 270:
            x, y = ancho - 1 - y, x
        return (x + 0.5) * escala_x - 0.5, (y + 0.5) * escala_y - 0.5

    return tuple(RegionOCR(r.texto, r.confianza, tuple(invertir(x, y) for x, y in r.puntos))
                 for r in regiones)


def normalizar_caja(texto: str) -> str:
    # Evita que una sola letra se convierta en varias, como ß en SS.
    letras = []
    for letra in texto:
        plegada = letra.casefold()
        minuscula = letra.lower()
        letras.append(plegada if len(plegada) == 1 else minuscula if len(minuscula) == 1 else letra)
    return "".join(letras)


def combinar(orientaciones):
    return combinar_regiones(o.regiones for o in orientaciones)


def combinar_regiones(grupos):
    por_texto = {}
    combinadas = []
    for indice, regiones in enumerate(grupos):
        for region in regiones:
            texto = "".join(normalizar_caja(region.texto).split())
            xs, ys = zip(*region.puntos)
            caja = min(xs), min(ys), max(xs), max(ys)
            anteriores = por_texto.setdefault(texto, [])
            if any(otro != indice and solapan(caja, anterior) for otro, anterior in anteriores):
                continue
            anteriores.append((indice, caja))
            combinadas.append(region)
    return tuple(combinadas)


def solapan(a, b):
    x1, y1, x2, y2 = a
    u1, v1, u2, v2 = b
    interseccion = max(0, min(x2, u2) - max(x1, u1)) * max(0, min(y2, v2) - max(y1, v1))
    area_menor = min((x2 - x1) * (y2 - y1), (u2 - u1) * (v2 - v1))
    return interseccion > 0 and interseccion >= 0.5 * area_menor
