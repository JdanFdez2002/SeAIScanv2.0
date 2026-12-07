"""API pública de Registros. Importable sin Qt ni motores de inferencia."""
from Compartido.registros import FiltrosRegistros
from Registros.motor import MotorRegistros

__all__ = ["FiltrosRegistros", "MotorRegistros"]
