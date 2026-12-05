import os
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from threading import Condition, Thread
from time import monotonic

from numpy import uint8
from numpy.typing import NDArray

from Compartido.camara import VideoFrame
from Compartido.seguimiento import RESULT_MAX_AGE_SECONDS, Detection, DetectionResult
from Configuracion.seguimiento import INFERENCE_SIZES, TrackingSettings


MODEL_PATH = Path(__file__).resolve().parents[1] / "Modelos" / "weights.pt"
INSPECTION_LABELS = {"precinto": "Precinto", "contenedor": "Contenedor", "patente": "Patente"}
REGION_ORDER = (4, 0, 2, 6, 8, 1, 3, 5, 7)
REGION_HINT_RADIUS = 0.26


@dataclass(frozen=True, slots=True)
class DetectorSnapshot:
    enabled: bool
    status: str
    result: DetectionResult | None = None
    device: str | None = None


@dataclass(frozen=True, slots=True)
class _PhotoRequest:
    pixels: NDArray[uint8]
    threshold: float
    size: int
    result: Future[tuple[tuple[Detection, ...], str]]


def _region_image(frame, tile: int):
    import cv2

    height, width = frame.shape[:2]
    crop_width, crop_height = max(1, round(width * 0.44)), max(1, round(height * 0.44))
    row, col = divmod(tile, 3)
    left, top = round((width - crop_width) * col / 2), round((height - crop_height) * row / 2)
    pad_x, pad_y = max(1, crop_width // 8), max(1, crop_height // 8)
    inset_x, inset_y = (pad_x if col == 0 else 0), (pad_y if row == 0 else 0)
    crop = frame[top:top + crop_height, left:left + crop_width]
    padded = cv2.copyMakeBorder(crop, inset_y, pad_y if row == 2 else 0,
                                inset_x, pad_x if col == 2 else 0,
                                cv2.BORDER_CONSTANT, value=(114, 114, 114))
    return padded, (left, top, crop_width, crop_height, inset_x, inset_y)


def _restore_region_boxes(rows, geometry):
    left, top, width, height, inset_x, inset_y = geometry
    for x1, y1, x2, y2, confidence, class_id in rows:
        x1, x2 = x1 - inset_x, x2 - inset_x
        y1, y2 = y1 - inset_y, y2 - inset_y
        if 0 <= (x1 + x2) / 2 < width and 0 <= (y1 + y2) / 2 < height:
            yield (left + max(0, x1), top + max(0, y1), left + min(width, x2),
                   top + min(height, y2), confidence, class_id)


def _row_center(row, shape: tuple[int, int]) -> tuple[float, float]:
    height, width = shape
    return (row[0] + row[2]) / width - 1, (row[1] + row[3]) / height - 1


def _region_tile(center: tuple[float, float]) -> int:
    x, y = (max(-1.0, min(1.0, value)) for value in center)
    return 3 * round(y + 1) + round(x + 1)


def _nearby(row, shape: tuple[int, int], center: tuple[float, float] | None) -> bool:
    if center is None:
        return True
    x, y = _row_center(row, shape)
    return (x - center[0]) ** 2 + (y - center[1]) ** 2 <= REGION_HINT_RADIUS ** 2


def _sharpness(pixels, row) -> float | None:
    import cv2

    height, width = pixels.shape[:2]
    left, top = max(0, int(row[0])), max(0, int(row[1]))
    right, bottom = min(width, int(row[2])), min(height, int(row[3]))
    w, h = right - left, bottom - top
    if min(w, h) < 4:
        return None
    # Mide detalle a escala original y acota el costo para recuadros grandes.
    pw, ph = min(w, 96), min(h, 96)
    scores = []
    for fraction in (0.25, 0.5, 0.75) if max(w, h) > 96 else (0.5,):
        x = left + round((w - pw) * (fraction if w >= h else 0.5))
        y = top + round((h - ph) * (fraction if h > w else 0.5))
        gray = cv2.cvtColor(pixels[y:y + ph, x:x + pw], cv2.COLOR_BGR2GRAY)
        scores.append(float(cv2.Laplacian(gray, cv2.CV_32F).var()))
    return sorted(scores)[len(scores) // 2]


def _detections(rows, labels, bounds: tuple[int, int, int, int], pixels) -> tuple[Detection, ...]:
    left, top, width, height = bounds
    return tuple(Detection(*row[:5], int(row[5]), labels[int(row[5])],
                           sharpness=_sharpness(pixels, row),
                           complete=(row[0] > left + 1 and row[1] > top + 1
                                     and row[2] < left + width - 1 and row[3] < top + height - 1))
                 for row in rows)


class _YoloModel:
    def __init__(self, path: Path, preference: str, fp16: bool) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"Modelo local ausente: {path.name}.")
        os.environ["YOLO_OFFLINE"] = "true"
        os.environ["YOLO_AUTOINSTALL"] = "false"
        import torch
        from ultralytics import YOLO

        self._load = YOLO
        self._torch_device = torch.device
        self._path = path
        self._preference = preference
        self._device = "cpu"
        self._gpu_name = ""
        compute_major = 0
        if preference != "cpu":
            try:
                if torch.cuda.is_available():
                    architectures = set(torch.cuda.get_arch_list())
                    for index in range(torch.cuda.device_count()):
                        major, minor = torch.cuda.get_device_capability(index)
                        if any(f"sm_{major}{version}" in architectures for version in range(minor + 1)):
                            self._gpu_name = torch.cuda.get_device_name(index)
                            self._device, compute_major = f"cuda:{index}", major
                            break
            except RuntimeError:
                if preference == "cuda":
                    raise
        if preference == "cuda" and self._device == "cpu":
            raise RuntimeError("CUDA no disponible para esta GPU con la versión instalada de PyTorch.")
        self._half = fp16 and compute_major >= 7
        self._reload()

    def _reload(self) -> None:
        # Al cambiar de precisión se reconstruye el backend con los pesos originales.
        self._model = self._load(str(self._path), task="detect")
        self.labels = {index: INSPECTION_LABELS.get(name.strip().casefold(), name)
                       for index, name in self._model.names.items()}
        self._classes = [index for index, name in self.labels.items()
                         if name in INSPECTION_LABELS.values()] or None

    @property
    def device_label(self) -> str:
        if self._device == "cpu":
            return "CPU" if self._preference == "cpu" else "CPU (respaldo de CUDA)"
        return f"CUDA · {self._gpu_name} · {'FP16' if self._half else 'FP32'}"

    def predict(self, image, threshold: float, size: int):
        while True:
            try:
                result = self._model.predict(source=image, imgsz=size, conf=min(threshold, 0.05),
                                             classes=self._classes, device=self._torch_device(self._device),
                                             half=self._half,
                                             rect=True, verbose=False, save=False, show=False)[0]
                return result.boxes.data.cpu().tolist()
            except RuntimeError:
                if self._half:
                    self._half = False
                elif self._device != "cpu" and self._preference == "auto":
                    self._device = "cpu"
                else:
                    raise
                self._model = None
                self._reload()


class Detector:
    """Consume solamente el último fotograma ofrecido y conserva el modelo entre sesiones."""

    def __init__(self, model_path: Path = MODEL_PATH) -> None:
        self._model_path = model_path.resolve()
        self._condition = Condition()
        self._settings = TrackingSettings()
        self._snapshot = DetectorSnapshot(False, "Desactivada")
        self._generation = 0
        self._pending: tuple[VideoFrame, tuple[float, float] | None] | None = None
        self._photos: deque[_PhotoRequest] = deque()
        self._last_sequence: int | None = None
        self._closing = False
        self._thread = Thread(target=self._run, name="Seguimiento YOLO", daemon=True)
        self._thread.start()

    def configure(self, settings: TrackingSettings) -> None:
        with self._condition:
            previous = self._settings
            self._settings = settings
            if (settings.detection_enabled == self._snapshot.enabled
                    and settings.confidence == previous.confidence
                    and settings.inference_size == previous.inference_size
                    and settings.device == previous.device and settings.fp16 == previous.fp16
                    and settings.regional_search == previous.regional_search):
                return
            enabled = settings.detection_enabled
            self._snapshot = DetectorSnapshot(enabled, "Esperando video…" if enabled else "Desactivada")
            self._invalidate()

    def _invalidate(self) -> None:
        self._generation += 1
        self._pending = None
        self._last_sequence = None
        self._condition.notify()

    def reset(self) -> None:
        """Descarta el resultado y los fotogramas de la fuente anterior."""
        with self._condition:
            current = self._snapshot
            if current.enabled:
                status = self._model_path.name if current.device else "Esperando video…"
                self._snapshot = DetectorSnapshot(True, status, device=current.device)
            self._invalidate()

    def offer(self, frame: VideoFrame, *, search_center: tuple[float, float] | None = None) -> None:
        with self._condition:
            if self._snapshot.enabled and not self._closing and (self._last_sequence is None
                    or frame.sequence > self._last_sequence):
                self._last_sequence = frame.sequence
                self._pending = (frame, search_center)
                self._condition.notify()

    def snapshot(self) -> DetectorSnapshot:
        with self._condition:
            return self._snapshot

    def detect_photo(self, pixels: NDArray[uint8], *, confidence: int,
                     inference_size: int) -> tuple[tuple[Detection, ...], str]:
        """Procesa una foto BGR completa con el mismo modelo y devuelve cajas y dispositivo."""
        if type(confidence) is not int or not 1 <= confidence <= 100:
            raise ValueError("La confianza debe estar entre 1 y 100 %.")
        if type(inference_size) is not int or inference_size not in INFERENCE_SIZES:
            raise ValueError("Tamaño de inferencia no disponible.")
        result = Future()
        with self._condition:
            if self._closing:
                raise RuntimeError("El detector está cerrado.")
            self._photos.append(_PhotoRequest(pixels, confidence / 100, inference_size, result))
            self._condition.notify()
        return result.result()

    def request_close(self) -> None:
        with self._condition:
            self._closing = True
            self._invalidate()
            while self._photos:
                self._photos.popleft().result.cancel()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def close(self) -> None:
        self.request_close()
        self._thread.join()

    def _run(self) -> None:
        model = None
        loaded_options = None
        last_generation = -1
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._closing or self._photos or self._pending is not None
                )
                if self._closing:
                    return
                photo = self._photos.popleft() if self._photos else None
                if photo is None:
                    (frame, search_center), self._pending = self._pending, None
                settings = self._settings
                generation = self._generation
                options = (settings.device, settings.fp16)
                loading = model is None or options != loaded_options
                if loading and photo is None:
                    self._snapshot = DetectorSnapshot(True, "Cargando modelo local…")

            try:
                if loading:
                    model = None
                    model = _YoloModel(self._model_path, *options)
                    loaded_options = options
                if photo is not None:
                    height, width = photo.pixels.shape[:2]
                    rows = model.predict(photo.pixels, photo.threshold, photo.size)
                    boxes = _detections(
                        (row for row in rows if row[4] >= photo.threshold),
                        model.labels, (0, 0, width, height), photo.pixels,
                    )
                    photo.result.set_result((boxes, model.device_label))
                    continue
                if loading:
                    with self._condition:
                        if generation != self._generation:
                            continue
                        if self._pending is not None:
                            (frame, search_center), self._pending = self._pending, None
                        self._snapshot = DetectorSnapshot(True, self._model_path.name,
                                                          device=model.device_label)
                started = monotonic()
                if started >= frame.received_at + RESULT_MAX_AGE_SECONDS:
                    continue
                first_result = generation != last_generation
                if first_result:
                    last_generation = generation
                    interval_start, count, fps = started, 0, 0.0
                    region_count = sweep_index = 0
                threshold = settings.confidence / 100
                shape = frame.pixels.shape[:2]
                height, width = shape
                candidates = model.predict(frame.pixels, threshold, settings.inference_size)
                accepted = [row for row in candidates if row[4] >= threshold]
                boxes = _detections(accepted, model.labels, (0, 0, width, height), frame.pixels)
                regional = False
                if (settings.regional_search and not any(_nearby(row, shape, search_center) for row in accepted)
                        and monotonic() < frame.received_at + RESULT_MAX_AGE_SECONDS):
                    with self._condition:
                        if generation != self._generation:
                            continue
                    hint = search_center
                    if hint is None:
                        weak = max(candidates, key=lambda row: row[4], default=None)
                        if weak is not None and weak[4] >= 0.10:
                            hint = _row_center(weak, shape)
                    if hint is not None and region_count % 2 == 0:
                        tile = _region_tile(hint)
                    else:
                        tile = REGION_ORDER[sweep_index % len(REGION_ORDER)]
                        sweep_index += 1
                    crop, geometry = _region_image(frame.pixels, tile)
                    rows = model.predict(crop, threshold, settings.inference_size)
                    recovered = list(_restore_region_boxes(rows, geometry))
                    regional_boxes = _detections(
                        (row for row in recovered if row[4] >= threshold
                         and (not accepted or _nearby(row, shape, search_center))),
                        model.labels, geometry[:4], frame.pixels,
                    )
                    boxes += regional_boxes
                    regional = bool(regional_boxes)
                    candidates.extend(recovered)
                    region_count += 1
            except Exception as error:
                action = "cargar el modelo" if model is None else "inferir"
                model = None
                if photo is not None:
                    photo.result.set_exception(error)
                    continue
                detail = str(error).splitlines()
                with self._condition:
                    if generation == self._generation:
                        message = detail[0] if detail else type(error).__name__
                        self._snapshot = DetectorSnapshot(False, f"Error al {action}: {message}")
                        self._invalidate()
                continue

            completed = monotonic()
            count += 1
            elapsed = completed - interval_start
            if elapsed >= 1.0 or first_result:
                fps = count / elapsed
                if elapsed >= 1.0:
                    interval_start, count = completed, 0
            # La vista completa y su búsqueda regional producen una sola observación.
            result = DetectionResult(shape, frame.channel, frame.sequence, boxes,
                                     max((row[4] for row in candidates), default=None), threshold,
                                     frame.received_at, completed, fps, (completed - started) * 1000,
                                     regional=regional)
            with self._condition:
                if generation == self._generation:
                    self._snapshot = DetectorSnapshot(True, self._model_path.name, result,
                                                      model.device_label)
