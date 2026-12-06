"""Resultados inmutables compartidos por Identificadores y sus consumidores."""
from dataclasses import dataclass
from enum import StrEnum

from Compartido.seguimiento import Detection


class Clase(StrEnum):
    PRECINTO = "Precinto"
    CONTENEDOR = "Contenedor"
    PATENTE = "Patente"
    ADICIONAL = "Texto adicional"
    DESCONOCIDO = "Desconocido"


class Validacion(StrEnum):
    VERIFICADO = "Dígito verificador correcto"
    FORMATO = "Coincidencia de formato"
    INCOMPLETO = "Incompleto"
    INCORRECTO = "Incorrecto"
    REVISION = "Revisión"
    INFORMATIVO = "Informativo"


@dataclass(frozen=True)
class Origen:
    archivo: str
    metodo: str
    indice_region: int
    texto: str
    confianza: float | None = None
    puntos: tuple[tuple[float, float], ...] = ()
    grados: int | None = None
    recorte: int | None = None
    limites: tuple[int, ...] = ()
    deteccion: Detection | None = None
    objeto: int | None = None
    clase_yolo: str = ""
    permite_union: bool = True
    marco: str = "entrada OCR"


@dataclass(frozen=True)
class Evidencia:
    texto_original: str
    regiones: tuple[Origen, ...]
    reconstruccion: str = ""
    tramo: tuple[int, int] | None = None


@dataclass(frozen=True)
class RevisionManual:
    texto: str
    clase: Clase
    motivo: str


@dataclass(frozen=True)
class Candidato:
    texto_normalizado: str
    clase: Clase
    validacion: Validacion
    motivo: str
    confianza_ocr: float | None
    evidencias: tuple[Evidencia, ...]
    sugerencias: tuple[str, ...] = ()
    revision: RevisionManual | None = None

    @property
    def texto_original(self) -> str:
        return self.evidencias[0].texto_original
