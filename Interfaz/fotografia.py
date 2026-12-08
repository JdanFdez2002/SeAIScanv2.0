"""Inspección visual de una imagen local en su sistema de coordenadas original."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from Interfaz.componentes import boton


class LienzoFoto(QWidget):
    def __init__(self):
        super().__init__()
        self.imagen = QImage()
        self.mensaje = ""
        self.cajas = ()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setToolTip("Rueda para ampliar, arrastre para desplazar. Q gira a la izquierda y E a la derecha.")
        self.restablecer()

    def restablecer(self):
        self.giro = 0
        self.zoom = 1.0
        self.desplazamiento = QPointF()
        self.arrastre = None
        self.update()

    def ajuste(self):
        tamano = self.imagen.size()
        if self.giro % 180:
            tamano.transpose()
        return min(self.width() / tamano.width(), self.height() / tamano.height())

    def original(self):
        if not self.imagen.isNull() and self.ajuste() > 0:
            self.zoom = 1 / self.ajuste()
            self.desplazamiento = QPointF()
            self.update()

    def centro(self):
        return QPointF(self.width() / 2, self.height() / 2)

    def paintEvent(self, evento):
        with QPainter(self) as pintor:
            pintor.fillRect(self.rect(), QColor("#17191b"))
            if self.imagen.isNull():
                pintor.setPen(QColor("#f1f5fb"))
                pintor.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.mensaje)
                return
            pintor.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            pintor.translate(self.centro() + self.desplazamiento)
            escala = self.ajuste() * self.zoom
            pintor.scale(escala, escala)
            pintor.rotate(self.giro)
            pintor.translate(-self.imagen.width() / 2, -self.imagen.height() / 2)
            area = QRectF(self.imagen.rect())
            pintor.drawImage(area, self.imagen, area)
            pintor.setClipRect(area)
            lapiz = QPen(QColor("#35deaa"), 2)
            lapiz.setCosmetic(True)
            pintor.setPen(lapiz)
            for caja in self.cajas:
                pintor.drawRect(caja)

    def wheelEvent(self, evento):
        pasos = evento.angleDelta().y() / 120
        if self.imagen.isNull() or not pasos:
            return super().wheelEvent(evento)
        nuevo = min(64.0, max(1.0, self.zoom * 1.2 ** pasos))
        ancla = evento.position() - self.centro()
        self.desplazamiento = ancla + (self.desplazamiento - ancla) * (nuevo / self.zoom)
        self.zoom = nuevo
        if nuevo == 1:
            self.desplazamiento = QPointF()
        self.update()
        evento.accept()

    def mousePressEvent(self, evento):
        if evento.button() == Qt.MouseButton.LeftButton and self.zoom > 1:
            self.arrastre = evento.position()
        super().mousePressEvent(evento)

    def mouseMoveEvent(self, evento):
        if self.arrastre is not None:
            self.desplazamiento += evento.position() - self.arrastre
            self.arrastre = evento.position()
            self.update()

    def mouseReleaseEvent(self, evento):
        if evento.button() == Qt.MouseButton.LeftButton:
            self.arrastre = None
        super().mouseReleaseEvent(evento)

    def keyPressEvent(self, evento):
        tecla = evento.key()
        if (not self.imagen.isNull() and evento.modifiers() == Qt.KeyboardModifier.NoModifier
                and tecla in (Qt.Key.Key_Q, Qt.Key.Key_E)):
            self.giro = (self.giro + (90 if tecla == Qt.Key.Key_E else -90)) % 360
            self.desplazamiento = QPointF()
            self.update()
            evento.accept()
        else:
            super().keyPressEvent(evento)


class VisorFotografia(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.lienzo = LienzoFoto()
        layout.addWidget(self.lienzo, 1)
        barra = QHBoxLayout()
        for titulo, accion in (("Restablecer vista", self.lienzo.restablecer),
                               ("Tamaño original", self.lienzo.original)):
            control = boton(titulo, accion)
            control.setAutoDefault(False)
            barra.addWidget(control)
        layout.addLayout(barra)

    def cargar(self, imagen, mensaje="", cajas=()):
        self.lienzo.imagen = imagen
        self.lienzo.mensaje = mensaje
        self.lienzo.cajas = cajas
        self.lienzo.restablecer()
