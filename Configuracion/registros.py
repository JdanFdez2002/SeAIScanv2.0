"""Carpeta de datos compartida por todos los consumidores de Registros."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

RAIZ = Path(__file__).resolve().parents[1]
ARCHIVO = Path(__file__).with_name("local.registros.json")


def cargar() -> Path:
    try:
        valor = json.loads(ARCHIVO.read_text(encoding="utf-8"))["carpeta"]
    except FileNotFoundError:
        valor = "Datos/Registros"
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError("La carpeta de Registros debe ser una ruta.")
    return (RAIZ / valor).resolve()


def guardar(carpeta: Path) -> None:
    ruta = Path(carpeta).resolve()
    valor = ruta.relative_to(RAIZ) if ruta.is_relative_to(RAIZ) else ruta
    with NamedTemporaryFile(dir=ARCHIVO.parent, delete=False) as f:
        temporal = Path(f.name)
    try:
        temporal.write_text(json.dumps({"carpeta": valor.as_posix()}, ensure_ascii=False), encoding="utf-8")
        temporal.replace(ARCHIVO)
    finally:
        temporal.unlink(missing_ok=True)
