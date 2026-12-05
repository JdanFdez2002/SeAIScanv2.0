from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from Compartido.captura import CaptureResult, Photo, PreparedImage


type ImagenOCR = Path | str | NDArray[np.uint8] | Photo | PreparedImage


@dataclass(frozen=True)
class RegionOCR:
    texto: str
    confianza: float
    puntos: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class ResultadoOCR:
    regiones: tuple[RegionOCR, ...]
    segundos: float
    dispositivo: str

    @property
    def texto(self) -> str:
        return "\n".join(region.texto for region in self.regiones)


class MotorOCR(Protocol):
    def procesar(self, imagen: ImagenOCR) -> ResultadoOCR: ...

    def procesar_coleccion(self, imagenes: Iterable[ImagenOCR] | CaptureResult) -> Iterator[ResultadoOCR]: ...
