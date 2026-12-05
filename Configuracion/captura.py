import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from tempfile import NamedTemporaryFile

from Configuracion.seguimiento import INFERENCE_SIZES


SETTINGS_PATH = Path(__file__).resolve().with_name("local.captura.json")
MARGIN_RANGE = (0, 100)


@dataclass(frozen=True, slots=True)
class CaptureSettings:
    confidence: int = 14
    inference_size: int = 1280
    margin: int = 10

    def __post_init__(self) -> None:
        if type(self.confidence) is not int or not 1 <= self.confidence <= 100:
            raise ValueError("La confianza debe estar entre 1 y 100 %.")
        if type(self.inference_size) is not int or self.inference_size not in INFERENCE_SIZES:
            raise ValueError("Tamaño de inferencia no disponible.")
        if type(self.margin) is not int or not MARGIN_RANGE[0] <= self.margin <= MARGIN_RANGE[1]:
            raise ValueError("El margen debe estar entre 0 y 100 % por lado.")


def load_capture_settings() -> CaptureSettings:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return CaptureSettings()
    if not isinstance(data, dict):
        raise ValueError("La configuración de Captura debe ser un objeto JSON.")
    return CaptureSettings(**{field.name: data[field.name] for field in fields(CaptureSettings)
                              if field.name in data})


def save_capture_settings(settings: CaptureSettings) -> None:
    contents = json.dumps(asdict(settings), ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=SETTINGS_PATH.parent,
                                prefix="local.captura.", delete=False) as file:
            temporary = Path(file.name)
            file.write(contents)
        temporary.replace(SETTINGS_PATH)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
