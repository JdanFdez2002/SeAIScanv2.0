import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMainWindow, QPushButton, QSpinBox,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from Camara.rtsp import VideoStream
from Captura.motor import (
    CaptureEngine, capture_photo, load_photo, save_all_prepared, save_original, save_prepared,
)
from Compartido.camara import CHANNELS
from Compartido.captura import CaptureResult, Photo
from Configuracion.camara import CameraSettings, load_camera_settings, save_camera_settings
from Configuracion.captura import (
    MARGIN_RANGE, CaptureSettings, load_capture_settings, save_capture_settings,
)
from Configuracion.seguimiento import (
    INFERENCE_SIZES, TrackingSettings, load_tracking_settings, save_tracking_settings,
)
from Seguimiento.detector import Detector


def _display_image(pixels) -> QImage:
    height, width = pixels.shape[:2]
    return QImage(pixels.data.cast("B"), width, height, pixels.strides[0], QImage.Format.Format_BGR888)


class ImageView(QWidget):
    clicked = Signal(float, float)

    def __init__(self, placeholder: str) -> None:
        super().__init__()
        self.setMinimumSize(300, 180)
        self._placeholder = placeholder
        self._pixels = None
        self._detections = ()
        self._selected = None

    def show_image(self, pixels, detections=(), selected=None) -> None:
        self._pixels, self._detections, self._selected = pixels, detections, selected
        self.update()

    def _geometry(self) -> tuple[QRectF, float]:
        height, width = self._pixels.shape[:2]
        scale = min(self.width() / width, self.height() / height)
        return QRectF((self.width() - width * scale) / 2, (self.height() - height * scale) / 2,
                      width * scale, height * scale), scale

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#17191b"))
            if self._pixels is None:
                painter.setPen(QColor("#c9cdd1"))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder)
                return
            rect, scale = self._geometry()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(rect, _display_image(self._pixels))
            painter.setClipRect(rect)
            for index, box in enumerate(self._detections):
                selected = index == self._selected
                color = QColor("#ffd166" if selected else "#35deaa")
                painter.setPen(QPen(color, 3 if selected else 2))
                bounds = QRectF(rect.left() + box.x1 * scale, rect.top() + box.y1 * scale,
                                (box.x2 - box.x1) * scale, (box.y2 - box.y1) * scale)
                painter.drawRect(bounds)
                caption = f"{index + 1} · {box.label} {box.confidence:.0%}"
                metrics = painter.fontMetrics()
                label_width, label_height = metrics.horizontalAdvance(caption) + 8, metrics.height() + 4
                left = max(rect.left(), min(bounds.left(), rect.right() - label_width))
                top = max(rect.top(), min(bounds.top() - label_height, rect.bottom() - label_height))
                label = QRectF(left, top, label_width, label_height)
                painter.fillRect(label, color)
                painter.setPen(QColor("#17191b"))
                painter.drawText(label, Qt.AlignmentFlag.AlignCenter, caption)

    def mousePressEvent(self, event) -> None:
        if (self._detections and self._pixels is not None
                and event.button() == Qt.MouseButton.LeftButton):
            rect, scale = self._geometry()
            position = event.position()
            if rect.contains(position):
                self.clicked.emit((position.x() - rect.left()) / scale,
                                  (position.y() - rect.top()) / scale)
        super().mousePressEvent(event)


class CaptureWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("SeAIScan · Captura")
        self.resize(1140, 720)
        self._settings = self._load(load_capture_settings, CaptureSettings)
        self._camera = self._load(load_camera_settings, CameraSettings)
        self._tracking = self._load(load_tracking_settings, TrackingSettings)
        self._detector = Detector()
        self._detector.configure(replace(self._tracking, detection_enabled=False))
        self._engine = CaptureEngine(self._detector)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Captura")
        self._job = None
        self._closing = self._disconnecting = False
        self._stream: VideoStream | None = None
        self._sequence = None
        self._photo: Photo | None = None
        self._result: CaptureResult | None = None
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self._update_controls()

    def _load(self, load, default):
        try:
            return load()
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f"Configuración inválida · {error}")
            return default()

    def _build(self) -> None:
        self._password = QLineEdit()
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._password.setPlaceholderText("Contraseña de Cámara")
        self._connect = QPushButton("Conectar")
        self._connect.clicked.connect(self._toggle_connection)
        self._password.returnPressed.connect(self._toggle_connection)
        self._channel = QComboBox()
        self._channel.addItem("Canal actual", None)
        for channel in CHANNELS:
            self._channel.addItem(str(channel), channel)
        self._channel.setCurrentIndex(self._channel.findData(self._camera.capture_channel))
        self._channel.currentIndexChanged.connect(self._change_channel)
        self._capture = QPushButton("Capturar foto")
        self._capture.clicked.connect(self._capture_from_camera)
        self._open = QPushButton("Abrir foto…")
        self._open.clicked.connect(self._open_photo)
        self._host = QLabel(f"Cámara · {self._camera.host}")
        self._video_status = QLabel("Cámara desconectada")

        source = QHBoxLayout()
        for widget in (self._host, self._password, self._connect,
                       QLabel("Canal de captura"), self._channel, self._capture, self._open):
            source.addWidget(widget)

        self._confidence = QSpinBox()
        self._confidence.setRange(1, 100)
        self._confidence.setSuffix(" %")
        self._confidence.setValue(self._settings.confidence)
        self._inference = QComboBox()
        for size in INFERENCE_SIZES:
            self._inference.addItem(f"{size} px", size)
        self._inference.setCurrentIndex(self._inference.findData(self._settings.inference_size))
        self._margin = QSpinBox()
        self._margin.setRange(*MARGIN_RANGE)
        self._margin.setSuffix(" %")
        self._margin.setKeyboardTracking(False)
        self._margin.setValue(self._settings.margin)
        self._confidence.valueChanged.connect(self._change_settings)
        self._inference.currentIndexChanged.connect(self._change_settings)
        self._margin.valueChanged.connect(self._change_margin)
        self._device = QComboBox()
        for label, preference in (("Automática", "auto"), ("CUDA", "cuda"), ("CPU", "cpu")):
            self._device.addItem(label, preference)
        self._device.setCurrentIndex(self._device.findData(self._tracking.device))
        self._device.currentIndexChanged.connect(self._change_device)
        self._detect = QPushButton("Volver a detectar")
        self._detect.clicked.connect(self._detect_photo)
        options = QFormLayout()
        options.addRow("Confianza YOLO", self._confidence)
        options.addRow("Resolución de inferencia", self._inference)
        options.addRow("Dispositivo YOLO", self._device)
        options.addRow("Margen por lado", self._margin)
        options.addRow(self._detect)

        self._live = ImageView("Cámara sin video")
        self._original = ImageView("Abre o captura una foto")
        self._original.clicked.connect(self._select_at)
        self._prepared = ImageView("Imagen preparada para OCR")
        self._tabs = QTabWidget()
        self._tabs.addTab(self._live, "En directo")
        self._tabs.addTab(self._original, "Original")
        self._tabs.setCurrentWidget(self._original)
        preview = QSplitter()
        preview.addWidget(self._tabs)
        preview.addWidget(self._prepared)
        preview.setStretchFactor(0, 1)
        preview.setStretchFactor(1, 1)
        preview.setChildrenCollapsible(False)

        self._targets = QComboBox()
        self._targets.currentIndexChanged.connect(self._change_target)
        self._gallery = QListWidget()
        self._gallery.setAccessibleName("Galería de imágenes preparadas")
        self._gallery.setViewMode(QListView.ViewMode.IconMode)
        self._gallery.setMovement(QListView.Movement.Static)
        self._gallery.setFlow(QListView.Flow.LeftToRight)
        self._gallery.setWrapping(False)
        self._gallery.setIconSize(QSize(108, 64))
        self._gallery.setGridSize(QSize(144, 88))
        self._gallery.setFixedHeight(112)
        self._gallery.hide()
        self._gallery.currentRowChanged.connect(self._select_thumbnail)
        self._original_info = QLabel()
        self._original_info.setTextFormat(Qt.TextFormat.PlainText)
        self._prepared_info = QLabel()
        self._save_photo = QPushButton("Guardar original…")
        self._save_photo.clicked.connect(self._save_original)
        self._save_crop = QPushButton("Guardar imagen preparada…")
        self._save_crop.clicked.connect(self._save_prepared)
        self._save_all = QPushButton("Guardar todas…")
        self._save_all.clicked.connect(self._save_all_prepared)
        actions = QHBoxLayout()
        for widget in (QLabel("Objetivo"), self._targets, self._save_photo, self._save_crop,
                       self._save_all):
            actions.addWidget(widget)
        actions.addStretch()

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(source)
        layout.addWidget(self._video_status)
        layout.addLayout(options)
        layout.addWidget(preview, 1)
        layout.addWidget(self._original_info)
        layout.addWidget(self._prepared_info)
        layout.addWidget(self._gallery)
        layout.addLayout(actions)
        self.setCentralWidget(central)

    def _toggle_connection(self) -> None:
        if not self._connect.isEnabled():
            return
        if self._stream is not None:
            self._disconnecting = True
            self._stream.request_close()
            self._update_controls()
            return
        try:
            settings = load_camera_settings()
            connection = settings.connection(self._password.text())
            self._stream = VideoStream(connection, settings.channel, settings.decoder)
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f"Cámara · {error}")
            return
        self._camera = settings
        self._host.setText(f"Cámara · {settings.host}")
        with QSignalBlocker(self._channel):
            self._channel.setCurrentIndex(self._channel.findData(settings.capture_channel))
        self._password.clear()
        self._sequence = None
        self._tabs.setCurrentWidget(self._live)
        self._update_controls()

    def _change_channel(self) -> None:
        try:
            settings = replace(load_camera_settings(), capture_channel=self._channel.currentData())
            save_camera_settings(settings)
        except (OSError, ValueError) as error:
            with QSignalBlocker(self._channel):
                self._channel.setCurrentIndex(self._channel.findData(self._camera.capture_channel))
            self.statusBar().showMessage(f"No se pudo guardar el canal de captura · {error}")
            return
        self._camera = settings
        self._host.setText(f"Cámara · {settings.host}")

    def _change_device(self) -> None:
        try:
            settings = replace(load_tracking_settings(), device=self._device.currentData())
            save_tracking_settings(settings)
        except (OSError, ValueError) as error:
            with QSignalBlocker(self._device):
                self._device.setCurrentIndex(self._device.findData(self._tracking.device))
            self.statusBar().showMessage(f"No se pudo guardar el dispositivo YOLO · {error}")
            return
        self._tracking = settings
        self._detector.configure(replace(settings, detection_enabled=False))

    def _change_settings(self) -> None:
        self._settings = CaptureSettings(self._confidence.value(), self._inference.currentData(),
                                         self._margin.value())
        try:
            save_capture_settings(self._settings)
        except OSError as error:
            self.statusBar().showMessage(f"No se pudo guardar la configuración de Captura · {error}")

    def _change_margin(self) -> None:
        self._change_settings()
        if self._result is not None:
            prepare = partial(self._engine.prepare, margin=self._settings.margin,
                              target_index=self._targets.currentData())
            self._submit("Actualizando margen…", prepare, (self._result,), self._show_prepared_images)

    def _change_target(self) -> None:
        if self._result is not None and self._targets.currentIndex() >= 0:
            self._result = self._engine.prepare(self._result, margin=self._result.margin,
                                                target_index=self._targets.currentData())
            self._render_result()

    def _select_thumbnail(self, row: int) -> None:
        if row >= 0 and self._targets.isEnabled():
            self._targets.setCurrentIndex(row + 1)

    def _select_at(self, x: float, y: float) -> None:
        if self._result is None or not self._targets.isEnabled():
            return
        candidates = [(index, box) for index, box in enumerate(self._result.detections)
                      if box.contains(x, y)]
        if candidates:
            index, _ = min(candidates, key=lambda item: (
                (item[1].x2 - item[1].x1) * (item[1].y2 - item[1].y1), -item[1].confidence,
            ))
            self._targets.setCurrentIndex(index + 1)

    def _directory(self) -> Path:
        return Path(self._camera.photo_directory) if self._camera.photo_directory else Path.home()

    def _open_photo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir fotografía", str(self._directory()),
            "Imágenes (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.avif);;Todos los archivos (*)",
        )
        if path:
            self._submit("Cargando fotografía…", load_photo, (path,), self._photo_ready)

    def _capture_from_camera(self) -> None:
        if self._stream is not None:
            self._submit("Capturando fotografía…", capture_photo, (self._stream, self._camera),
                         self._photo_ready)

    def _photo_ready(self, photo: Photo) -> None:
        self._photo = photo
        self._result = None
        self._targets.clear()
        self._gallery.clear()
        self._gallery.hide()
        self._original.show_image(photo.pixels)
        self._prepared.show_image(None)
        self._prepared_info.clear()
        source = photo.source_path.name if photo.source_path else f"Canal {photo.channel}"
        width, height = photo.resolution
        self._original_info.setText(
            f"Original · {source} · {photo.acquired_at:%d/%m/%Y %H:%M:%S} · "
            f"{width} × {height} px · Nitidez {photo.sharpness:.1f}"
        )
        self._tabs.setCurrentWidget(self._original)
        self._detect_photo()

    def _detect_photo(self) -> None:
        if self._photo is not None:
            self._submit("Ejecutando YOLO…", self._engine.detect, (self._photo, self._settings),
                         self._result_ready)

    def _result_ready(self, result: CaptureResult) -> None:
        with QSignalBlocker(self._targets):
            self._targets.clear()
            if result.detections:
                self._targets.addItem("Mayor confianza", None)
                for index, box in enumerate(result.detections):
                    self._targets.addItem(f"{index + 1} · {box.label} {box.confidence:.0%}", index)
        self._show_prepared_images(result)

    def _show_prepared_images(self, result: CaptureResult) -> None:
        self._result = result
        self._update_gallery()
        self._render_result()
        self.statusBar().showMessage(f"YOLO · {result.device} · {len(result.detections)} detecciones")

    def _update_gallery(self) -> None:
        with QSignalBlocker(self._gallery):
            self._gallery.clear()
            for index, image in enumerate(self._result.prepared_images, start=1):
                thumbnail = _display_image(image.pixels).scaled(
                    self._gallery.iconSize(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                box = image.detection
                text = f"{index} · {box.label} {box.confidence:.0%}" if box else "Foto completa"
                item = QListWidgetItem(QIcon(QPixmap.fromImage(thumbnail)), text)
                width, height = image.resolution
                item.setToolTip(f"{text} · {width} × {height} px · Nitidez {image.sharpness:.1f}")
                self._gallery.addItem(item)
        self._gallery.show()

    def _render_result(self) -> None:
        result = self._result
        image = result.selected_image
        self._original.show_image(result.photo.pixels, result.detections, result.selected_index)
        self._prepared.show_image(image.pixels)
        width, height = image.resolution
        box = image.detection
        selection = f"{box.label} {box.confidence:.0%}" if box else "Foto completa"
        self._prepared_info.setText(
            f"Preparada · {selection} · {width} × {height} px · Nitidez {image.sharpness:.1f}"
        )
        with QSignalBlocker(self._gallery):
            self._gallery.setCurrentRow(result.selected_index if result.selected_index is not None else 0)

    def _destination(self, title: str, name: str) -> Path | None:
        suffix = Path(name).suffix
        dialog = QFileDialog(self, title, str(self._directory()))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix(suffix.removeprefix("."))
        dialog.selectFile(name)
        if not dialog.exec():
            return None
        output = Path(dialog.selectedFiles()[0])
        if suffix and output.suffix.lower() != suffix.lower():
            self.statusBar().showMessage(f"Usa la extensión {suffix}.")
            return None
        return output

    def _save_original(self) -> None:
        photo = self._photo
        name = photo.source_path.name if photo.source_path else f"captura_{photo.acquired_at:%Y%m%d_%H%M%S}.jpg"
        path = self._destination("Guardar original", name)
        if path:
            self._submit("Guardando original…", save_original, (photo, path), self._saved)

    def _save_prepared(self) -> None:
        path = self._destination("Guardar imagen preparada", "preparada.png")
        if path:
            self._submit("Guardando imagen preparada…", save_prepared, (self._result, path), self._saved)

    def _save_all_prepared(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Guardar todas las imágenes preparadas",
                                                  str(self._directory()))
        if folder:
            self._submit("Guardando imágenes preparadas…", save_all_prepared,
                         (self._result, folder), self._batch_saved)

    def _saved(self, _result) -> None:
        self.statusBar().showMessage("Imagen guardada.")

    def _batch_saved(self, folder: Path) -> None:
        self.statusBar().showMessage(f"Imágenes guardadas en {folder}")

    def _submit(self, status, operation, args, completed) -> None:
        self._job = self._pool.submit(operation, *args), completed
        self.statusBar().showMessage(status)
        self._update_controls()

    def _update_controls(self) -> None:
        idle = self._job is None and not self._closing
        connected = self._stream is not None and not self._disconnecting
        self._connect.setText("Desconectar" if self._stream else "Conectar")
        self._connect.setEnabled(idle and not self._disconnecting)
        self._password.setEnabled(idle and self._stream is None)
        self._capture.setEnabled(idle and connected)
        for widget in (self._open, self._channel, self._confidence, self._inference,
                       self._device, self._margin):
            widget.setEnabled(idle)
        self._detect.setEnabled(idle and self._photo is not None)
        self._save_photo.setEnabled(idle and self._photo is not None)
        self._save_crop.setEnabled(idle and self._result is not None)
        self._save_all.setEnabled(idle and self._result is not None)
        self._targets.setEnabled(idle and self._targets.count() > 0)
        self._gallery.setEnabled(idle and self._result is not None)

    def _poll(self) -> None:
        if self._stream is not None:
            snapshot = self._stream.snapshot()
            device = f" · {snapshot.device}" if snapshot.device else ""
            self._video_status.setText(f"Vista RTSP {snapshot.channel} · {snapshot.status}{device}")
            sequence = snapshot.frame.sequence if snapshot.frame else None
            if sequence != self._sequence:
                self._sequence = sequence
                self._live.show_image(snapshot.frame.pixels if snapshot.frame else None)
            if self._disconnecting and not self._stream.is_alive() and self._job is None:
                self._stream.close()
                self._stream = None
                self._disconnecting = False
                self._video_status.setText("Cámara desconectada")
                self._update_controls()
        if self._job is not None:
            future, completed = self._job
            if future.done():
                self._job = None
                if not self._closing:
                    try:
                        completed(future.result())
                    except Exception as error:
                        self.statusBar().showMessage(f"Captura · {error}")
                    self._update_controls()
        if self._closing and self._stream is None and self._job is None and not self._detector.is_alive():
            self.close()

    def closeEvent(self, event) -> None:
        if not self._closing:
            self._closing = True
            self._detector.request_close()
            if self._stream is not None:
                self._disconnecting = True
                self._stream.request_close()
            self._update_controls()
        if self._stream is not None or self._job is not None or self._detector.is_alive():
            event.ignore()
            return
        self._timer.stop()
        self._detector.close()
        self._pool.shutdown()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    window = CaptureWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
