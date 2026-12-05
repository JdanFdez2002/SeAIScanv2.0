import sys
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

from Camara.isapi import IsapiController
from Camara.rtsp import CameraVideoError, VideoStream
from Compartido.camara import CHANNELS, DecoderPreference, VideoFrame
from Configuracion.camara import CameraSettings, load_camera_settings, save_camera_settings


MOTIONS = (
    (Qt.Key.Key_W, "↑ W", "direction", (0, 1, 0, 0), 0, 1, 1),
    (Qt.Key.Key_A, "← A", "direction", (-1, 0, 0, 0), 1, 0, 1),
    (Qt.Key.Key_D, "→ D", "direction", (1, 0, 0, 0), 1, 2, 1),
    (Qt.Key.Key_S, "↓ S", "direction", (0, -1, 0, 0), 2, 1, 1),
    (Qt.Key.Key_K, "Zoom − K", "zoom", (0, 0, -1, 0), 3, 0, 1),
    (Qt.Key.Key_I, "Zoom + I", "zoom", (0, 0, 1, 0), 3, 2, 1),
    (Qt.Key.Key_J, "Enfoque cerca J", "focus", (0, 0, 0, -1), 4, 0, 3),
    (Qt.Key.Key_L, "Enfoque lejos L", "focus", (0, 0, 0, 1), 5, 0, 3),
)
MOTION_VECTORS = {key: vector for key, _, _, vector, *_ in MOTIONS}


class VideoPreview(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._frame: VideoFrame | None = None
        self.setMinimumSize(320, 180)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def show_frame(self, frame: VideoFrame | None) -> None:
        if self._frame is not frame:
            self._frame = frame
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#17191b"))
        frame = self._frame
        if frame is None:
            return
        width, height = frame.resolution
        image = QImage(frame.pixels.data.cast("B"), width, height, frame.pixels.strides[0],
                       QImage.Format.Format_BGR888)
        size = QSize(width, height).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRect((self.width() - size.width()) // 2, (self.height() - size.height()) // 2,
                       size.width(), size.height())
        painter.drawImage(target, image)


class CameraWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self._video: VideoStream | None = None
        self._ptz: IsapiController | None = None
        self._disconnecting = False
        self._closing_window = False
        self._keys: set[int] = set()
        self._mouse_keys: set[int] = set()
        self._photo_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Fotografía")
        self._photo: Future[Path] | None = None
        self._motion_buttons: dict[int, QPushButton] = {}
        self._motion_groups = {key: group for key, _, group, *_ in MOTIONS}

        self.setWindowTitle("SeAIScan · Cámara")
        self.resize(1100, 680)
        try:
            settings = load_camera_settings()
            settings_error = ""
        except (OSError, ValueError):
            settings = CameraSettings()
            settings_error = "No se pudo leer la configuración guardada de Cámara."
        self._make_widgets(settings)
        self._notice.setText(settings_error)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(350)
        self._save_timer.timeout.connect(self._save_preferences)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh)
        self._refresh_timer.start(33)
        self._motion_timer = QTimer(self)
        self._motion_timer.timeout.connect(self._update_motion)
        self._motion_timer.start(150)

        self._channel.currentIndexChanged.connect(self._change_channel)
        self._capture_channel.currentIndexChanged.connect(self._schedule_save)
        self._decoder.currentIndexChanged.connect(self._schedule_save)
        self._speed.valueChanged.connect(self._change_speed)
        for field in (self._host, self._username):
            field.textEdited.connect(self._schedule_save)
        for port in (self._http_port, self._rtsp_port):
            port.valueChanged.connect(self._schedule_save)
        QApplication.instance().installEventFilter(self)
        self._password.setFocus()

    def _make_widgets(self, settings: CameraSettings) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        connection = QGridLayout()
        layout.addLayout(connection)

        self._host = QLineEdit(settings.host)
        self._http_port = QSpinBox()
        self._rtsp_port = QSpinBox()
        for port, value in ((self._http_port, settings.http_port), (self._rtsp_port, settings.rtsp_port)):
            port.setRange(1, 65535)
            port.setValue(value)
        self._username = QLineEdit(settings.username)
        self._password = QLineEdit()
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._password.returnPressed.connect(self._toggle_connection)
        self._channel = QComboBox()
        for channel, label in zip(CHANNELS, ("Principal", "Secundario", "Terciario")):
            self._channel.addItem(f"{label} ({channel})", channel)
        self._channel.setCurrentIndex(self._channel.findData(settings.channel))
        self._decoder = QComboBox()
        for label, decoder in (("Automática", DecoderPreference.AUTO), ("CUDA", DecoderPreference.CUDA),
                               ("CPU", DecoderPreference.CPU)):
            self._decoder.addItem(label, decoder.value)
        self._decoder.setCurrentIndex(self._decoder.findData(settings.decoder.value))
        for column, (label, widget) in enumerate((
            ("Dirección IP", self._host), ("Puerto ISAPI", self._http_port), ("Puerto RTSP", self._rtsp_port),
            ("Usuario", self._username), ("Contraseña", self._password), ("Canal RTSP", self._channel),
            ("Decodificación", self._decoder),
        )):
            caption = QLabel(label)
            caption.setBuddy(widget)
            connection.addWidget(caption, 0, column)
            connection.addWidget(widget, 1, column)
        self._connect = QPushButton("Conectar")
        self._connect.clicked.connect(self._toggle_connection)
        connection.addWidget(self._connect, 1, 7)

        content = QHBoxLayout()
        layout.addLayout(content, 1)
        self._preview = VideoPreview()
        content.addWidget(self._preview, 1)
        sidebar = QVBoxLayout()
        content.addLayout(sidebar)
        panel = QGroupBox("Control PTZ")
        controls = QGridLayout(panel)
        sidebar.addWidget(panel)
        for key, label, _, _, row, column, span in MOTIONS:
            button = QPushButton(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setEnabled(False)
            button.pressed.connect(lambda key=key: self._press_mouse(key))
            button.released.connect(lambda key=key: self._release_mouse(key))
            controls.addWidget(button, row, column, 1, span)
            self._motion_buttons[key] = button
        self._stop = QPushButton("Parar · Esc")
        self._stop.setEnabled(False)
        self._stop.pressed.connect(self._stop_motion)
        controls.addWidget(self._stop, 1, 1)
        self._speed_label = QLabel(f"Velocidad {settings.speed} %")
        self._speed = QSlider(Qt.Orientation.Horizontal)
        self._speed.setRange(1, 100)
        self._speed.setValue(settings.speed)
        self._speed.setAccessibleName("Velocidad PTZ")
        controls.addWidget(self._speed_label, 6, 0, 1, 3)
        controls.addWidget(self._speed, 7, 0, 1, 3)
        self._capture_channel = QComboBox()
        self._capture_channel.addItem("Canal actual", None)
        for channel in CHANNELS:
            self._capture_channel.addItem(f"Canal {channel}", channel)
        self._capture_channel.setCurrentIndex(
            0 if settings.capture_channel is None else self._capture_channel.findData(settings.capture_channel)
        )
        capture_label = QLabel("Canal de captura")
        capture_label.setBuddy(self._capture_channel)
        sidebar.addWidget(capture_label)
        capture_row = QHBoxLayout()
        capture_row.addWidget(self._capture_channel, 1)
        self._folder_button = QPushButton("⚙")
        self._folder_button.setAccessibleName("Elegir carpeta de fotos")
        side = self._capture_channel.sizeHint().height()
        self._folder_button.setFixedSize(side, side)
        self._folder_button.clicked.connect(self._choose_photo_directory)
        capture_row.addWidget(self._folder_button)
        sidebar.addLayout(capture_row)
        self._photo_directory = settings.photo_directory
        self._folder_status = QLabel()
        self._folder_status.setTextFormat(Qt.TextFormat.PlainText)
        self._folder_status.setWordWrap(True)
        self._folder_status.setMaximumWidth(260)
        self._show_photo_directory()
        sidebar.addWidget(self._folder_status)
        self._capture = QPushButton("Capturar fotografía")
        self._capture.setEnabled(False)
        self._capture.clicked.connect(self._save_photo)
        sidebar.addWidget(self._capture)
        sidebar.addStretch()

        self._video_status = QLabel("Video · Desconectado")
        self._stats = QLabel("Resolución —   |   FPS —   |   Decodificador —")
        self._ptz_status = QLabel("ISAPI · Desconectado")
        self._notice = QLabel()
        self._notice.setTextFormat(Qt.TextFormat.PlainText)
        self._notice.setWordWrap(True)
        for label in (self._video_status, self._stats, self._ptz_status, self._notice):
            layout.addWidget(label)

    def _settings(self) -> CameraSettings:
        return CameraSettings(self._host.text(), self._http_port.value(), self._rtsp_port.value(),
                              self._username.text(), self._channel.currentData(), self._speed.value(),
                              DecoderPreference(self._decoder.currentData()),
                              photo_directory=self._photo_directory,
                              capture_channel=self._capture_channel.currentData())

    def _schedule_save(self, *_args) -> None:
        self._save_timer.start()

    def _save_preferences(self) -> None:
        try:
            save_camera_settings(self._settings())
        except ValueError as error:
            self._notice.setText(str(error))
        except OSError:
            self._notice.setText("No se pudo guardar la configuración de Cámara.")

    def _toggle_connection(self) -> None:
        if self._disconnecting:
            return
        if self._video is not None:
            self._disconnect()
            return
        try:
            settings = self._settings()
            connection = settings.connection(self._password.text())
        except ValueError as error:
            self._notice.setText(str(error))
            return
        self._notice.clear()
        self._host.setText(connection.host)
        self._save_timer.stop()
        self._save_preferences()
        self._video = VideoStream(connection, settings.channel, settings.decoder)
        self._ptz = IsapiController(connection)
        self._password.setText("")
        self._set_connection_fields(False)
        self._connect.setText("Desconectar")
        self._preview.setFocus()
        self._refresh()

    def _set_connection_fields(self, enabled: bool) -> None:
        for field in (self._host, self._http_port, self._rtsp_port, self._username,
                      self._password, self._decoder):
            field.setEnabled(enabled)

    def _change_channel(self, _index: int) -> None:
        if self._video is not None and not self._disconnecting:
            self._video.select_channel(self._channel.currentData())
            self._preview.show_frame(None)
        self._schedule_save()

    def _change_speed(self, value: int) -> None:
        self._speed_label.setText(f"Velocidad {value} %")
        self._update_motion()
        self._schedule_save()

    def _press_mouse(self, key: int) -> None:
        self._mouse_keys.add(key)
        self._update_motion()

    def _release_mouse(self, key: int) -> None:
        if key in self._mouse_keys:
            self._mouse_keys.remove(key)
            self._send_motion()

    def _update_motion(self) -> None:
        if self._keys or self._mouse_keys:
            self._send_motion()

    def _send_motion(self) -> None:
        if self._ptz is None or self._disconnecting:
            return
        held = self._keys | self._mouse_keys
        speed = self._speed.value()
        vectors = [MOTION_VECTORS[key] for key in held]
        values = tuple(sum(axis) * speed for axis in zip(*vectors)) if vectors else (0, 0, 0, 0)
        self._ptz.command(*values, until=monotonic() + 0.75)

    def _clear_inputs(self) -> None:
        self._keys.clear()
        for key in self._mouse_keys:
            self._motion_buttons[key].setDown(False)
        self._mouse_keys.clear()

    def _stop_motion(self) -> None:
        self._clear_inputs()
        if self._ptz is not None:
            self._ptz.stop()

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self and kind in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide):
            self._stop_motion()
        if kind == QEvent.Type.UngrabMouse:
            for key in tuple(self._mouse_keys):
                if watched is self._motion_buttons[key]:
                    self._release_mouse(key)
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False
        if not isinstance(watched, QWidget) or watched.window() is not self:
            return False
        key = event.key()
        if kind == QEvent.Type.KeyPress and key == Qt.Key.Key_Escape:
            if not event.isAutoRepeat():
                self._stop_motion()
            return True
        if key not in self._motion_buttons:
            return False
        if kind == QEvent.Type.KeyRelease:
            if key in self._keys and not event.isAutoRepeat():
                self._keys.remove(key)
                self._send_motion()
                return True
            return False
        if isinstance(self.focusWidget(), (QLineEdit, QSpinBox, QComboBox)):
            return False
        if self._motion_buttons[key].isEnabled() and not event.modifiers():
            if not event.isAutoRepeat() and key not in self._keys:
                self._keys.add(key)
                self._update_motion()
            return True
        return False

    def _choose_photo_directory(self) -> None:
        self._stop_motion()
        directory = QFileDialog.getExistingDirectory(self, "Carpeta de fotografías", self._photo_directory)
        if directory:
            self._photo_directory = str(Path(directory))
            self._show_photo_directory()
            self._schedule_save()

    def _show_photo_directory(self) -> None:
        text = self._photo_directory or "Carpeta de fotos por seleccionar"
        self._folder_status.setText(text)
        self._folder_status.setToolTip(text)
        self._folder_button.setToolTip(f"Elegir carpeta de fotos\n{text}")

    def _save_photo(self) -> None:
        if self._video is None or self._photo is not None or self._disconnecting:
            return
        if not self._photo_directory:
            self._notice.setText("Elige una carpeta de destino para las fotografías.")
            return
        channel = self._capture_channel.currentData()
        if channel is None:
            channel = self._video.snapshot().channel
        self._photo = self._photo_pool.submit(self._write_photo, self._video, Path(self._photo_directory),
                                             self._host.text().strip(), channel)
        self._capture.setEnabled(False)
        self._notice.setText(f"Capturando fotografía del canal {channel}…")

    @staticmethod
    def _write_photo(video: VideoStream, directory: Path, host: str, channel: int) -> Path:
        if not directory.is_dir():
            raise FileNotFoundError(directory)
        image = video.capture_photo(channel)
        timestamp = datetime.now()
        safe_host = host.replace(":", "-")
        while True:
            stamp = timestamp.strftime("%Y-%m-%d_%H-%M-%S-%f")[:-3]
            path = directory / f"{safe_host}_{channel}_{stamp}.jpg"
            try:
                file = path.open("xb")
            except FileExistsError:
                timestamp += timedelta(milliseconds=1)
                continue
            try:
                with file:
                    file.write(image)
            except OSError:
                path.unlink(missing_ok=True)
                raise
            return path

    def _refresh(self) -> None:
        if self._photo is not None and self._photo.done():
            try:
                path = self._photo.result()
            except CameraVideoError as error:
                self._notice.setText(str(error))
            except (FileNotFoundError, NotADirectoryError):
                self._notice.setText("La carpeta de fotografías ya no está disponible. Elige otra carpeta.")
            except OSError:
                self._notice.setText("No se pudo guardar la fotografía.")
            else:
                self._notice.setText(f"Fotografía guardada en {path}")
            self._photo = None

        if self._disconnecting:
            if not self._video.is_alive() and not self._ptz.is_alive() and self._photo is None:
                self._finish_disconnect()
            return
        if self._video is None:
            return
        video = self._video.snapshot()
        self._video_status.setText(f"Video {video.channel} · {video.status}")
        self._preview.show_frame(video.frame)
        self._show_stats(video.frame, video.fps, video.device)
        self._capture.setEnabled(self._photo is None)

        ptz = self._ptz.snapshot()
        self._ptz_status.setText(f"ISAPI · {ptz.status}")
        if ptz.stop_unconfirmed:
            self._clear_inputs()
        for key, button in self._motion_buttons.items():
            button.setEnabled(self._motion_groups[key] in ptz.available and not ptz.stop_unconfirmed)
        self._stop.setEnabled(bool(ptz.available) or ptz.stop_unconfirmed)

    def _show_stats(self, frame: VideoFrame | None, fps: float | None, device: str | None) -> None:
        resolution = "—"
        if frame is not None:
            width, height = frame.resolution
            resolution = f"{width} × {height}"
        rate = f"{fps:.1f}" if fps is not None else "—"
        self._stats.setText(f"Resolución {resolution}   |   FPS {rate}   |   Decodificador {device or '—'}")

    def _disconnect(self) -> None:
        if self._disconnecting:
            return
        self._disconnecting = True
        self._clear_inputs()
        self._ptz.request_close()
        self._video.request_close()
        self._connect.setEnabled(False)
        self._channel.setEnabled(False)
        self._capture.setEnabled(False)
        self._stop.setEnabled(False)
        for button in self._motion_buttons.values():
            button.setEnabled(False)
        self._preview.show_frame(None)
        self._show_stats(None, None, None)
        self._video_status.setText("Video · Desconectando…")
        self._ptz_status.setText("ISAPI · Deteniendo controles…")

    def _finish_disconnect(self) -> None:
        self._video.close()
        self._ptz.close()
        stop = self._ptz.snapshot()
        self._video = self._ptz = None
        self._disconnecting = False
        if self._closing_window:
            if stop.stop_unconfirmed:
                QMessageBox.warning(self, "Control PTZ", stop.status)
            self.close()
            return
        self._set_connection_fields(True)
        self._channel.setEnabled(True)
        self._connect.setEnabled(True)
        self._connect.setText("Conectar")
        self._video_status.setText("Video · Desconectado")
        self._ptz_status.setText(f"ISAPI · {stop.status if stop.stop_unconfirmed else 'Desconectado'}")
        self._password.setFocus()

    def closeEvent(self, event) -> None:
        if self._video is not None:
            self._closing_window = True
            self._disconnect()
            event.ignore()
            return
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save_preferences()
        self._photo_pool.shutdown(wait=False, cancel_futures=True)
        QApplication.instance().removeEventFilter(self)
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    window = CameraWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
