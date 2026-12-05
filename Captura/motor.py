import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from math import ceil, floor, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from numpy.typing import NDArray

from Camara.rtsp import VideoStream
from Compartido.captura import CaptureResult, Photo, PreparedImage
from Compartido.seguimiento import Detection
from Configuracion.camara import CameraSettings
from Configuracion.captura import MARGIN_RANGE, CaptureSettings
from Seguimiento.detector import Detector


DUPLICATE_IOU = 0.90


def _duplicate(first: Detection, second: Detection) -> bool:
    if first.class_id != second.class_id:
        return False
    width = max(0, min(first.x2, second.x2) - max(first.x1, second.x1))
    height = max(0, min(first.y2, second.y2) - max(first.y1, second.y1))
    intersection = width * height
    first_area = (first.x2 - first.x1) * (first.y2 - first.y1)
    second_area = (second.x2 - second.x1) * (second.y2 - second.y1)
    return intersection >= DUPLICATE_IOU * (first_area + second_area - intersection)


def _unique_detections(photo: Photo, boxes: tuple[Detection, ...]) -> tuple[Detection, ...]:
    width, height = photo.resolution
    valid = [
        (index, box) for index, box in enumerate(boxes)
        if all(isfinite(value) for value in (box.x1, box.y1, box.x2, box.y2))
        and max(0, box.x1) < min(width, box.x2)
        and max(0, box.y1) < min(height, box.y2)
    ]
    kept: list[tuple[int, Detection]] = []
    for index, box in sorted(valid, key=lambda item: item[1].confidence, reverse=True):
        if not any(_duplicate(box, previous) for _, previous in kept):
            kept.append((index, box))
    return tuple(box for _, box in sorted(kept))


def _sharpness(pixels: NDArray[np.uint8]) -> float:
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


def _decode_photo(encoded: bytes, *, source_path: Path | None = None,
                  channel: int | None = None) -> Photo:
    acquired_at = datetime.now().astimezone()
    if not encoded:
        raise ValueError("La fotografía está vacía.")
    pixels = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None:
        raise ValueError("No se pudo decodificar la fotografía.")
    pixels.flags.writeable = False
    return Photo(acquired_at, pixels, encoded, _sharpness(pixels), source_path, channel)


def load_photo(path: str | Path) -> Photo:
    """Lee un archivo local y conserva tanto el archivo original como sus píxeles BGR."""
    source = Path(path).resolve()
    return _decode_photo(source.read_bytes(), source_path=source)


def capture_photo(stream: VideoStream, settings: CameraSettings) -> Photo:
    """Obtiene una foto del canal configurado mediante un flujo de Cámara existente."""
    channel = settings.capture_channel
    if channel is None:
        channel = stream.snapshot().channel
    return _decode_photo(stream.capture_photo(channel), channel=channel)


class CaptureEngine:
    """Procesa fotos con un detector aportado y administrado por la aplicación."""

    def __init__(self, detector: Detector, *,
                 processor: Callable[[NDArray[np.uint8]], NDArray[np.uint8]] | None = None) -> None:
        self._detector = detector
        self._processor = processor

    def detect(self, photo: Photo, settings: CaptureSettings) -> CaptureResult:
        """Ejecuta YOLO sobre la foto y prepara todos los objetivos únicos."""
        detections, device = self._detector.detect_photo(
            photo.pixels, confidence=settings.confidence, inference_size=settings.inference_size,
        )
        valid = _unique_detections(photo, detections)
        images = self._prepare_images(photo, valid, settings.margin)
        index = self._selection(valid, None)
        return CaptureResult(photo, valid, index, images, device, settings.margin)

    def prepare(self, result: CaptureResult, *, margin: int,
                target_index: int | None = None) -> CaptureResult:
        """Actualiza la selección de vista y aplica el margen a todos los recortes."""
        if type(margin) is not int or not MARGIN_RANGE[0] <= margin <= MARGIN_RANGE[1]:
            raise ValueError("El margen debe estar entre 0 y 100 % por lado.")
        index = self._selection(result.detections, target_index)
        images = result.prepared_images
        if margin != result.margin and result.detections:
            images = self._prepare_images(result.photo, result.detections, margin)
        return replace(result, selected_index=index, prepared_images=images, margin=margin)

    @staticmethod
    def _selection(detections: tuple[Detection, ...], index: int | None) -> int | None:
        if index is None:
            return max(range(len(detections)), key=lambda i: detections[i].confidence, default=None)
        if type(index) is not int or not 0 <= index < len(detections):
            raise ValueError("El objetivo seleccionado no existe.")
        return index

    def _prepare_images(self, photo: Photo, detections: tuple[Detection, ...],
                        margin: int) -> tuple[PreparedImage, ...]:
        if detections:
            return tuple(self._prepare_image(photo, box, margin) for box in detections)
        return (self._prepare_image(photo, None, margin),)

    def _prepare_image(self, photo: Photo, target: Detection | None, margin: int) -> PreparedImage:
        width, height = photo.resolution
        bounds = (0, 0, width, height)
        if target is not None:
            extra_x = (target.x2 - target.x1) * margin / 100
            extra_y = (target.y2 - target.y1) * margin / 100
            bounds = (
                max(0, floor(target.x1 - extra_x)), max(0, floor(target.y1 - extra_y)),
                min(width, ceil(target.x2 + extra_x)), min(height, ceil(target.y2 + extra_y)),
            )

        if bounds == (0, 0, width, height) and self._processor is None:
            return PreparedImage(photo, target, bounds, photo.pixels, photo.sharpness)

        left, top, right, bottom = bounds
        prepared = photo.pixels[top:bottom, left:right].copy()
        if self._processor is not None:
            prepared = self._processor(prepared)
            if (not isinstance(prepared, np.ndarray) or prepared.dtype != np.uint8
                    or prepared.ndim != 3 or prepared.shape[2] != 3 or not prepared.size):
                raise ValueError("El procesamiento debe devolver una imagen BGR uint8 no vacía.")
            prepared = prepared.copy(order="C")
        prepared.flags.writeable = False
        return PreparedImage(photo, target, bounds, prepared, _sharpness(prepared))


def save_original(photo: Photo, path: str | Path) -> None:
    """Escribe los bytes de origen. Conserva el formato del archivo o JPEG para Cámara."""
    Path(path).write_bytes(photo.encoded)


def save_prepared(result: CaptureResult, path: str | Path) -> None:
    """Guarda en PNG la imagen que está seleccionada."""
    _save_png(result.selected_image, Path(path))


def _save_png(image: PreparedImage, path: Path) -> None:
    success, encoded = cv2.imencode(".png", image.pixels)
    if not success:
        raise ValueError("No se pudo codificar la imagen preparada.")
    path.write_bytes(encoded.tobytes())


def save_all_prepared(result: CaptureResult, directory: str | Path) -> Path:
    """Guarda la colección y sus metadatos en una carpeta nueva y devuelve su ruta."""
    parent = Path(directory)
    photo = result.photo
    prepared_metadata = []
    metadata = {
        "original": {
            "acquired_at": photo.acquired_at.isoformat(),
            "source_path": str(photo.source_path) if photo.source_path is not None else None,
            "channel": photo.channel,
            "resolution": photo.resolution,
        },
        "prepared_images": prepared_metadata,
    }
    with TemporaryDirectory(dir=parent, prefix=".captura-") as temporary:
        staging = Path(temporary)
        suffix = staging.name.removeprefix(".captura-")
        destination = parent / f"captura_{photo.acquired_at:%Y%m%d_%H%M%S}_{suffix}"
        batch = staging / "exportacion"
        batch.mkdir()
        for index, image in enumerate(result.prepared_images, start=1):
            box = image.detection
            name = f"recorte_{index:03d}.png" if box is not None else "foto_completa.png"
            _save_png(image, batch / name)
            prepared_metadata.append({
                "file": name,
                "class_id": box.class_id if box is not None else None,
                "label": box.label if box is not None else None,
                "confidence": box.confidence if box is not None else None,
                "detection_bounds": (box.x1, box.y1, box.x2, box.y2) if box is not None else None,
                "crop_bounds": image.crop_bounds,
                "resolution": image.resolution,
                "sharpness": image.sharpness,
            })
        (batch / "metadatos.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        return batch.rename(destination)
