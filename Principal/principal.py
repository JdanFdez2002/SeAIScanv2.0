"""Punto de entrada desde la raíz, también para instalaciones editables anteriores."""
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parents[1])
    os.execv(sys.executable, [sys.executable, "-m", "Principal.aplicacion", *sys.argv[1:]])
