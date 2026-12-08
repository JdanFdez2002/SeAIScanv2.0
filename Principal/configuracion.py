from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from Configuracion import camara, captura, identificadores, ocr, registros, seguimiento
from Compartido.camara import DecoderPreference
from Interfaz.componentes import Seccion, desplazable, etiqueta, mensaje

CATEGORIAS = {
    "Cámara": "Conexión, decodificación de vídeo y velocidad PTZ.",
    "Seguimiento": "Movimiento, anticipación y estabilidad del objetivo.",
    "Detección YOLO": "Dispositivo, resolución y detección en directo.",
    "Captura": "Inspección, recorte y límites de captura automática.",
    "OCR": "Dispositivo y umbrales de lectura de texto.",
    "Identificadores": "Patrones de patentes y precintos.",
    "Almacenamiento": "Ubicación de los registros y evidencias operativas.",
    "Apariencia y controles": "Tema, posición de los paneles y controles manuales.",
}


class Preferencias(QWidget):
    def __init__(self, ajustes, aplicar):
        super().__init__()
        self.ajustes = ajustes
        self.aplicar = aplicar
        self.lectores = {}
        layout = QVBoxLayout(self)
        layout.addWidget(etiqueta("Configuración", "titulo"))
        pagina = QWidget()
        self.categorias = QVBoxLayout(pagina)
        layout.addWidget(desplazable(pagina), 1)
        self.camara = camara.load_camera_settings()
        self.seguimiento = seguimiento.load_tracking_settings()
        self.captura = captura.load_capture_settings()
        self.ocr = ocr.cargar()
        self.ids = identificadores.cargar()
        self.seccion("Cámara")
        self.campo(self.camara, "host", "Dirección IP")
        self.campo(self.camara, "username", "Usuario")
        self.campo(self.camara, "http_port", "Puerto HTTP", (1, 65535))
        self.campo(self.camara, "rtsp_port", "Puerto RTSP", (1, 65535))
        self.campo(self.camara, "decoder", "Decodificación", list(DecoderPreference))
        self.campo(self.camara, "speed", "Velocidad manual PTZ", (1, 100))
        self.seccion("Seguimiento")
        for campo, titulo, opciones in [
            ("near_speed", "Velocidad cercana", (1, 100)), ("far_speed", "Velocidad lejana", (1, 100)),
            ("prediction_ms", "Anticipación (ms)", seguimiento.PREDICTION_RANGE_MS),
            ("focus_settle_ms", "Espera de enfoque (ms)", seguimiento.FOCUS_SETTLE_RANGE_MS),
            ("maximum_closeup", "Acercamiento máximo", None), ("regional_search", "Búsqueda regional", None),
        ]:
            self.campo(self.seguimiento, campo, titulo, opciones)
        self.seccion("Detección YOLO")
        self.campo(self.seguimiento, "detection_enabled", "Detectar en vídeo")
        self.campo(self.seguimiento, "device", "Dispositivo", list(seguimiento.INFERENCE_DEVICES))
        self.campo(self.seguimiento, "fp16", "Permitir FP16")
        self.campo(self.seguimiento, "confidence", "Umbral en vídeo (%)", (1, 100))
        self.campo(self.seguimiento, "inference_size", "Resolución en vídeo", list(seguimiento.INFERENCE_SIZES))
        self.seccion("Captura")
        self.abrir_inspeccion = QCheckBox("Iniciar inspección con la primera captura")
        self.abrir_inspeccion.setChecked(ajustes.value("abrir_inspeccion", True, type=bool))
        self.form.addRow(self.abrir_inspeccion)
        self.campo(self.captura, "confidence", "Umbral en fotografía (%)", (1, 100))
        self.campo(self.captura, "inference_size", "Resolución en fotografía", list(seguimiento.INFERENCE_SIZES))
        self.campo(self.captura, "margin", "Margen de recorte (%)", captura.MARGIN_RANGE)
        self.espera = self.numero("Espera entre intentos (s)", "espera", 5, 1, 3600)
        self.limite = self.numero("Intentos por objetivo", "limite", 3, 1, 100)
        self.seccion("OCR")
        self.campo(self.ocr, "dispositivo", "Dispositivo", ["automática", "CUDA", "CPU"])
        self.campo(self.ocr, "deteccion", "Umbral de detección")
        self.campo(self.ocr, "reconocimiento", "Umbral de reconocimiento")
        self.seccion("Identificadores")
        self.campo(self.ids, "precintos", "Patrones de precinto, uno por línea")
        self.campo(self.ids, "precintos_posibles", "Patrones de posibles precintos, uno por línea")
        self.campo(self.ids, "patentes", "Patrones de patente, uno por línea")
        self.seccion("Almacenamiento")
        self.ruta = QLineEdit(str(registros.cargar()))
        self.form.addRow("Carpeta de operación", self.ruta)
        elegir = QPushButton("Elegir carpeta…")
        elegir.clicked.connect(self.elegir)
        self.form.addRow(elegir)
        self.seccion("Apariencia y controles")
        self.tema = QComboBox()
        self.tema.addItems(["Oscuro", "Claro"])
        self.tema.setCurrentText(ajustes.value("tema", "Oscuro"))
        self.form.addRow("Tema", self.tema)
        self.tema.currentTextChanged.connect(self.cambiar_tema)
        self.distribucion = QComboBox()
        self.distribucion.addItems(["Al costado", "Debajo del vídeo"])
        self.distribucion.setCurrentText(ajustes.value("panel_inspeccion", "Al costado"))
        self.form.addRow("Panel de inspección", self.distribucion)
        self.form.addRow(QLabel("Vídeo con foco, W A S D para mover, I/K zoom, J/L enfoque, Esc detener"))
        guardar = QPushButton("Guardar preferencias")
        guardar.setObjectName("primario")
        self.categorias.addStretch()
        guardar.clicked.connect(self.guardar)
        layout.addWidget(guardar)

    def cambiar_tema(self, nombre):
        self.ajustes.setValue("tema", nombre)
        self.aplicar()

    def seccion(self, nombre):
        descripcion = CATEGORIAS[nombre]
        seccion = Seccion(nombre, descripcion, abierta=nombre == "Cámara")
        self.categorias.addWidget(seccion)
        self.form = QFormLayout(seccion.contenido)
        self.form.setContentsMargins(42, 10, 18, 16)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

    def numero(self, titulo, clave, valor, minimo, maximo):
        widget = QSpinBox()
        widget.setRange(minimo, maximo)
        widget.setValue(int(self.ajustes.value(clave, valor)))
        self.form.addRow(titulo, widget)
        return widget

    def campo(self, config, nombre, titulo, opciones=None):
        valor = getattr(config, nombre)
        if isinstance(opciones, list):
            w = QComboBox()
            for item in opciones:
                w.addItem(str(item), item)
            w.setCurrentText(str(valor))
            leer = w.currentData
        elif isinstance(valor, bool):
            w = QCheckBox()
            w.setChecked(valor)
            leer = w.isChecked
        elif isinstance(valor, int):
            w = QSpinBox()
            w.setRange(*opciones)
            w.setValue(valor)
            leer = w.value
        elif isinstance(valor, float):
            w = QDoubleSpinBox()
            w.setRange(0, 1)
            w.setSingleStep(0.01)
            w.setValue(valor)
            leer = w.value
        elif isinstance(valor, tuple):
            w = QPlainTextEdit("\n".join(valor))
            leer = lambda: tuple(s.strip() for s in w.toPlainText().splitlines() if s.strip())
        else:
            w = QLineEdit(valor)
            leer = w.text
        self.form.addRow(titulo, w)
        self.lectores.setdefault(config, {})[nombre] = leer

    def elegir(self):
        ruta = QFileDialog.getExistingDirectory(self, "Almacén operativo", self.ruta.text())
        if ruta:
            self.ruta.setText(ruta)

    def guardar(self):
        try:
            valores = [replace(config, **{k: f() for k, f in self.lectores[config].items()})
                       for config in (self.camara, self.seguimiento, self.captura, self.ocr, self.ids)]
            actual = camara.load_camera_settings()
            valores[0] = replace(valores[0], channel=actual.channel, capture_channel=actual.capture_channel)
            ruta = Path(self.ruta.text().strip())
            if not ruta.is_absolute() or ruta.resolve() == (registros.RAIZ / "Datos/Laboratorio").resolve():
                raise ValueError("Seleccione una carpeta absoluta de operación.")
            for escribir, valor in zip((camara.save_camera_settings, seguimiento.save_tracking_settings,
                                        captura.save_capture_settings, ocr.guardar, identificadores.guardar), valores):
                escribir(valor)
            registros.guardar(ruta)
            for clave, valor in (("tema", self.tema.currentText()), ("panel_inspeccion", self.distribucion.currentText()),
                                 ("abrir_inspeccion", self.abrir_inspeccion.isChecked()),
                                 ("espera", self.espera.value()),
                                 ("limite", self.limite.value())):
                self.ajustes.setValue(clave, valor)
            self.aplicar()
            mensaje(self, "Preferencias", "Preferencias guardadas. Reinicie Principal para aplicar todos los ajustes de motores y almacenamiento.")
        except (ValueError, OSError) as exc:
            mensaje(self, "Preferencias", str(exc))
