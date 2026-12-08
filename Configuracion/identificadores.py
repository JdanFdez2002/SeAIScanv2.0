import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

ARCHIVO = Path(__file__).with_name("local.identificadores.json")
PATRONES_PRECINTOS = (r"ML-?CL[0-9]{7}", r"HLK[0-9]{7}")
PATRONES_PRECINTOS_POSIBLES = (r"[A-Z][0-9]{7}", r"[0-9]{7}")
PATRONES_PATENTES = ("[A-Z]{2}[0-9]{4}", "[A-Z]{4}[0-9]{2}", "[A-Z]{5}[0-9]")


@dataclass(frozen=True)
class ConfigIdentificadores:
    precintos: tuple[str, ...] = PATRONES_PRECINTOS
    patentes: tuple[str, ...] = PATRONES_PATENTES
    precintos_posibles: tuple[str, ...] = PATRONES_PRECINTOS_POSIBLES

    def __post_init__(self):
        for campo in ("precintos", "patentes", "precintos_posibles"):
            patrones = getattr(self, campo)
            if not isinstance(patrones, (tuple, list)):
                raise ValueError(f"Se requiere una lista de patrones de {campo}.")
            for patron in patrones:
                if not isinstance(patron, str) or not patron.strip():
                    raise ValueError(f"Patrón vacío o inválido en {campo}.")
                try:
                    re.compile(patron, re.ASCII)
                except (re.error, OverflowError) as exc:
                    raise ValueError(f"Patrón de {campo} «{patron}»: {exc}") from exc
            object.__setattr__(self, campo, tuple(patrones))


def cargar() -> ConfigIdentificadores:
    try:
        return ConfigIdentificadores(**json.loads(ARCHIVO.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return ConfigIdentificadores()


def guardar(config: ConfigIdentificadores) -> None:
    with NamedTemporaryFile(dir=ARCHIVO.parent, delete=False) as archivo:
        temporal = Path(archivo.name)
    try:
        temporal.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2), encoding="utf-8")
        temporal.replace(ARCHIVO)
    finally:
        temporal.unlink(missing_ok=True)
