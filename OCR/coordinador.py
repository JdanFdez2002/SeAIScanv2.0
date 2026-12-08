"""Integración síncrona de fotografías locales, sin dependencias de interfaz."""
from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from Compartido.ocr import ResultadoOCR
from Compartido.seguimiento import Detection
from OCR.imagenes import AjustesImagen, leer
from OCR.rotaciones import combinar_regiones, coordenadas_originales

if TYPE_CHECKING:
    from Captura.motor import CaptureEngine
    from Configuracion.captura import CaptureSettings
    from Configuracion.seguimiento import TrackingSettings
    from OCR.motor import MotorRapidOCR
    from Seguimiento.detector import Detector


ORIGINAL, RECORTES, COMPARATIVO = "Original", "YOLO + OCR", "Comparativo"
METODOS = (ORIGINAL, RECORTES, COMPARATIVO)


@dataclass(frozen=True)
class LecturaRecorte:
    archivo: str
    limites: tuple[int, int, int, int]
    deteccion: Detection | None
    resultado: ResultadoOCR | None
    error: str = ""
    segundos: float | None = None


@dataclass(frozen=True)
class ResultadoRecortes(ResultadoOCR):
    recortes: tuple[LecturaRecorte, ...]


@dataclass(frozen=True)
class ProcesamientoFoto:
    original: ResultadoOCR | None = None
    recortes: ResultadoRecortes | None = None
    error_original: str = ""
    error_recortes: str = ""
    segundos_deteccion: float | None = None
    dispositivo_yolo: str = ""
    segundos_total: float | None = None
    respaldo: bool = False
    coordenadas_originales: bool = True
    segundos_ocr: float | None = None
    dispositivo_yolo_solicitado: str = ""
    fp16_yolo_solicitado: bool | None = None
    segundos_captura: float | None = None
    detecciones_originales: tuple[Detection, ...] = ()
    resolucion: tuple[int, int] | None = None
    canales: int | None = None


def trasladar(regiones, izquierda, arriba):
    if not izquierda and not arriba:
        return regiones
    return tuple(replace(r, puntos=tuple((x + izquierda, y + arriba) for x, y in r.puntos))
                 for r in regiones)


class _MedidorDeteccion:
    def __init__(self, detector):
        self.detector = detector
        self.segundos = None
        self.detecciones = ()

    def detect_photo(self, pixels, *, confidence, inference_size):
        inicio = perf_counter()
        self.detecciones = ()
        try:
            self.detecciones, dispositivo = self.detector.detect_photo(
                pixels, confidence=confidence, inference_size=inference_size)
            return self.detecciones, dispositivo
        finally:
            self.segundos = perf_counter() - inicio


class CoordinadorOCR:
    """Reutiliza OCR y, si se aporta, el motor de Captura de la sesión."""

    def __init__(self, motor: "MotorRapidOCR", captura: "CaptureEngine | None" = None, *,
                 detector: "Detector | None" = None, preferencias_yolo: "TrackingSettings | None" = None):
        self.motor = motor
        self.captura = captura
        self._medidor = None
        self._preferencias_yolo = preferencias_yolo
        self._detector_propio = None
        if detector is not None:
            if captura is not None:
                raise ValueError("Indique un solo motor de Captura o detector de la sesión.")
            self._usar_detector(detector)

    def _usar_detector(self, detector):
        from Captura.motor import CaptureEngine

        self._medidor = _MedidorDeteccion(detector)
        self.captura = CaptureEngine(self._medidor)

    def _abrir_captura(self):
        if self.captura is None:
            from Configuracion.seguimiento import load_tracking_settings
            from Seguimiento.detector import Detector

            preferencias = load_tracking_settings()
            detector = Detector()
            try:
                detector.configure(preferencias)
                self._usar_detector(detector)
            except Exception:
                detector.close()
                raise
            self._detector_propio = detector
            self._preferencias_yolo = preferencias
        return self.captura

    def cerrar(self):
        if self._detector_propio is not None:
            self._detector_propio.close()
            self._detector_propio = None
            self._medidor = None
            self.captura = None
            self._preferencias_yolo = None

    def _leer(self, pixels, ajustes, automatica, izquierda=0, arriba=0):
        if automatica:
            preparada = replace(ajustes, grados=0).aplicar(pixels)
            resultado = self.motor.procesar_rotaciones(preparada, forma_original=pixels.shape)
            orientaciones = tuple(replace(o, regiones=trasladar(o.regiones, izquierda, arriba))
                                  for o in resultado.orientaciones)
            return replace(resultado, regiones=trasladar(resultado.regiones, izquierda, arriba),
                           orientaciones=orientaciones)

        preparada = ajustes.aplicar(pixels)
        resultado = self.motor.procesar(preparada)
        forma = preparada.shape[:2]
        if ajustes.grados in (90, 270):
            forma = forma[::-1]
        regiones = coordenadas_originales(resultado.regiones, ajustes.grados, forma, pixels.shape)
        return replace(resultado, regiones=trasladar(regiones, izquierda, arriba))

    def procesar(self, ruta: str | Path, metodo: str, ajustes: AjustesImagen, *,
                 automatica: bool = False, captura: "CaptureSettings | None" = None) -> ProcesamientoFoto:
        if metodo not in METODOS:
            raise ValueError(f"Método OCR desconocido: {metodo}")
        return self._procesar(ruta, ajustes, automatica, captura, leer_original=metodo != RECORTES,
                              detectar=metodo != ORIGINAL, respaldo_como_recorte=True)

    def procesar_integrado(self, ruta: str | Path, ajustes: AjustesImagen, *,
                           automatica: bool = False,
                           captura: "CaptureSettings | None" = None) -> ProcesamientoFoto:
        """Lee la foto completa y los recortes con detección en un solo informe."""
        return self._procesar(ruta, ajustes, automatica, captura, leer_original=True,
                              detectar=True, respaldo_como_recorte=False)

    def _procesar(self, ruta, ajustes, automatica, captura, *, leer_original, detectar, respaldo_como_recorte):
        inicio = perf_counter()
        original = None
        resultado_recortes = None
        error_original = error_recortes = dispositivo = ""
        deteccion = segundos_captura = None
        detecciones_originales = ()
        respaldo = False
        segundos_ocr = 0.0
        foto = lote = None
        pixels = None
        if detectar:
            try:
                from Captura.motor import load_photo
                from Configuracion.captura import load_capture_settings

                foto = load_photo(ruta)
                motor_captura = self._abrir_captura()
                configuracion = captura or load_capture_settings()
                if self._medidor is not None:
                    self._medidor.segundos = None
                    self._medidor.detecciones = ()
                inicio_captura = perf_counter()
                try:
                    lote = motor_captura.detect(foto, configuracion)
                finally:
                    segundos_captura = perf_counter() - inicio_captura
                    if self._medidor is not None:
                        deteccion = self._medidor.segundos
                        detecciones_originales = self._medidor.detecciones
                dispositivo = lote.device
                respaldo = not lote.detections
            except Exception as exc:
                lote = None
                error_recortes = str(exc) or type(exc).__name__
                respaldo = leer_original and not respaldo_como_recorte

        if leer_original:
            try:
                pixels = foto.pixels if foto is not None else leer(ruta)
                original = self._leer(pixels, ajustes, automatica)
                segundos_ocr += original.segundos
            except Exception as exc:
                error_original = str(exc) or type(exc).__name__

        if lote is not None and (lote.detections or respaldo_como_recorte):
            recortes = []
            lectura_completa = original
            segundos_recortes = 0.0
            for imagen in lote.prepared_images:
                inicio_recorte = perf_counter()
                izquierda, arriba, derecha, abajo = imagen.crop_bounds
                lectura = None
                error = ""
                try:
                    if imagen.pixels is foto.pixels and (lectura_completa is not None or
                                                         not respaldo_como_recorte):
                        lectura = lectura_completa
                        error = error_original if lectura is None else ""
                    else:
                        lectura = self._leer(imagen.pixels, ajustes, automatica, izquierda, arriba)
                        segundos_recortes += lectura.segundos
                        if imagen.pixels is foto.pixels:
                            lectura_completa = lectura
                except Exception as exc:
                    error = str(exc) or type(exc).__name__
                recortes.append(LecturaRecorte(str(foto.source_path or ruta),
                                               (izquierda, arriba, derecha, abajo),
                                               imagen.detection, lectura, error, perf_counter() - inicio_recorte))
            validos = [r.resultado for r in recortes if r.resultado is not None]
            if not validos:
                error_recortes = " · ".join(f"Recorte {i}: {r.error}" for i, r in enumerate(recortes, 1))
            segundos_ocr += segundos_recortes
            resultado_recortes = ResultadoRecortes(combinar_regiones(r.regiones for r in validos),
                                                  sum(r.segundos for r in validos) if respaldo_como_recorte
                                                  else segundos_recortes,
                                                  validos[0].dispositivo if validos else "",
                                                  tuple(recortes))
        preferencias = self._preferencias_yolo if detectar else None
        if foto is not None:
            pixels = foto.pixels
        return ProcesamientoFoto(original=original, recortes=resultado_recortes, error_original=error_original,
                                 error_recortes=error_recortes, segundos_deteccion=deteccion,
                                 dispositivo_yolo=dispositivo, segundos_total=perf_counter() - inicio,
                                 respaldo=respaldo, segundos_ocr=segundos_ocr, segundos_captura=segundos_captura,
                                 dispositivo_yolo_solicitado=preferencias.device if preferencias else "",
                                 fp16_yolo_solicitado=preferencias.fp16 if preferencias else None,
                                 detecciones_originales=detecciones_originales,
                                 resolucion=(pixels.shape[1], pixels.shape[0]) if pixels is not None else None,
                                 canales=pixels.shape[2] if pixels is not None else None)
