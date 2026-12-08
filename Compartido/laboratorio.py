"""Contratos de campo. Solo el plan de adquisición entra al coordinador."""
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite


class Fuente(StrEnum):
    CAMARA = "cámara"
    FOTO = "fotografía"
    VIDEO = "vídeo"


@dataclass(frozen=True)
class EntradaEvaluacion:
    fuente: Fuente
    origen: str
    fotograma: int | None = None
    segundos_video: float | None = None
    fps: float | None = None
    observacion_seguimiento: dict | None = None

    def __post_init__(self):
        object.__setattr__(self, "fuente", Fuente(self.fuente))
        if not self.origen.strip():
            raise ValueError("Indique el origen de la captura.")
        if self.fuente != Fuente.VIDEO and (self.fotograma is not None or self.segundos_video is not None):
            raise ValueError("El fotograma y la posición temporal corresponden a un vídeo.")
        if self.fotograma is not None and (type(self.fotograma) is not int or self.fotograma < 0):
            raise ValueError("El índice de fotograma debe ser un entero desde cero.")
        if self.segundos_video is not None and (not isfinite(self.segundos_video) or self.segundos_video < 0):
            raise ValueError("Posición temporal inválida.")
        if self.fps is not None and (not isfinite(self.fps) or self.fps <= 0):
            raise ValueError("FPS inválidos.")


@dataclass(frozen=True)
class PlanCaptura:
    entrada: EntradaEvaluacion
    objetivos: tuple[str, ...]
    disparo: str = "manual"
    operador: str | None = None

    def __post_init__(self):
        if self.disparo not in ("manual", "automático", "adicional manual"):
            raise ValueError("Modo de captura desconocido.")
        if self.disparo == "adicional manual" and not (self.operador and self.operador.strip()):
            raise ValueError("Identifique al operador del intento adicional.")
        if (not isinstance(self.objetivos, tuple) or not all(o.strip() for o in self.objetivos)
                or len(set(self.objetivos)) != len(self.objetivos)):
            raise ValueError("Indique cada objetivo físico una sola vez por captura.")


class EstadoReferencia(StrEnum):
    VERIFICADO = "verificado"
    NO_VERIFICADO = "no verificado"
    ILEGIBLE = "ilegible"


class AccionCampo(StrEnum):
    INCLUIR = "inclusión de resultado revisado"
    ASOCIAR = "asociación inicial"
    REASOCIAR = "reasociación de identificador"
    SUGERENCIA = "selección de sugerencia"
    CANDIDATO = "selección de candidato no sugerido"
    CORREGIR = "corrección parcial"
    CLASIFICAR = "cambio de clasificación"
    MANUAL = "ingreso manual completo"
    DESCARTAR = "descarte de candidato"
