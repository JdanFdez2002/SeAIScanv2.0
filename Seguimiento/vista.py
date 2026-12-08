from time import monotonic

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from Compartido.camara import VideoFrame
from Compartido.seguimiento import Detection, DetectionResult


MOTIONS = {
    Qt.Key.Key_W: ("Arriba (W)", "direction", (0, 1, 0, 0), 0, 1, 1),
    Qt.Key.Key_A: ("Izquierda (A)", "direction", (-1, 0, 0, 0), 1, 0, 1),
    Qt.Key.Key_D: ("Derecha (D)", "direction", (1, 0, 0, 0), 1, 2, 1),
    Qt.Key.Key_S: ("Abajo (S)", "direction", (0, -1, 0, 0), 2, 1, 1),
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
        self._foto = None
        self._drawn_rect = QRectF()

    def show_photo(self, imagen: QImage):
        self.show_frame(None)
        self._foto = imagen
        self.update()

    def show_frame(self, frame: VideoFrame | None, result: DetectionResult | None = None,
                   target: Detection | None = None, target_result: DetectionResult | None = None) -> None:
        if self._foto is not None:
            self._foto = None
            self.update()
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
            if self._foto is not None:
                tamano = self._foto.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
                destino = QRectF(0, 0, tamano.width(), tamano.height())
                destino.moveCenter(QRectF(self.rect()).center())
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(destino, self._foto)
                return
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
                label = f"Última posición / {box.label}" if retained else f"{box.label} {box.confidence:.0%}"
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
