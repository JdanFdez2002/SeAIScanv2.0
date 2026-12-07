"""API de integración compartida por las aplicaciones de SeAIScan."""
from Compartido.integracion import ContextoIntento, ReferenciaVerificada, ResultadoIntento
from Coordinador.motor import CoordinadorGeneral, OpcionesReconocimiento

__all__ = ["CoordinadorGeneral", "OpcionesReconocimiento", "ContextoIntento",
           "ReferenciaVerificada", "ResultadoIntento"]
