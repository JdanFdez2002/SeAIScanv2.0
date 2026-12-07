"""Parámetros públicos de consulta del historial."""
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FiltrosRegistros:
    codigo: str = ""
    desde: date | None = None
    hasta: date | None = None
    tipo: str | None = None
    confianza_min: float | None = None
    confianza_max: float | None = None
    validacion: str | None = None
    vinculada: bool | None = None
    estado: str | None = None
    sesion_id: int | None = None
    grupo_id: int | None = None
