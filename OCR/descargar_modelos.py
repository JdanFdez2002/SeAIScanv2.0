"""Aprovisionamiento explícito de los recursos oficiales. Ejecutar con python -m OCR.descargar_modelos."""
from hashlib import file_digest
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests


DIRECTORIO = Path(__file__).resolve().parents[1] / "Modelos" / "OCR"
BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/"
RECURSOS = {
    "torch/PP-OCRv6/det/PP-OCRv6_det_medium.pth": "40c40ff2d432888f53697d73b37d8b280c65ad66696d6412834a90b40cebc81d",
    "torch/PP-OCRv6/rec/PP-OCRv6_rec_medium.pth": "c2a2a7aa73892e1efc90cccd2aecc7e670ce01610490bbef7626abb3a3df52aa",
    "paddle/PP-OCRv6/rec/PP-OCRv6_rec_medium/ppocrv6_dict.txt": "b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d",
}


def descargar():
    DIRECTORIO.mkdir(parents=True, exist_ok=True)
    for ruta, esperado in RECURSOS.items():
        destino = DIRECTORIO / Path(ruta).name
        if destino.exists():
            with destino.open("rb") as archivo:
                if file_digest(archivo, "sha256").hexdigest() == esperado:
                    continue
        with NamedTemporaryFile(dir=DIRECTORIO, delete=False) as archivo:
            temporal = Path(archivo.name)
        try:
            with requests.get(BASE + ruta, stream=True, timeout=(15, 90)) as respuesta:
                respuesta.raise_for_status()
                with temporal.open("wb") as archivo:
                    for bloque in respuesta.iter_content(1024 * 1024):
                        archivo.write(bloque)
            with temporal.open("rb") as archivo:
                if file_digest(archivo, "sha256").hexdigest() != esperado:
                    raise ValueError(f"SHA-256 incorrecto para {destino.name}")
            temporal.replace(destino)
            print(destino.name, flush=True)
        finally:
            temporal.unlink(missing_ok=True)


if __name__ == "__main__":
    descargar()
