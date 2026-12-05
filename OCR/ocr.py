"""Punto de entrada del laboratorio independiente."""
import json
import sys
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from Configuracion.ocr import ConfigOCR, cargar, guardar
from OCR.evaluacion import (
    DATOS, DIFICULTADES, ESTADOS, PARTICIONES, Etiqueta, Etiquetas, evaluar, exportar, resumen,
)
from OCR.imagenes import AjustesImagen, leer
from OCR.motor import MotorRapidOCR

DATASET = Path(__file__).resolve().parents[2] / "DatasetOCR"
EXTENSIONES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


class Visor(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#22292d"))

    def mostrar(self, pixels, regiones=()):
        escena = self.scene()
        escena.clear()
        h, w = pixels.shape[:2]
        imagen = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
        escena.addPixmap(QPixmap.fromImage(imagen))
        lapiz = QPen(QColor("#00eda6"))
        lapiz.setCosmetic(True)
        lapiz.setWidth(2)
        for region in regiones:
            escena.addPolygon(QPolygonF([QPointF(x, y) for x, y in region.puntos]), lapiz)
        escena.setSceneRect(0, 0, w, h)
        self.fitInView(escena.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, evento):
        factor = 1.25 if evento.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)


class Lote(QThread):
    avance = Signal(object, object, str)

    def __init__(self, motor, trabajos):
        super().__init__()
        self.motor = motor
        self.trabajos = trabajos

    def run(self):
        for ruta, ajustes in self.trabajos:
            if self.isInterruptionRequested():
                break
            try:
                resultado = self.motor.procesar(ajustes.aplicar(leer(ruta)))
                self.avance.emit(ruta, resultado, "")
            except Exception as exc:
                self.avance.emit(ruta, None, str(exc) or type(exc).__name__)


def opciones(valores):
    caja = QComboBox()
    caja.addItems(valores)
    return caja


def numero(minimo, maximo, inicial):
    caja = QDoubleSpinBox()
    caja.setRange(minimo, maximo)
    caja.setSingleStep(0.05)
    caja.setValue(inicial)
    return caja


class Laboratorio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SeAIScan · Laboratorio OCR")
        self.resize(1380, 820)
        self.etiquetas = Etiquetas()
        self.config = cargar()
        self.motor = None
        self.lote = None
        self.cierre_pendiente = False
        self.ajustes = {}
        self.resultados = {}
        self.errores = {}
        self.actual = None
        self.original = None
        self.cargando = False

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        barra = QHBoxLayout()
        layout.addLayout(barra)
        for titulo, accion in (("Abrir imágenes", self.archivos), ("Abrir carpeta", self.carpeta),
                               ("Abrir DatasetOCR", lambda: self.agregar_carpeta(DATASET)),
                               ("Procesar actual", lambda: self.iniciar("actual")),
                               ("Procesar selección", lambda: self.iniciar("selección")),
                               ("Procesar galería", lambda: self.iniciar("galería"))):
            boton = QPushButton(titulo)
            boton.clicked.connect(accion)
            barra.addWidget(boton)

        cuerpo = QSplitter()
        layout.addWidget(cuerpo)
        self.galeria = QListWidget()
        self.galeria.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.galeria.setIconSize(QSize(72, 54))
        cuerpo.addWidget(self.galeria)
        self.vistas = QSplitter()
        cuerpo.addWidget(self.vistas)
        self.antes, self.despues = Visor(), Visor()
        for titulo, visor in (("Original", self.antes), ("Procesada · regiones OCR", self.despues)):
            widget = QWidget()
            columna = QVBoxLayout(widget)
            columna.addWidget(QLabel(titulo))
            columna.addWidget(visor)
            self.vistas.addWidget(widget)

        lateral = QTabWidget()
        cuerpo.addWidget(lateral)
        cuerpo.setSizes([190, 810, 380])
        self.panel = QWidget()
        form = QFormLayout(self.panel)
        lateral.addTab(self.panel, "Reconocimiento")
        self.rotacion = opciones(["0", "90", "180", "270"])
        self.gris, self.binaria = QCheckBox(), QCheckBox()
        self.contraste = numero(0.1, 3, 1)
        self.nitidez = numero(0, 3, 0)
        self.escala = numero(0.25, 3, 1)
        for nombre, control in (("Rotación (°)", self.rotacion), ("Grises", self.gris),
                                ("Contraste", self.contraste), ("Nitidez", self.nitidez),
                                ("Escala", self.escala), ("Binarización Otsu", self.binaria)):
            form.addRow(nombre, control)
        self.dispositivo = opciones(["automática", "CUDA", "CPU"])
        self.dispositivo.setCurrentText(self.config.dispositivo)
        self.rec = numero(0, 1, self.config.reconocimiento)
        self.det = numero(0, 1, self.config.deteccion)
        form.addRow("Dispositivo", self.dispositivo)
        form.addRow("Umbral reconocimiento", self.rec)
        form.addRow("Umbral detección", self.det)
        self.salida = QPlainTextEdit()
        self.salida.setReadOnly(True)
        form.addRow(self.salida)

        dataset = QWidget()
        form = QFormLayout(dataset)
        lateral.addTab(dataset, "Dataset")
        self.codigo = QLineEdit()
        self.estado = opciones(ESTADOS)
        self.dificultad = opciones(DIFICULTADES)
        self.particion = opciones(PARTICIONES)
        for nombre, control in (("Código verdadero", self.codigo), ("Estado", self.estado),
                                ("Dificultad", self.dificultad), ("Partición", self.particion)):
            form.addRow(nombre, control)
        self.metricas = QLabel()
        self.metricas.setWordWrap(True)
        form.addRow(self.metricas)
        for particion in PARTICIONES:
            boton = QPushButton(f"Procesar {particion.lower()}")
            boton.clicked.connect(lambda checked=False, p=particion: self.iniciar(p))
            form.addRow(boton)
        boton = QPushButton("Exportar resultados CSV")
        boton.clicked.connect(self.csv)
        form.addRow(boton)

        self.galeria.currentItemChanged.connect(self.seleccionar)
        for senal in (self.rotacion.currentTextChanged, self.gris.toggled, self.binaria.toggled,
                      self.contraste.valueChanged, self.nitidez.valueChanged, self.escala.valueChanged):
            senal.connect(self.editar_imagen)
        for senal in (self.dispositivo.currentTextChanged, self.rec.valueChanged, self.det.valueChanged):
            senal.connect(self.configurar)
        for senal in (self.codigo.textEdited, self.estado.currentTextChanged,
                      self.dificultad.currentTextChanged, self.particion.currentTextChanged):
            senal.connect(self.anotar)

    def archivos(self):
        rutas, _ = QFileDialog.getOpenFileNames(self, "Abrir imágenes", "",
                    "Imágenes (*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp)")
        self.agregar(map(Path, rutas))

    def carpeta(self):
        carpeta = QFileDialog.getExistingDirectory(self, "Carpeta de fotografías")
        if carpeta:
            self.agregar_carpeta(Path(carpeta))

    def agregar_carpeta(self, carpeta):
        if not carpeta.is_dir():
            QMessageBox.warning(self, "Dataset", f"No se encuentra {carpeta}")
            return
        self.agregar(sorted(p for p in carpeta.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONES))

    def agregar(self, rutas):
        for ruta in rutas:
            ruta = ruta.resolve()
            if ruta in self.ajustes:
                continue
            self.ajustes[ruta] = AjustesImagen()
            lector = QImageReader(str(ruta))
            lector.setScaledSize(lector.size().scaled(72, 54, Qt.AspectRatioMode.KeepAspectRatio))
            item = QListWidgetItem(QIcon(QPixmap.fromImage(lector.read())), ruta.name)
            item.setToolTip(str(ruta))
            item.setData(Qt.ItemDataRole.UserRole, str(ruta))
            self.galeria.addItem(item)
        if self.actual is None and self.galeria.count():
            self.galeria.setCurrentRow(0)
        self.actualizar_metricas()

    def seleccionar(self, item, anterior):
        if item is None:
            return
        self.actual = Path(item.data(Qt.ItemDataRole.UserRole))
        a = self.ajustes[self.actual]
        e = self.etiquetas.leer(self.actual)
        self.cargando = True
        try:
            self.rotacion.setCurrentText(str(a.grados))
            self.gris.setChecked(a.gris)
            self.contraste.setValue(a.contraste)
            self.nitidez.setValue(a.nitidez)
            self.escala.setValue(a.escala)
            self.binaria.setChecked(a.binaria)
            self.codigo.setText(e.codigo)
            self.estado.setCurrentText(e.estado)
            self.dificultad.setCurrentText(e.dificultad)
            self.particion.setCurrentText(e.particion)
            self.original = None
            self.antes.scene().clear()
            self.despues.scene().clear()
            self.original = leer(self.actual)
            self.antes.mostrar(self.original)
        except Exception as exc:
            self.statusBar().showMessage(str(exc))
        finally:
            self.cargando = False
        self.mostrar()

    def editar_imagen(self):
        if self.cargando or self.actual is None:
            return
        self.ajustes[self.actual] = AjustesImagen(int(self.rotacion.currentText()), self.gris.isChecked(),
            self.contraste.value(), self.nitidez.value(), self.escala.value(), self.binaria.isChecked())
        self.resultados.pop(self.actual, None)
        self.errores.pop(self.actual, None)
        self.mostrar()
        self.actualizar_metricas()

    def configurar(self):
        config = ConfigOCR(self.dispositivo.currentText(), self.rec.value(), self.det.value())
        guardar(config)
        if self.motor is not None:
            self.motor.configurar(config)
        self.config = config
        self.resultados.clear()
        self.errores.clear()
        self.mostrar()
        self.actualizar_metricas()

    def mostrar(self):
        resultado = self.resultados.get(self.actual)
        regiones = resultado.regiones if resultado else ()
        if self.original is not None:
            self.despues.mostrar(self.ajustes[self.actual].aplicar(self.original), regiones)
        if resultado:
            lineas = [f"{resultado.dispositivo} · {resultado.segundos:.3f} s"]
            lineas.extend(f"{r.confianza:.1%}   {r.texto}" for r in regiones)
            if not regiones:
                lineas.append("Sin lectura")
            self.salida.setPlainText("\n".join(lineas))
        else:
            self.salida.setPlainText(self.errores.get(self.actual, "Pendiente"))

    def anotar(self):
        if self.actual is None or self.cargando:
            return
        self.etiquetas.guardar(self.actual, Etiqueta(self.codigo.text(), self.dificultad.currentText(),
                               self.estado.currentText(), self.particion.currentText()))
        self.actualizar_metricas()

    def filas(self):
        return [evaluar(p, self.etiquetas.leer(p), self.resultados.get(p), self.errores.get(p, ""))
                for p in self.ajustes]

    def actualizar_metricas(self):
        filas = self.filas()
        self.metricas.setText("\n\n".join(particion + "\n" + resumen(
            [f for f in filas if f["particion"] == particion]) for particion in PARTICIONES))

    def iniciar(self, modo):
        if self.lote is not None or self.actual is None:
            return
        rutas = list(self.ajustes)
        if modo == "actual":
            rutas = [self.actual]
        elif modo == "selección":
            rutas = [Path(i.data(Qt.ItemDataRole.UserRole)) for i in self.galeria.selectedItems()]
        elif modo in PARTICIONES:
            rutas = [ruta for ruta in rutas if self.etiquetas.leer(ruta).particion == modo]
        if not rutas:
            return
        if self.motor is None:
            self.motor = MotorRapidOCR(self.config)
        self.lote = Lote(self.motor, [(ruta, self.ajustes[ruta]) for ruta in rutas])
        self.panel.setEnabled(False)
        self.progreso = 0
        self.total = len(rutas)
        self.statusBar().showMessage(f"Procesando 0/{self.total}")
        self.lote.avance.connect(self.recibir)
        self.lote.finished.connect(self.terminar)
        self.lote.start()

    def recibir(self, ruta, resultado, error):
        self.progreso += 1
        self.resultados[ruta] = resultado
        self.errores[ruta] = error
        if ruta == self.actual:
            self.mostrar()
        self.actualizar_metricas()
        self.statusBar().showMessage(f"Procesadas {self.progreso}/{self.total} · {ruta.name} {error}")

    def terminar(self):
        self.panel.setEnabled(True)
        self.lote.deleteLater()
        self.lote = None
        if self.cierre_pendiente:
            self.close()

    def csv(self):
        filas = self.filas()
        if not filas:
            return
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar evaluación", str(DATOS / "evaluacion.ocr.csv"),
                                              "Resultados OCR (*.ocr.csv)")
        if ruta:
            destino = Path(ruta)
            if not destino.name.lower().endswith(".ocr.csv"):
                destino = destino.with_suffix(".ocr.csv")
                if destino.exists() and QMessageBox.question(self, "Exportar", f"¿Reemplazar {destino}?") != QMessageBox.StandardButton.Yes:
                    return
            for fila, (ruta_imagen, ajustes) in zip(filas, self.ajustes.items(), strict=True):
                resultado = self.resultados.get(ruta_imagen)
                fila["regiones_json"] = json.dumps(
                    [asdict(r) for r in resultado.regiones], ensure_ascii=False) if resultado else ""
                fila.update(asdict(ajustes), dispositivo_solicitado=self.config.dispositivo,
                            umbral_deteccion=self.config.deteccion,
                            umbral_reconocimiento=self.config.reconocimiento)
            exportar(destino, filas)
            self.statusBar().showMessage(f"Exportado a {destino}")

    def closeEvent(self, evento):
        if self.lote is not None:
            self.cierre_pendiente = True
            self.lote.requestInterruption()
            self.statusBar().showMessage("Finalizando la imagen en curso antes de cerrar…")
            evento.ignore()
            return
        self.etiquetas.db.close()
        super().closeEvent(evento)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ventana = Laboratorio()
    ventana.show()
    sys.exit(app.exec())
