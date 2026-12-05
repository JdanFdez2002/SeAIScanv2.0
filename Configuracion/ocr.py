import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

ARCHIVO = Path(__file__).with_name("local.ocr.json")


@dataclass(frozen=True)
class ConfigOCR:
    dispositivo: str = "automática"
    reconocimiento: float = 0.5
    deteccion: float = 0.5

    def __post_init__(self):
        if self.dispositivo not in ("automática", "CUDA", "CPU"):
            raise ValueError("Dispositivo desconocido")
        if not all(0 <= valor <= 1 for valor in (self.reconocimiento, self.deteccion)):
            raise ValueError("Los umbrales deben estar entre 0 y 1")


def cargar() -> ConfigOCR:
    try:
        return ConfigOCR(**json.loads(ARCHIVO.read_text(encoding="utf8")))
    except FileNotFoundError:
        return ConfigOCR()


def guardar(config: ConfigOCR):
    with NamedTemporaryFile(dir=ARCHIVO.parent, prefix="local.ocr.", delete=False) as f:
        temporal = Path(f.name)
        f.write(json.dumps(asdict(config), ensure_ascii=False).encode())
    try:
        temporal.replace(ARCHIVO)
    finally:
        temporal.unlink(missing_ok=True)
