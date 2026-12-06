from collections.abc import Iterable, Iterator
from pathlib import Path
from threading import Lock
from time import perf_counter

from Compartido.captura import CaptureResult
from Compartido.ocr import ImagenOCR, RegionOCR, ResultadoOCR
from Configuracion.ocr import ConfigOCR, cargar
from OCR.descargar_modelos import DIRECTORIO
from OCR.imagenes import leer
from OCR.rotaciones import (
    ORIENTACIONES, LecturaOrientada, ResultadoRotaciones, combinar, coordenadas_originales, girar,
)


class MotorRapidOCR:
    """Una sesión por dispositivo. La primera llamada carga los pesos locales."""

    def __init__(self, config: ConfigOCR | None = None, modelos: Path = DIRECTORIO):
        self._config = config or cargar()
        self.modelos = Path(modelos)
        self._sesion = None
        self._lock = Lock()

    def configurar(self, config: ConfigOCR):
        with self._lock:
            if config.dispositivo != self._config.dispositivo:
                self._sesion = None
            self._config = config

    def _abrir(self):
        import torch
        from rapidocr import EngineType, ModelType, OCRVersion, RapidOCR

        cuda = self._config.dispositivo != "CPU" and torch.cuda.is_available()
        if self._config.dispositivo == "CUDA" and not cuda:
            raise RuntimeError("CUDA solicitada pero no disponible en PyTorch.")
        diccionario = self.modelos / "ppocrv6_dict.txt"
        params = {"Global.use_cls": False, "Global.model_root_dir": str(self.modelos),
                  "EngineConfig.torch.use_cuda": cuda, "Rec.rec_keys_path": str(diccionario)}
        recursos = [diccionario]
        for modulo in ("Det", "Rec"):
            ruta = self.modelos / f"PP-OCRv6_{modulo.lower()}_medium.pth"
            recursos.append(ruta)
            params.update({f"{modulo}.engine_type": EngineType.TORCH,
                           f"{modulo}.ocr_version": OCRVersion.PPOCRV6,
                           f"{modulo}.model_type": ModelType.MEDIUM,
                           f"{modulo}.model_path": str(ruta)})
        for recurso in recursos:
            if not recurso.is_file():
                raise FileNotFoundError(f"Falta el recurso local {recurso}")
        return RapidOCR(params=params)

    def procesar(self, imagen: ImagenOCR) -> ResultadoOCR:
        pixels = leer(imagen)
        with self._lock:
            return self._reconocer(pixels)

    def _reconocer(self, pixels) -> ResultadoOCR:
        inicio = perf_counter()
        if self._sesion is None:
            self._sesion = self._abrir()
        salida = self._sesion(pixels, text_score=self._config.reconocimiento,
                              box_thresh=self._config.deteccion)
        regiones = ()
        if getattr(salida, "txts", None):
            regiones = tuple(RegionOCR(txt, float(score), tuple((float(x), float(y)) for x, y in box))
                             for txt, score, box in zip(salida.txts, salida.scores, salida.boxes, strict=True))
        dispositivo = str(self._sesion.text_det.session.device)
        return ResultadoOCR(regiones, perf_counter() - inicio, dispositivo)

    def procesar_rotaciones(self, imagen: ImagenOCR, *, forma_original=None) -> ResultadoRotaciones:
        pixels = leer(imagen)
        forma_original = pixels.shape if forma_original is None else forma_original
        lecturas = []
        with self._lock:
            inicio = perf_counter()
            dispositivo = None
            for grados in ORIENTACIONES:
                inicio_pase = perf_counter()
                try:
                    resultado = self._reconocer(girar(pixels, grados))
                except Exception as exc:
                    error = str(exc) or type(exc).__name__
                    if self._sesion is None:
                        raise
                    lecturas.append(LecturaOrientada(grados, (), perf_counter() - inicio_pase, error))
                    continue
                dispositivo = resultado.dispositivo
                regiones = coordenadas_originales(resultado.regiones, grados, pixels.shape, forma_original)
                lecturas.append(LecturaOrientada(grados, regiones, resultado.segundos))
            if dispositivo is None:
                raise RuntimeError(" · ".join(f"{o.grados}°: {o.error}" for o in lecturas))
            orientaciones = tuple(lecturas)
            regiones = combinar(orientaciones)
            return ResultadoRotaciones(regiones, perf_counter() - inicio, dispositivo, orientaciones)

    def procesar_coleccion(self, imagenes: Iterable[ImagenOCR] | CaptureResult) -> Iterator[ResultadoOCR]:
        if isinstance(imagenes, CaptureResult):
            imagenes = imagenes.prepared_images
        for imagen in imagenes:
            yield self.procesar(imagen)
