from functools import lru_cache
from importlib.resources import files
from string import Template

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

LECTURA_PROTEGIDA = Qt.ItemDataRole.UserRole.value + 1
TEXTO_PROTECCION = "Protegida: Dentro de una inspección"


@lru_cache(maxsize=8)
def _candado(color):
    imagen = QPixmap(16, 16)
    imagen.fill(Qt.GlobalColor.transparent)
    pintor = QPainter(imagen)
    pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
    pintor.setPen(QPen(QColor(color), 1.5))
    pintor.drawArc(QRectF(5, 2, 6, 8), 0, 180 * 16)
    pintor.drawRoundedRect(QRectF(3, 6, 10, 8), 1.5, 1.5)
    pintor.drawPoint(8, 10)
    pintor.end()
    icono = QIcon()
    icono.addPixmap(imagen, QIcon.Mode.Normal)
    icono.addPixmap(imagen, QIcon.Mode.Selected)
    return icono


class LecturaProtegida(QStyledItemDelegate):
    def __init__(self, tabla, columna_codigo):
        super().__init__(tabla)
        self.columna_codigo = columna_codigo

    def initStyleOption(self, opcion, indice):
        super().initStyleOption(opcion, indice)
        if not indice.data(LECTURA_PROTEGIDA):
            return
        oscuro = opcion.palette.color(QPalette.ColorRole.Base).lightness() < 128
        opcion.backgroundBrush = QBrush(QColor("#413A23" if oscuro else "#FFF3C7"))
        if indice.column() == self.columna_codigo:
            seleccionada = bool(opcion.state & QStyle.StateFlag.State_Selected)
            rol = QPalette.ColorRole.HighlightedText if seleccionada else QPalette.ColorRole.Text
            opcion.icon = _candado(opcion.palette.color(rol).name())
            opcion.decorationSize = QSize(14, 14)
            opcion.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration


def aplicar_tema(oscuro):
    colores = (
        dict(fondo="#10151F", panel="#1C2534", control="#28364A", entrada="#141D2A", texto="#F1F5FB",
             suave="#B9C7D8", borde="#405069", marca="#51BDE8", hover="#31445C", presionado="#18293C",
             apagado="#8191A7", alerta="#FF9AA6", riesgo="#43252D", foco="#8DDBFF",
             alterno="#202D3E", seleccion="#087DAB", texto_seleccion="#FFFFFF", acento="#087DAB",
             acento_hover="#066D96", acento_presionado="#054E70", texto_acento="#FFFFFF",
             riesgo_hover="#943342", riesgo_presionado="#64242E", texto_riesgo="#FFFFFF")
        if oscuro else
        dict(fondo="#F3F4F6", panel="#FFFFFF", control="#F5F6F7", entrada="#FFFFFF", texto="#18212C",
             suave="#424F5E", borde="#ABB5C2", marca="#176984", hover="#E6EDF2", presionado="#D2E0EA",
             apagado="#586575", alerta="#852438", riesgo="#FFF0F2", foco="#145B78",
             alterno="#F5F7F9", seleccion="#D3E8F5", texto_seleccion="#102D40", acento="#075E7C",
             acento_hover="#064E67", acento_presionado="#043C50", texto_acento="#FFFFFF",
             riesgo_hover="#FADCE2", riesgo_presionado="#F3C5CF", texto_riesgo="#71192B"))
    app = QApplication.instance()
    app.setStyleSheet("")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if oscuro else Qt.ColorScheme.Light)
    paleta = app.style().standardPalette()
    roles = {"Window": "fondo", "WindowText": "texto", "Base": "entrada", "AlternateBase": "alterno",
             "Text": "texto", "Button": "control", "ButtonText": "texto", "Highlight": "seleccion",
             "HighlightedText": "texto_seleccion", "PlaceholderText": "suave", "ToolTipBase": "panel",
             "ToolTipText": "texto", "Link": "foco", "Light": "panel", "Midlight": "hover",
             "Mid": "borde", "Dark": "apagado", "Shadow": "texto"}
    for rol, clave in roles.items():
        paleta.setColor(getattr(QPalette.ColorRole, rol), QColor(colores[clave]))
    for rol in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        paleta.setColor(QPalette.ColorGroup.Disabled, rol, QColor(colores["apagado"]))
    app.setPalette(paleta)
    hoja = files("Interfaz").joinpath("estilo.qss").read_text(encoding="utf8")
    app.setStyleSheet(Template(hoja).substitute(colores))


def etiqueta(texto, rol="detalle"):
    label = QLabel(texto)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("rol", rol)
    label.setWordWrap(True)
    return label


def boton(texto, accion):
    b = QPushButton(texto)
    b.clicked.connect(lambda: accion())
    return b


def mensaje(padre, titulo, texto, botones=QMessageBox.StandardButton.Ok, *, defaultButton=None):
    dialogo = QMessageBox(QMessageBox.Icon.NoIcon, titulo, texto, botones, padre)
    if defaultButton is not None:
        dialogo.setDefaultButton(defaultButton)
    return QMessageBox.StandardButton(dialogo.exec())


def confirmar(padre, titulo, texto, *, defaultButton=None):
    return mensaje(padre, titulo, texto, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                   defaultButton=defaultButton)


def texto_estado(texto):
    return (texto or "").replace(" · ", ", ")


def tarjeta():
    frame = QFrame()
    frame.setProperty("tarjeta", True)
    return frame


def desplazable(contenido):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(contenido)
    return scroll


class Seccion(QWidget):
    """Encabezado de anchura completa con activación por ratón y teclado."""
    def __init__(self, titulo, descripcion, abierta=False):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.cabecera = QPushButton()
        self.cabecera.setCheckable(True)
        self.cabecera.setAccessibleName(titulo)
        self.cabecera.setAccessibleDescription(descripcion)
        self.cabecera.setProperty("cabecera", True)
        self.cabecera.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cabecera.setMinimumHeight(62 if descripcion else 40)
        fila = QHBoxLayout(self.cabecera)
        fila.setContentsMargins(14, 3, 14, 3)
        textos = QVBoxLayout()
        textos.setSpacing(0)
        textos.addWidget(etiqueta(titulo, "cabecera"))
        if descripcion:
            textos.addWidget(etiqueta(descripcion))
        fila.addLayout(textos, 1)
        for label in self.cabecera.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.cabecera)
        self.contenido = QWidget()
        layout.addWidget(self.contenido)
        self.cabecera.toggled.connect(self.contenido.setVisible)
        self.cabecera.setChecked(abierta)
        self.contenido.setVisible(abierta)
