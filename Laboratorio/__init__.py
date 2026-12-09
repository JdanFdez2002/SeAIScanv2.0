"""API independiente de evaluación de terreno."""
from Compartido.laboratorio import AccionCampo, EntradaEvaluacion, EstadoReferencia, Fuente, PlanCaptura
from Compartido.estadisticas import FiltrosEstadisticos, ResultadoEstadistico
from Laboratorio.estadisticas import MotorEstadistico

__all__ = ["MotorLaboratorio", "MotorEstadistico", "FiltrosEstadisticos", "ResultadoEstadistico",
           "AccionCampo", "EntradaEvaluacion", "EstadoReferencia", "Fuente", "PlanCaptura"]


def __getattr__(nombre):
    if nombre == "MotorLaboratorio":
        from Laboratorio.motor import MotorLaboratorio
        return MotorLaboratorio
    raise AttributeError(nombre)
