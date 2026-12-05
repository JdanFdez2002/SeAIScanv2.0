import json
from dataclasses import asdict, dataclass, fields
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile

from Compartido.camara import CHANNELS, CameraConnection, DecoderPreference


SETTINGS_PATH = Path(__file__).resolve().with_name("local.camara.json")


@dataclass(frozen=True, slots=True)
class CameraSettings:
    host: str = "192.168.1.50"
    http_port: int = 80
    rtsp_port: int = 554
    username: str = "admin"
    channel: int = 101
    speed: int = 35
    decoder: DecoderPreference = DecoderPreference.AUTO
    photo_directory: str = ""
    capture_channel: int | None = CHANNELS[0]

    def __post_init__(self) -> None:
        try:
            address = ip_address(self.host.strip())
            if getattr(address, "scope_id", None):
                raise ValueError
            address = getattr(address, "ipv4_mapped", None) or address
        except (AttributeError, ValueError):
            raise ValueError("Ingresa una dirección IP válida.") from None
        if any(type(port) is not int or not 1 <= port <= 65535
               for port in (self.http_port, self.rtsp_port)):
            raise ValueError("Los puertos deben estar entre 1 y 65535.")
        if not isinstance(self.username, str) or not self.username.strip():
            raise ValueError("Ingresa el usuario de la cámara.")
        if type(self.channel) is not int or self.channel not in CHANNELS:
            raise ValueError("Selecciona el canal 101, 102 o 103.")
        if self.capture_channel is not None and (
            type(self.capture_channel) is not int or self.capture_channel not in CHANNELS
        ):
            raise ValueError("Selecciona el canal actual, 101, 102 o 103 para la captura.")
        if not isinstance(self.photo_directory, str) or (
            self.photo_directory and ("\0" in self.photo_directory or not Path(self.photo_directory).is_absolute())
        ):
            raise ValueError("La carpeta de fotografías debe tener una ruta absoluta.")
        if type(self.speed) is not int or not 1 <= self.speed <= 100:
            raise ValueError("La velocidad debe estar entre 1 y 100.")
        object.__setattr__(self, "host", str(address))
        object.__setattr__(self, "username", self.username.strip())
        object.__setattr__(self, "decoder", DecoderPreference(self.decoder))

    def connection(self, password: str) -> CameraConnection:
        if not password:
            raise ValueError("Ingresa la contraseña de la cámara.")
        return CameraConnection(self.host, self.http_port, self.rtsp_port, self.username, password)


def load_camera_settings() -> CameraSettings:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return CameraSettings()
    if not isinstance(data, dict):
        raise ValueError("La configuración de Cámara debe ser un objeto JSON.")
    return CameraSettings(**{field.name: data[field.name] for field in fields(CameraSettings)
                             if field.name in data})


def save_camera_settings(settings: CameraSettings) -> None:
    contents = json.dumps(asdict(settings), ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=SETTINGS_PATH.parent,
                                prefix="local.camara.", delete=False) as file:
            temporary = Path(file.name)
            file.write(contents)
        temporary.replace(SETTINGS_PATH)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
