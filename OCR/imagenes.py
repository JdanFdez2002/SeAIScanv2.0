from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from Compartido.captura import Photo, PreparedImage
from Compartido.ocr import ImagenOCR


def leer(imagen: ImagenOCR) -> np.ndarray:
    if isinstance(imagen, (str, Path)):
        datos = np.fromfile(imagen, dtype=np.uint8)
        pixels = cv2.imdecode(datos, cv2.IMREAD_COLOR) if datos.size else None
    elif isinstance(imagen, (Photo, PreparedImage)):
        pixels = imagen.pixels
    else:
        pixels = imagen
    if (not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8 or
            pixels.ndim != 3 or pixels.shape[2] != 3 or not pixels.size):
        raise ValueError("Se requiere una imagen BGR uint8 válida.")
    return pixels


@dataclass(frozen=True)
class AjustesImagen:
    grados: int = 0
    gris: bool = False
    contraste: float = 1.0
    nitidez: float = 0.0
    escala: float = 1.0
    binaria: bool = False

    def aplicar(self, pixels: np.ndarray) -> np.ndarray:
        giros = (self.grados // 90) % 4
        if giros:
            pixels = np.ascontiguousarray(np.rot90(pixels, -giros))
        if self.escala != 1:
            h, w = pixels.shape[:2]
            pixels = cv2.resize(pixels, (max(1, round(w*self.escala)), max(1, round(h*self.escala))),
                                interpolation=cv2.INTER_CUBIC if self.escala > 1 else cv2.INTER_AREA)
        if self.gris or self.binaria:
            pixels = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
        if self.contraste != 1:
            pixels = cv2.addWeighted(pixels, self.contraste, pixels, 0, 128*(1-self.contraste))
        if self.nitidez:
            suave = cv2.GaussianBlur(pixels, (0, 0), 1)
            pixels = cv2.addWeighted(pixels, 1+self.nitidez, suave, -self.nitidez, 0)
        if self.binaria:
            _, pixels = cv2.threshold(pixels, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        return cv2.cvtColor(pixels, cv2.COLOR_GRAY2BGR) if pixels.ndim == 2 else pixels
