"""API pública de identificación offline."""
from Compartido.identificadores import Candidato, Clase, Evidencia, Origen, RevisionManual, Validacion
from Configuracion.identificadores import ConfigIdentificadores
from Identificadores.adaptadores import adaptar_ocr, cargar_ocr
from Identificadores.motor import MotorIdentificadores, exportar_json, revisar
from Identificadores.reglas import digito_iso6346, normalizar_patente

__all__ = [
    "Candidato", "Clase", "ConfigIdentificadores", "Evidencia", "MotorIdentificadores",
    "Origen", "RevisionManual", "Validacion", "adaptar_ocr", "cargar_ocr",
    "digito_iso6346", "exportar_json", "normalizar_patente", "revisar",
]
