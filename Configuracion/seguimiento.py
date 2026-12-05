import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from tempfile import NamedTemporaryFile


SETTINGS_PATH = Path(__file__).resolve().with_name("local.seguimiento.json")
INFERENCE_SIZES = (640, 928, 1280)
INFERENCE_DEVICES = ("auto", "cuda", "cpu")
PREDICTION_RANGE_MS = (0, 150)
FOCUS_SETTLE_RANGE_MS = (150, 2000)


@dataclass(frozen=True, slots=True)
class TrackingSettings:
    confidence: int = 14
    inference_size: int = 1280
    device: str = "auto"
    fp16: bool = True
    near_speed: int = 20
    far_speed: int = 60
    detection_enabled: bool = False
    regional_search: bool = True
    prediction_ms: int = 90
    focus_settle_ms: int = 450
    maximum_closeup: bool = True

    def __post_init__(self) -> None:
        if type(self.confidence) is not int or not 1 <= self.confidence <= 100:
            raise ValueError("La confianza debe estar entre 1 y 100 %.")
        if type(self.inference_size) is not int or self.inference_size not in INFERENCE_SIZES:
            raise ValueError("Tamaño de inferencia no disponible.")
        if self.device not in INFERENCE_DEVICES:
            raise ValueError("Dispositivo de inferencia no disponible.")
        if any(type(value) is not bool for value in
               (self.fp16, self.detection_enabled, self.regional_search, self.maximum_closeup)):
            raise ValueError("Las opciones de activación deben ser valores booleanos.")
        if (type(self.near_speed) is not int or type(self.far_speed) is not int
                or not 1 <= self.near_speed <= self.far_speed <= 100):
            raise ValueError("Las velocidades deben estar entre 1 y 100 %, de menor a mayor.")
        if (type(self.prediction_ms) is not int
                or not PREDICTION_RANGE_MS[0] <= self.prediction_ms <= PREDICTION_RANGE_MS[1]):
            raise ValueError("La anticipación debe estar entre 0 y 150 ms.")
        if (type(self.focus_settle_ms) is not int
                or not FOCUS_SETTLE_RANGE_MS[0] <= self.focus_settle_ms <= FOCUS_SETTLE_RANGE_MS[1]):
            raise ValueError("La espera de enfoque debe estar entre 150 y 2000 ms.")


def load_tracking_settings() -> TrackingSettings:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return TrackingSettings()
    if not isinstance(data, dict):
        raise ValueError("La configuración de Seguimiento debe ser un objeto JSON.")
    return TrackingSettings(**{field.name: data[field.name] for field in fields(TrackingSettings)
                               if field.name in data})


def save_tracking_settings(settings: TrackingSettings) -> None:
    contents = json.dumps(asdict(settings), ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=SETTINGS_PATH.parent,
                                prefix="local.seguimiento.", delete=False) as file:
            temporary = Path(file.name)
            file.write(contents)
        temporary.replace(SETTINGS_PATH)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
