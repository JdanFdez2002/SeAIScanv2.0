import sys
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QEvent, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)

from Camara.isapi import IsapiController
from Camara.rtsp import VideoStream
from Compartido.camara import CHANNELS, VideoFrame
from Compartido.seguimiento import RESULT_MAX_AGE_SECONDS, Detection, DetectionResult
from Configuracion.camara import CameraSettings, load_camera_settings, save_camera_settings
from Configuracion.seguimiento import (
    FOCUS_SETTLE_RANGE_MS, INFERENCE_SIZES, PREDICTION_RANGE_MS, TrackingSettings,
    load_tracking_settings, save_tracking_settings,
)
from Seguimiento.detector import Detector
from Seguimiento.motor import Tracker


MOTIONS = {
    Qt.Key.Key_W: ("↑ W", "direction", (0, 1, 0, 0), 0, 1, 1),
    Qt.Key.Key_A: ("← A", "direction", (-1, 0, 0, 0), 1, 0, 1),
    Qt.Key.Key_D: ("→ D", "direction", (1, 0, 0, 0), 1, 2, 1),
    Qt.Key.Key_S: ("↓ S", "direction", (0, -1, 0, 0), 2, 1, 1),
    Qt.Key.Key_K: ("Zoom − K", "zoom", (0, 0, -1, 0), 3, 0, 1),
    Qt.Key.Key_I: ("Zoom + I", "zoom", (0, 0, 1, 0), 3, 2, 1),
    Qt.Key.Key_J: ("Enfoque cerca J", "focus", (0, 0, 0, -1), 4, 0, 3),
    Qt.Key.Key_L: ("Enfoque lejos L", "focus", (0, 0, 0, 1), 5, 0, 3),
}


class VideoPreview(QWidget):
    selected = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(320, 180)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._view: tuple[VideoFrame | None, DetectionResult | None, Detection | None,
                          DetectionResult | None] = (None, None, None, None)
        self._drawn_result = None
        self._drawn_rect = QRectF()

    def show_frame(self, frame: VideoFrame | None, result: DetectionResult | None = None,
                   target: Detection | None = None, target_result: DetectionResult | None = None) -> None:
        if result is None:
            self._drawn_result = None
        view = frame, result, target, target_result
        if view != self._view:
            self._view = view
            self.update()

    def paintEvent(self, _event) -> None:
        frame, result, target, target_result = self._view
        self._drawn_result = None
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#17191b"))
            if frame is None:
                return
            width, height = frame.resolution
            scale = min(self.width() / width, self.height() / height)
            left, top = (self.width() - width * scale) / 2, (self.height() - height * scale) / 2
            rect = QRectF(left, top, width * scale, height * scale)
            image = QImage(frame.pixels.data.cast("B"), width, height, frame.pixels.strides[0],
                           QImage.Format.Format_BGR888)
            painter.drawImage(rect, image)
            if result is not None and monotonic() >= result.deadline:
                result = None
            self._drawn_result, self._drawn_rect = result, rect
            boxes = [(box, False) for box in result.boxes] if result is not None else []
            current_target = target if result is not None and result is target_result else None
            if target is not None and current_target is None:
                boxes.append((target, True))

            painter.save()
            painter.setClipRect(rect)
            for box, retained in boxes:
                color = QColor("#f0b45e" if retained else "#ffd166" if box == current_target else "#35deaa")
                box_rect = QRectF(left + box.x1 * scale, top + box.y1 * scale,
                                  (box.x2 - box.x1) * scale, (box.y2 - box.y1) * scale)
                style = Qt.PenStyle.DashLine if retained else Qt.PenStyle.SolidLine
                painter.setPen(QPen(color, 2, style))
                painter.drawRect(box_rect)
                label = f"Última posición · {box.label}" if retained else f"{box.label} {box.confidence:.0%}"
                metrics = painter.fontMetrics()
                label_width, label_height = metrics.horizontalAdvance(label) + 8, metrics.height() + 4
                label_left = max(rect.left(), min(box_rect.left(), rect.right() - label_width))
                label_top = max(rect.top(), min(box_rect.top() - label_height, rect.bottom() - label_height))
                background = QRectF(label_left, label_top, label_width, label_height)
                painter.fillRect(background, color)
                painter.setPen(QColor("#11231e"))
                painter.drawText(background, Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()

    def mousePressEvent(self, event) -> None:
        result, rect = self._drawn_result, self._drawn_rect
        if (event.button() == Qt.MouseButton.LeftButton and result is not None
                and rect.contains(event.position()) and monotonic() < result.deadline):
            height, width = result.shape
            x = (event.position().x() - rect.left()) * width / rect.width()
            y = (event.position().y() - rect.top()) * height / rect.height()
            candidates = (box for box in result.boxes if box.contains(x, y))
            box = min(candidates, key=lambda item: ((item.x2 - item.x1) * (item.y2 - item.y1),
                                                   -item.confidence), default=None)
            if box is not None:
                self.selected.emit(result, box)
        super().mousePressEvent(event)


class TrackingWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("SeAIScan · Seguimiento")
        self.resize(1180, 730)
        self._video: VideoStream | None = None
        self._ptz: IsapiController | None = None
        self._tracker: Tracker | None = None
        self._disconnecting = self._closing = self._ready_to_close = False
        self._video_ready = False
        self._available: frozenset[str] = frozenset()
        self._keys: set[Qt.Key] = set()
        self._mouse: set[Qt.Key] = set()
        self._manual_active = False
        self._camera_pending = {}
        self._tracking_dirty = False
        self._detector = Detector()

        notice = []
        try:
            camera = load_camera_settings()
        except (OSError, ValueError):
            camera = CameraSettings()
            notice.append("No se pudo leer la configuración guardada de Cámara.")
        try:
            tracking = load_tracking_settings()
        except (OSError, ValueError):
            tracking = TrackingSettings()
            notice.append("No se pudo leer la configuración guardada de Seguimiento.")
        self._build(camera, tracking)
        self._notice.setText(" ".join(notice))
        self._detector.configure(tracking)

        self._save_timer = QTimer(self, singleShot=True, interval=350)
        self._save_timer.timeout.connect(self._save)
        self._refresh_timer = QTimer(self, interval=25, timerType=Qt.TimerType.PreciseTimer)
        self._refresh_timer.timeout.connect(self._refresh)
        self._refresh_timer.start()
        self._manual_timer = QTimer(self, interval=120)
        self._manual_timer.timeout.connect(self._send_manual)
        for field in (self._confidence, self._near, self._far, self._prediction, self._focus_settle):
            field.valueChanged.connect(self._tracking_changed)
        for field in (self._inference_size, self._device):
            field.currentIndexChanged.connect(self._tracking_changed)
        for field in (self._detection, self._fp16, self._regional, self._maximum_closeup):
            field.toggled.connect(self._tracking_changed)
        self._channel.currentIndexChanged.connect(self._change_channel)
        self._speed.valueChanged.connect(self._change_speed)
        self._auto.toggled.connect(self._toggle_tracking)
        self._refresh_controls()
        QApplication.instance().installEventFilter(self)

    def _build(self, camera: CameraSettings, tracking: TrackingSettings) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        connection = QHBoxLayout()
        self._camera_label = QLabel(f"{camera.username} · {camera.host}")
        self._password = QLineEdit(placeholderText="Contraseña de la cámara")
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._password.returnPressed.connect(self._toggle_connection)
        self._channel = self._combo(((str(channel), channel) for channel in CHANNELS), camera.channel)
        self._connect = QPushButton("Conectar", clicked=self._toggle_connection)
        connection.addWidget(self._camera_label)
        connection.addWidget(self._password)
        connection.addWidget(QLabel("Canal"))
        connection.addWidget(self._channel)
        connection.addWidget(self._connect)
        connection.addStretch()
        layout.addLayout(connection)

        content = QHBoxLayout()
        self._preview = VideoPreview()
        self._preview.selected.connect(self._select_target)
        content.addWidget(self._preview, 1)
        sidebar = QWidget()
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.addWidget(self._motion_panel(camera.speed))
        sidebar_layout.addWidget(self._tracking_panel(tracking))
        sidebar_layout.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(sidebar)
        scroll.setMinimumWidth(sidebar.minimumSizeHint().width() + 24)
        content.addWidget(scroll)
        layout.addLayout(content, 1)

        self._video_status = QLabel("Video · Desconectado")
        self._ptz_status = QLabel("ISAPI · Desconectado")
        self._inference = QLabel("Inferencia — FPS · — ms")
        self._inference.setWordWrap(True)
        self._notice = QLabel(wordWrap=True)
        layout.addWidget(self._video_status)
        layout.addWidget(self._ptz_status)
        layout.addWidget(self._inference)
        layout.addWidget(self._notice)
        self._password.setFocus()

    def _motion_panel(self, speed: int) -> QGroupBox:
        panel = QGroupBox("Control PTZ")
        grid = QGridLayout(panel)
        self._motion_buttons = {}
        for key, (label, _, _, row, column, span) in MOTIONS.items():
            button = QPushButton(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.pressed.connect(lambda key=key: self._mouse_motion(key, True))
            button.released.connect(lambda key=key: self._mouse_motion(key, False))
            self._motion_buttons[key] = button
            grid.addWidget(button, row, column, 1, span)
        self._stop = QPushButton("Parar (Esc)", clicked=self._stop_motion)
        grid.addWidget(self._stop, 1, 1)
        self._speed = self._spin(speed, suffix=" %")
        grid.addWidget(QLabel("Velocidad manual"), 6, 0, 1, 2)
        grid.addWidget(self._speed, 6, 2)
        return panel

    def _tracking_panel(self, settings: TrackingSettings) -> QGroupBox:
        panel = QGroupBox("Detección y seguimiento")
        form = QFormLayout(panel)
        self._detection = QCheckBox("Activar detección", checked=settings.detection_enabled)
        self._auto = QCheckBox("Activar autoseguimiento")
        self._maximum_closeup = QCheckBox("Máximo acercamiento automático", checked=settings.maximum_closeup)
        self._confidence = self._spin(settings.confidence, suffix=" %")
        self._inference_size = self._combo(((str(size), size) for size in INFERENCE_SIZES),
                                           settings.inference_size)
        self._device = self._combo((("Automático", "auto"), ("GPU (CUDA)", "cuda"), ("CPU", "cpu")),
                                   settings.device)
        self._fp16 = QCheckBox("Usar FP16 si CUDA lo admite", checked=settings.fp16)
        self._regional = QCheckBox("Buscar precintos pequeños por regiones", checked=settings.regional_search)
        self._near = self._spin(settings.near_speed, suffix=" %")
        self._far = self._spin(settings.far_speed, suffix=" %")
        self._prediction = self._spin(settings.prediction_ms, suffix=" ms", limits=PREDICTION_RANGE_MS, step=10)
        self._focus_settle = self._spin(settings.focus_settle_ms, suffix=" ms", limits=FOCUS_SETTLE_RANGE_MS,
                                      step=50)
        self._near.setMaximum(settings.far_speed)
        self._far.setMinimum(settings.near_speed)
        self._tracking_status = QLabel("Desactivado", wordWrap=True)
        form.addRow(self._detection)
        form.addRow("Confianza mínima", self._confidence)
        form.addRow("Resolución de inferencia", self._inference_size)
        form.addRow("Dispositivo de inferencia", self._device)
        form.addRow(self._fp16)
        form.addRow(self._regional)
        form.addRow(self._auto)
        form.addRow(self._maximum_closeup)
        form.addRow("Velocidad cerca", self._near)
        form.addRow("Velocidad lejos", self._far)
        form.addRow("Anticipación", self._prediction)
        form.addRow("Espera de enfoque", self._focus_settle)
        form.addRow(self._tracking_status)
        return panel

    @staticmethod
    def _combo(items, current) -> QComboBox:
        widget = QComboBox()
        for label, value in items:
            widget.addItem(label, value)
        widget.setCurrentIndex(widget.findData(current))
        return widget

    @staticmethod
    def _spin(value: int, *, suffix: str, limits: tuple[int, int] = (1, 100), step: int = 1) -> QSpinBox:
        return QSpinBox(minimum=limits[0], maximum=limits[1], value=value, suffix=suffix, singleStep=step)

    def _tracking_settings(self) -> TrackingSettings:
        return TrackingSettings(confidence=self._confidence.value(), inference_size=self._inference_size.currentData(),
                                device=self._device.currentData(), fp16=self._fp16.isChecked(),
                                near_speed=self._near.value(), far_speed=self._far.value(),
                                maximum_closeup=self._maximum_closeup.isChecked(),
                                detection_enabled=self._detection.isChecked(),
                                regional_search=self._regional.isChecked(), prediction_ms=self._prediction.value(),
                                focus_settle_ms=self._focus_settle.value())

    def _tracking_changed(self, *_args) -> None:
        self._near.setMaximum(self._far.value())
        self._far.setMinimum(self._near.value())
        settings = self._tracking_settings()
        self._detector.configure(settings)
        if self._tracker is not None:
            self._tracker.configure(settings)
            detector = self._detector.snapshot()
            if detector.result is None:
                self._tracker.update(None, video_ready=self._video_ready, detection_enabled=detector.enabled)
                self._preview.show_frame(self._video.latest_frame() if self._video else None)
        self._tracking_dirty = True
        self._save_timer.start()

    def _save(self) -> None:
        errors = []
        if self._tracking_dirty:
            try:
                save_tracking_settings(self._tracking_settings())
                self._tracking_dirty = False
            except (ValueError, OSError) as error:
                errors.append(f"No se pudo guardar Seguimiento. {error}")
        if self._camera_pending:
            try:
                save_camera_settings(replace(load_camera_settings(), **self._camera_pending))
                self._camera_pending.clear()
            except (ValueError, OSError) as error:
                errors.append(f"No se pudo guardar Cámara. {error}")
        self._notice.setText(" ".join(errors))

    def _toggle_connection(self) -> None:
        if self._disconnecting or self._closing:
            return
        if self._video is not None:
            self._disconnect()
            return
        try:
            settings = load_camera_settings()
            credentials = settings.connection(self._password.text())
        except (OSError, ValueError) as error:
            self._notice.setText(str(error))
            return
        self._notice.clear()
        self._camera_label.setText(f"{settings.username} · {settings.host}")
        self._video = VideoStream(credentials, channel=self._channel.currentData(), decoder=settings.decoder)
        self._ptz = IsapiController(credentials)
        self._tracker = Tracker(self._ptz, self._tracking_settings())
        self._detector.reset()
        self._connect.setText("Desconectar")
        self._password.setEnabled(False)
        self._preview.setFocus()

    def _change_channel(self, _index: int) -> None:
        channel = self._channel.currentData()
        self._camera_pending["channel"] = channel
        self._save_timer.start()
        if self._video is not None and not self._disconnecting:
            self._stop_motion()
            self._video_ready = False
            self._video.select_channel(channel)
            self._detector.reset()
            self._preview.show_frame(None)
            self._refresh_controls()

    def _change_speed(self, speed: int) -> None:
        self._camera_pending["speed"] = speed
        self._save_timer.start()
        if self._manual_active:
            self._send_manual()

    def _toggle_tracking(self, enabled: bool) -> None:
        if self._tracker is not None:
            self._tracker.set_enabled(enabled)

    def _select_target(self, result: DetectionResult, box: Detection) -> None:
        if self._tracker is not None and self._video_ready and result.channel == self._channel.currentData():
            self._tracker.select_target(result, box)

    def _mouse_motion(self, key: Qt.Key, pressed: bool) -> None:
        if pressed:
            if not self._motion_buttons[key].isEnabled():
                return
            self._mouse.add(key)
        else:
            self._mouse.discard(key)
        self._send_manual()

    def _send_manual(self) -> None:
        if self._tracker is None or not self._video_ready:
            self._manual_timer.stop()
            return
        vectors = [MOTIONS[key][2] for key in self._keys | self._mouse
                   if MOTIONS[key][1] in self._available]
        speed = self._speed.value()
        values = tuple(max(-100, min(100, sum(axis) * speed)) for axis in zip(*vectors))
        if any(values):
            self._tracker.manual_command(*values)
            self._manual_active = True
            if not self._manual_timer.isActive():
                self._manual_timer.start()
        elif self._manual_active:
            self._tracker.manual_command()
            self._manual_active = False
            self._manual_timer.stop()
        self._refresh_controls()

    def _clear_inputs(self) -> None:
        self._keys.clear()
        self._mouse.clear()
        self._manual_active = False
        self._manual_timer.stop()

    def _stop_motion(self) -> None:
        self._clear_inputs()
        if self._tracker is not None:
            self._tracker.stop()
        self._refresh_controls()

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self and kind in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide):
            if self._manual_active or self._auto.isChecked():
                self._stop_motion()
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) or not self.isActiveWindow():
            return False
        key = event.key()
        if kind == QEvent.Type.KeyPress and key == Qt.Key.Key_Escape and self._ptz is not None:
            if not event.isAutoRepeat():
                self._stop_motion()
            return True
        if key not in MOTIONS:
            return False
        if kind == QEvent.Type.KeyRelease and key in self._keys:
            if not event.isAutoRepeat():
                self._keys.discard(key)
                self._send_manual()
            return True
        if (kind == QEvent.Type.KeyPress and self._preview.hasFocus()
                and self._motion_buttons[key].isEnabled()):
            if not event.isAutoRepeat():
                self._keys.add(key)
                self._send_manual()
            return True
        return False

    def _refresh_controls(self) -> None:
        for key, button in self._motion_buttons.items():
            button.setEnabled(self._video_ready and MOTIONS[key][1] in self._available)
        self._stop.setEnabled(self._ptz is not None and not self._disconnecting)
        tracking = self._tracker.snapshot() if self._tracker is not None else None
        with QSignalBlocker(self._auto):
            self._auto.setChecked(bool(tracking and tracking.enabled))
        self._auto.setEnabled(self._video_ready and not self._manual_active and "direction" in self._available)

    def _refresh(self) -> None:
        if self._disconnecting:
            self._finish_disconnect()
            return
        now = monotonic()
        video = self._video.snapshot() if self._video is not None else None
        frame = video.frame if video is not None else None
        ready = frame is not None and now < frame.received_at + RESULT_MAX_AGE_SECONDS
        if self._video_ready and not ready:
            self._clear_inputs()
            self._detector.reset()
        self._video_ready = ready
        if ready:
            search_center = self._tracker.snapshot().search_center if self._tracker is not None else None
            self._detector.offer(frame, search_center=search_center)
        ptz = self._ptz.snapshot() if self._ptz is not None else None
        self._available = ptz.available if ptz is not None and not ptz.stop_unconfirmed else frozenset()
        if ptz is not None:
            self._ptz_status.setText(f"ISAPI · {ptz.status}")
        if video is not None:
            stats = f" · {frame.resolution[0]} × {frame.resolution[1]}" if frame is not None else ""
            fps = "—" if video.fps is None else f"{video.fps:.1f}"
            device = video.device or "—"
            self._video_status.setText(f"Video · {video.status}{stats} · Captura {fps} FPS · {device}")

        detector = self._detector.snapshot()
        if not detector.enabled and self._detection.isChecked():
            with QSignalBlocker(self._detection):
                self._detection.setChecked(False)
            self._tracking_dirty = True
            self._save_timer.start()
        result = detector.result
        current_source = (ready and result is not None and result.channel == frame.channel
                          and result.sequence <= frame.sequence and result.shape == frame.pixels.shape[:2])
        valid = current_source and now < result.deadline
        tracking = (self._tracker.update(result if current_source else None, video_ready=ready,
                                         detection_enabled=detector.enabled)
                    if self._tracker is not None else None)
        target_result = tracking.target_result if tracking else None
        target_visible = (ready and target_result is not None and target_result.channel == frame.channel
                          and target_result.shape == frame.pixels.shape[:2])
        self._preview.show_frame(frame, result if valid else None,
                                 tracking.target if target_visible else None,
                                 target_result if target_visible else None)
        self._tracking_status.setText(tracking.status if tracking else "Desactivado")
        self._show_inference(detector.status, detector.device, result, valid)
        self._refresh_controls()

    def _show_inference(self, status, device, result, valid) -> None:
        timing = "Inferencia — FPS · — ms"
        if result is not None:
            timing = (f"Inferencia {result.fps:.1f} FPS · {result.inference_ms:.0f} ms por inferencia"
                      f" · Latencia {result.latency_ms:.0f} ms")
            if result.regional:
                status += " · Región ampliada"
            if not valid:
                status += " · Resultado vencido"
            elif not result.boxes:
                status += (" · Sin candidatos" if result.best_confidence is None else
                           f" · Mejor candidato {result.best_confidence:.1%} · Umbral {result.threshold:.0%}")
        hardware = f" · {device}" if device else ""
        self._inference.setText(f"Detección · {status}{hardware} · {timing}")

    def _disconnect(self) -> None:
        self._disconnecting = True
        self._video_ready = False
        self._available = frozenset()
        self._stop_motion()
        if self._ptz is not None:
            self._ptz.request_close()
        if self._video is not None:
            self._video.request_close()
        self._detector.reset()
        self._preview.show_frame(None)
        self._connect.setEnabled(False)
        self._channel.setEnabled(False)
        self._video_status.setText("Video · Desconectando…")
        self._ptz_status.setText("ISAPI · Deteniendo controles…")

    def _finish_disconnect(self) -> None:
        if ((self._video is not None and self._video.is_alive()) or
                (self._ptz is not None and self._ptz.is_alive()) or
                (self._closing and self._detector.is_alive())):
            return
        ptz = self._ptz.snapshot() if self._ptz is not None else None
        self._video = self._ptz = self._tracker = None
        self._disconnecting = False
        self._video_status.setText("Video · Desconectado")
        self._ptz_status.setText(f"ISAPI · {ptz.status if ptz and ptz.stop_unconfirmed else 'Desconectado'}")
        if self._closing:
            self._refresh_timer.stop()
            if ptz and ptz.stop_unconfirmed:
                QMessageBox.warning(self, "Control PTZ", ptz.status)
            self._ready_to_close = True
            self.close()
        else:
            self._connect.setText("Conectar")
            self._connect.setEnabled(True)
            self._channel.setEnabled(True)
            self._password.clear()
            self._password.setEnabled(True)
            self._password.setFocus()

    def closeEvent(self, event) -> None:
        if self._ready_to_close:
            event.accept()
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self._save_timer.stop()
            if self._tracking_dirty or self._camera_pending:
                self._save()
            self._detector.request_close()
            if not self._disconnecting:
                self._disconnect()


def main() -> int:
    app = QApplication(sys.argv)
    window = TrackingWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
