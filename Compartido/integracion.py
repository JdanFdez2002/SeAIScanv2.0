"""Contratos de adquisición, trazabilidad y verificación de objetivos."""
from dataclasses import dataclass, field

from Compartido.identificadores import Candidato, Clase
from Compartido.laboratorio import PlanCaptura


@dataclass(frozen=True)
class ContextoIntento:
    jornada_id: str
    objetivo_id: str
    inspeccion_id: int | None = None
    asociar_activa: bool = True
    tipo_previsto: Clase = Clase.DESCONOCIDO
    evaluacion: PlanCaptura | None = None

    def __post_init__(self):
        if not self.jornada_id.strip() or not self.objetivo_id.strip():
            raise ValueError("Indique la jornada y el objetivo.")
        object.__setattr__(self, "tipo_previsto", Clase(self.tipo_previsto))


@dataclass(frozen=True)
class ReferenciaVerificada:
    jornada_id: str
    objetivo_id: str
    codigos: tuple[str, ...]
    operador: str

    def __post_init__(self):
        if not all(v.strip() for v in (self.jornada_id, self.objetivo_id, self.operador)):
            raise ValueError("Indique la jornada, el objetivo y el operador.")
        if not isinstance(self.codigos, tuple) or not all(c.strip() for c in self.codigos):
            raise ValueError("Se requiere una tupla de códigos verificados.")


@dataclass(frozen=True)
class Incidencia:
    etapa: str
    motivo: str
    recorte: int | None = None


@dataclass
class TrazaIntento:
    configuracion: dict
    versiones: dict = field(default_factory=dict)
    segundos: dict[str, float] = field(default_factory=dict)
    procesamiento: dict | None = None
    candidatos: tuple[Candidato, ...] = ()
    incidencias: list[Incidencia] = field(default_factory=list)


@dataclass(frozen=True)
class ResultadoIntento:
    intento_id: str
    inspeccion_id: int | None
    numero: int | None
    lecturas: tuple[int, ...]
    pendientes: tuple[int, ...]
    traza: TrazaIntento
