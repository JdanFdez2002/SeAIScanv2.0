"""Punto de entrada del laboratorio independiente."""
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from Configuracion.captura import CaptureSettings, load_capture_settings, save_capture_settings
from Configuracion.ocr import ConfigOCR, cargar, guardar
from Configuracion.seguimiento import INFERENCE_SIZES
from OCR.coordinador import COMPARATIVO, METODOS, ORIGINAL, CoordinadorOCR, ProcesamientoFoto, trasladar
from OCR.evaluacion import (
    DATOS, DIFICULTADES, ESTADOS, PARTICIONES, RESULTADOS_CODIGO, Etiqueta, Etiquetas,
    efecto_recorte, evaluar, exportar, importar_lecturas, resumen,
)
from OCR.imagenes import AjustesImagen, leer
from OCR.motor import MotorRapidOCR
from OCR.rotaciones import ResultadoRotaciones

DATASET = Path(__file__).resolve().parents[2] / "DatasetOCR"
EXTENSIONES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


class Visor(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#22292d"))

    def mostrar(self, pixels, regiones=(), detecciones=()):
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
        lapiz.setColor(QColor("#ffbf58"))
        for d in detecciones:
            escena.addRect(d.x1, d.y1, d.x2 - d.x1, d.y2 - d.y1, lapiz)
        escena.setSceneRect(0, 0, w, h)
        self.fitInView(escena.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, evento):
        factor = 1.25 if evento.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)


class Lote(QThread):
    avance = Signal(object, object, str)

    def __init__(self, coordinador, trabajos, automatica, metodo, captura):
        super().__init__()
        self.coordinador = coordinador
        self.trabajos = trabajos
        self.automatica = automatica
        self.metodo = metodo
        self.captura = captura

    def run(self):
        for ruta, ajustes in self.trabajos:
            if self.isInterruptionRequested():
                break
            try:
                resultado = self.coordinador.procesar(ruta, self.metodo, ajustes,
                                                       automatica=self.automatica, captura=self.captura)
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


def ajustes_desde_campos(campos):
    return AjustesImagen(
        grados=int(campos["grados"] or 0), gris=str(campos["gris"]).lower() == "true",
        contraste=float(campos["contraste"] or 1), nitidez=float(campos["nitidez"] or 0),
        escala=float(campos["escala"] or 1), binaria=str(campos["binaria"]).lower() == "true")


def regiones_en_vista(regiones, grados, original, preparada):
    alto, ancho = preparada.shape[:2]
    if grados in (90, 270):
        alto, ancho = ancho, alto
    sx, sy = ancho / original.shape[1], alto / original.shape[0]

    def proyectar(x, y):
        x, y = (x + 0.5) * sx - 0.5, (y + 0.5) * sy - 0.5
        if grados == 90:
            return alto - 1 - y, x
        if grados == 180:
            return ancho - 1 - x, alto - 1 - y
        if grados == 270:
            return y, ancho - 1 - x
        return x, y

    return tuple(replace(r, puntos=tuple(proyectar(x, y) for x, y in r.puntos)) for r in regiones)


class Laboratorio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SeAIScan · Laboratorio OCR")
        self.resize(1380, 820)
        self.etiquetas = Etiquetas()
        self.config = cargar()
        self.motor = None
        self.coordinador = None
        try:
            self.captura_config = load_capture_settings()
        except (OSError, ValueError) as exc:
            self.captura_config = CaptureSettings()
            self.statusBar().showMessage(f"Configuración de Captura: {exc}")
        self.lote = None
        self.cierre_pendiente = False
        self.ajustes = {}
        self.resultados = {}
        self.errores = {}
        self.etiquetas_importadas = {}
        self.ajustes_resultados = {}
        self.actual = None
        self.original = None
        self.cargando = False
        self.informe_visible = None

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
        self.metodo = opciones(METODOS)
        form.addRow("Método", self.metodo)
        self.rotacion = opciones(["0", "90", "180", "270"])
        self.automatica = QCheckBox()
        form.addRow("Rotación automática", self.automatica)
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
        self.confianza_yolo = QSpinBox()
        self.confianza_yolo.setRange(1, 100)
        self.confianza_yolo.setValue(self.captura_config.confidence)
        self.resolucion_yolo = opciones(tuple(map(str, INFERENCE_SIZES)))
        self.resolucion_yolo.setCurrentText(str(self.captura_config.inference_size))
        self.margen_recorte = QSpinBox()
        self.margen_recorte.setRange(0, 100)
        self.margen_recorte.setValue(self.captura_config.margin)
        form.addRow("Confianza YOLO (%)", self.confianza_yolo)
        form.addRow("Resolución YOLO", self.resolucion_yolo)
        form.addRow("Margen por lado (%)", self.margen_recorte)
        self.inspeccion = QComboBox()
        form.addRow("Inspeccionar", self.inspeccion)
        self.salida = QPlainTextEdit()
        self.salida.setReadOnly(True)
        form.addRow(self.salida)

        dataset = QWidget()
        form = QFormLayout(dataset)
        lateral.addTab(dataset, "Dataset")
        self.codigo = QLineEdit()
        self.adicionales = QPlainTextEdit()
        self.adicionales.setPlaceholderText("Un código por línea")
        self.adicionales.setMaximumHeight(75)
        self.estado = opciones(ESTADOS)
        self.dificultad = opciones(DIFICULTADES)
        self.particion = opciones(PARTICIONES)
        for nombre, control in (("Código principal", self.codigo), ("Códigos adicionales", self.adicionales),
                                ("Estado", self.estado),
                                ("Dificultad", self.dificultad), ("Partición", self.particion)):
            form.addRow(nombre, control)
        self.evaluacion_actual = QLabel()
        self.evaluacion_actual.setTextFormat(Qt.TextFormat.PlainText)
        self.evaluacion_actual.setWordWrap(True)
        form.addRow(self.evaluacion_actual)
        for particion in PARTICIONES:
            boton = QPushButton(f"Procesar {particion.lower()}")
            boton.clicked.connect(lambda checked=False, p=particion: self.iniciar(p))
            form.addRow(boton)

        evaluacion = QWidget()
        lateral.addTab(evaluacion, "Evaluación")
        columna = QVBoxLayout(evaluacion)
        filtros = QFormLayout()
        columna.addLayout(filtros)
        self.filtros = {
            "particion": opciones(("Todas", *PARTICIONES)),
            "dificultad": opciones(("Todas", *DIFICULTADES)),
            "resultado_codigo": opciones(("Todos", *RESULTADOS_CODIGO)),
            "efecto": opciones(("Todos", "Mejora", "Empeora", "Mixto", "Sin cambio", "Foto completa", "Sin evaluar")),
        }
        for nombre, control in zip(("Partición", "Dificultad", "Resultado", "Efecto del recorte"),
                                   self.filtros.values(), strict=True):
            filtros.addRow(nombre, control)
            control.currentTextChanged.connect(self.actualizar_metricas)
        self.metricas = QPlainTextEdit()
        self.metricas.setReadOnly(True)
        columna.addWidget(self.metricas, 2)
        self.fotos_evaluadas = QListWidget()
        self.fotos_evaluadas.itemActivated.connect(self.abrir_foto_evaluada)
        columna.addWidget(self.fotos_evaluadas, 1)
        acciones_csv = QHBoxLayout()
        columna.addLayout(acciones_csv)
        for titulo, accion in (("Importar CSV", self.importar_csv), ("Exportar CSV", self.csv)):
            boton = QPushButton(titulo)
            boton.clicked.connect(accion)
            acciones_csv.addWidget(boton)

        self.galeria.currentItemChanged.connect(self.seleccionar)
        self.automatica.toggled.connect(self.cambiar_modo)
        self.metodo.currentTextChanged.connect(self.cambiar_modo)
        self.inspeccion.currentIndexChanged.connect(self.mostrar)
        for senal in (self.confianza_yolo.valueChanged, self.resolucion_yolo.currentTextChanged,
                      self.margen_recorte.valueChanged):
            senal.connect(self.configurar_captura)
        for senal in (self.rotacion.currentTextChanged, self.gris.toggled, self.binaria.toggled,
                      self.contraste.valueChanged, self.nitidez.valueChanged, self.escala.valueChanged):
            senal.connect(self.editar_imagen)
        for senal in (self.dispositivo.currentTextChanged, self.rec.valueChanged, self.det.valueChanged):
            senal.connect(self.configurar)
        for senal in (self.codigo.textEdited, self.adicionales.textChanged, self.estado.currentTextChanged,
                      self.dificultad.currentTextChanged, self.particion.currentTextChanged):
            senal.connect(self.anotar)
        self.cambiar_modo()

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
            item = QListWidgetItem(ruta.name)
            if ruta.is_file():
                lector = QImageReader(str(ruta))
                lector.setScaledSize(lector.size().scaled(72, 54, Qt.AspectRatioMode.KeepAspectRatio))
                item.setIcon(QIcon(QPixmap.fromImage(lector.read())))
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
        e = self.etiqueta(self.actual)
        self.cargando = True
        try:
            self.rotacion.setCurrentText(str(a.grados))
            self.gris.setChecked(a.gris)
            self.contraste.setValue(a.contraste)
            self.nitidez.setValue(a.nitidez)
            self.escala.setValue(a.escala)
            self.binaria.setChecked(a.binaria)
            self.codigo.setText(e.codigo)
            self.adicionales.setPlainText("\n".join(e.adicionales))
            self.estado.setCurrentText(e.estado)
            self.dificultad.setCurrentText(e.dificultad)
            self.particion.setCurrentText(e.particion)
            self.original = None
            self.antes.scene().clear()
            self.despues.scene().clear()
            if self.actual.is_file():
                self.original = leer(self.actual)
                self.antes.mostrar(self.original)
            else:
                self.statusBar().showMessage(f"Fotografía no disponible: {self.actual}")
        except Exception as exc:
            self.statusBar().showMessage(str(exc))
        finally:
            self.cargando = False
        self.mostrar()
        self.mostrar_evaluacion(self.fila(self.actual))

    def editar_imagen(self):
        if self.cargando or self.actual is None:
            return
        self.ajustes[self.actual] = AjustesImagen(int(self.rotacion.currentText()), self.gris.isChecked(),
            self.contraste.value(), self.nitidez.value(), self.escala.value(), self.binaria.isChecked())
        self.mostrar()

    def cambiar_modo(self):
        metodo = self.metodo.currentText()
        self.rotacion.setEnabled(not self.automatica.isChecked())
        for control in (self.confianza_yolo, self.resolucion_yolo, self.margen_recorte):
            control.setEnabled(metodo != ORIGINAL)
        filtro = self.filtros["efecto"]
        filtro.setEnabled(metodo == COMPARATIVO)
        if metodo != COMPARATIVO:
            filtro.setCurrentIndex(0)
        self.mostrar()
        self.actualizar_metricas()

    def configurar_captura(self):
        self.captura_config = CaptureSettings(self.confianza_yolo.value(),
                                              int(self.resolucion_yolo.currentText()),
                                              self.margen_recorte.value())
        try:
            save_capture_settings(self.captura_config)
        except OSError as exc:
            self.statusBar().showMessage(f"No se pudo guardar la configuración de Captura: {exc}")

    def configurar(self):
        config = ConfigOCR(self.dispositivo.currentText(), self.rec.value(), self.det.value())
        guardar(config)
        if self.motor is not None:
            self.motor.configurar(config)
        self.config = config
    def clave(self, ruta):
        return ruta, self.automatica.isChecked(), self.metodo.currentText()

    def mostrar(self):
        clave = self.clave(self.actual)
        automatica, metodo = clave[1:]
        informe = self.resultados.get(clave)
        recortes = informe.recortes.recortes if informe and informe.recortes else ()
        if informe is not self.informe_visible:
            self.informe_visible = informe
            bloqueado = self.inspeccion.blockSignals(True)
            self.inspeccion.clear()
            if informe is not None:
                self.inspeccion.addItem("Original" if metodo == ORIGINAL else "YOLO + OCR · combinado")
                if metodo == COMPARATIVO:
                    self.inspeccion.addItem("Original · OCR directo", -1)
                for i, recorte in enumerate(recortes):
                    d = recorte.deteccion
                    titulo = f"{i + 1}. {d.label} · {d.confidence:.1%}" if d else "Foto completa · sin detecciones"
                    self.inspeccion.addItem(titulo, i)
            self.inspeccion.blockSignals(bloqueado)
            self.inspeccion.setEnabled(self.inspeccion.count() > 1)

        indice = self.inspeccion.currentData()
        ver_original = metodo == ORIGINAL or indice == -1
        recorte = recortes[indice] if indice is not None and indice >= 0 else None
        resultado, error = None, self.errores.get(clave, "")
        if informe is not None:
            if recorte is not None:
                resultado, error = recorte.resultado, recorte.error
            elif ver_original:
                resultado, error = informe.original, informe.error_original
            else:
                resultado, error = informe.recortes, informe.error_recortes
        regiones = resultado.regiones if resultado else ()
        if self.original is not None:
            cajas = tuple(r.deteccion for r in recortes if r.deteccion is not None)
            self.antes.mostrar(self.original, detecciones=cajas)
            pixels = self.original
            if recorte is not None:
                x1, y1, x2, y2 = recorte.limites
                alto, ancho = self.original.shape[:2]
                if 0 <= x1 < x2 <= ancho and 0 <= y1 < y2 <= alto:
                    pixels = self.original[y1:y2, x1:x2].copy()
                    regiones = trasladar(regiones, -x1, -y1)
            elif ver_original and not automatica:
                campos = self.ajustes_resultados.get(clave)
                ajustes = ajustes_desde_campos(campos) if informe and campos else self.ajustes[self.actual]
                pixels = ajustes.aplicar(self.original)
                if informe and informe.coordenadas_originales:
                    regiones = regiones_en_vista(regiones, ajustes.grados, self.original, pixels)
            self.despues.mostrar(pixels, regiones)

        lineas = []
        if informe is not None:
            if informe.segundos_deteccion is not None:
                lineas.append(f"Detección YOLO · {informe.segundos_deteccion:.3f} s · {informe.dispositivo_yolo or '—'}")
            if informe.segundos_captura is not None:
                lineas.append(f"Detección y preparación · {informe.segundos_captura:.3f} s")
            if informe.segundos_ocr is not None:
                lineas.append(f"Reconocimiento total · {informe.segundos_ocr:.3f} s")
            if informe.segundos_total is not None:
                lineas.append(f"Procesamiento total · {informe.segundos_total:.3f} s")
            if informe.respaldo:
                lineas.append("Sin detecciones · se usó la foto completa")
            if recorte is None and not ver_original:
                lineas.extend(f"Recorte {i}: {r.error}" for i, r in enumerate(recortes, 1) if r.error)
        if error:
            lineas.append(error)
        if resultado:
            if resultado.dispositivo:
                lineas.append(f"OCR de la vista · {resultado.dispositivo} · {resultado.segundos:.3f} s")
            lineas.extend(f"{r.confianza:.1%}   {r.texto}" for r in regiones)
            if not regiones:
                lineas.append("Sin lectura")
            if isinstance(resultado, ResultadoRotaciones):
                for lectura in resultado.orientaciones:
                    lineas.append(f"\n{lectura.grados}° · {lectura.segundos:.3f} s")
                    lineas.extend(f"{r.confianza:.1%}   {r.texto}" for r in lectura.regiones)
                    if lectura.error:
                        lineas.append(lectura.error)
                    elif not lectura.regiones:
                        lineas.append("Sin lectura")
        self.salida.setPlainText("\n".join(lineas) or "Pendiente")

    def anotar(self):
        if self.actual is None or self.cargando:
            return
        self.etiquetas.guardar(self.actual, Etiqueta(self.codigo.text(), self.dificultad.currentText(),
                               self.estado.currentText(), self.particion.currentText(),
                               tuple(c for c in self.adicionales.toPlainText().split("\n") if c.strip())))
        self.actualizar_metricas()

    def etiqueta(self, ruta):
        return self.etiquetas.leer(ruta, self.etiquetas_importadas.get(ruta))

    def fila(self, ruta):
        clave = self.clave(ruta)
        metodo = clave[2]
        etiqueta = self.etiqueta(ruta)
        informe = self.resultados.get(clave) or ProcesamientoFoto()
        resultado = informe.original if metodo == ORIGINAL else informe.recortes
        error = informe.error_original if metodo == ORIGINAL else informe.error_recortes
        fila = evaluar(ruta, etiqueta, resultado, error or self.errores.get(clave, ""))
        fila["efecto"] = "Sin evaluar"
        if metodo == COMPARATIVO:
            fila["original"] = evaluar(ruta, etiqueta, informe.original, informe.error_original)
            fila["efecto"] = efecto_recorte(fila["original"], fila, informe.respaldo)
        if isinstance(resultado, ResultadoRotaciones):
            fila["base"] = evaluar(ruta, etiqueta, resultado.base, resultado.orientaciones[0].error)
        return fila

    def filtrar(self, filas):
        activos = {campo: control.currentText() for campo, control in self.filtros.items()
                   if control.currentIndex() > 0}
        return [fila for fila in filas if all(fila[campo] == valor for campo, valor in activos.items())]

    def actualizar_metricas(self):
        filas = self.filtrar([self.fila(ruta) for ruta in self.ajustes])
        def bloque(titulo, grupo):
            texto = titulo + "\n" + resumen(grupo)
            if self.metodo.currentText() == COMPARATIVO:
                pares = [f for f in grupo if f["segundos"] is not None and not f["error"]
                         and f["original"]["segundos"] is not None and not f["original"]["error"]]
                texto = f"{titulo} · {len(pares)}/{len(grupo)} pares\nOriginal\n" + resumen(
                    [f["original"] for f in pares]) + "\nYOLO + OCR\n" + resumen(pares)
            comparables = [f for f in grupo if "base" in f and not f["base"]["error"]]
            if comparables:
                texto += ("\n\nComparación en las mismas fotos\n"
                          "0° sin rotación automática\n" + resumen([f["base"] for f in comparables]) +
                          "\nRotación automática\n" + resumen(comparables))
            return texto

        bloques = [bloque("Total filtrado", filas)]
        for particion in PARTICIONES:
            grupo = [f for f in filas if f["particion"] == particion]
            if not grupo:
                continue
            bloques.append(bloque(particion, grupo))
            for dificultad in DIFICULTADES:
                nivel = [f for f in grupo if f["dificultad"] == dificultad]
                if nivel:
                    bloques.append(bloque(f"{particion} · {dificultad}", nivel))
        self.metricas.setPlainText("\n\n".join(bloques))
        self.fotos_evaluadas.clear()
        for fila in filas:
            ruta = Path(fila["archivo"])
            estado = fila["efecto"] if "original" in fila else fila["resultado_codigo"]
            item = QListWidgetItem(f"{ruta.name} · {estado}")
            item.setToolTip(str(ruta))
            item.setData(Qt.ItemDataRole.UserRole, str(ruta))
            self.fotos_evaluadas.addItem(item)
        if self.actual is not None:
            self.mostrar_evaluacion(self.fila(self.actual))

    def mostrar_evaluacion(self, fila):
        lineas = [f'Evaluación por código: {fila["resultado_codigo"]}',
                  f'Coincidencia exacta: {fila["resultado"]}']
        if "original" in fila:
            lineas.insert(0, f'Efecto del recorte: {fila["efecto"]} · Original: {fila["original"]["resultado_codigo"]}')
        for campo, titulo in (("reconocidos_json", "Reconocidos"), ("omitidos_json", "Omitidos")):
            codigos = json.loads(fila[campo])
            if codigos:
                lineas.append(f"{titulo}: {', '.join(codigos)}")
        self.evaluacion_actual.setText("\n".join(lineas))

    def abrir_foto_evaluada(self, item):
        ruta = item.data(Qt.ItemDataRole.UserRole)
        for indice in range(self.galeria.count()):
            foto = self.galeria.item(indice)
            if foto.data(Qt.ItemDataRole.UserRole) == ruta:
                self.galeria.setCurrentItem(foto)
                break

    def iniciar(self, modo):
        if self.lote is not None or self.actual is None:
            return
        rutas = list(self.ajustes)
        if modo == "actual":
            rutas = [self.actual]
        elif modo == "selección":
            rutas = [Path(i.data(Qt.ItemDataRole.UserRole)) for i in self.galeria.selectedItems()]
        elif modo in PARTICIONES:
            rutas = [ruta for ruta in rutas if self.etiqueta(ruta).particion == modo]
        rutas = [ruta for ruta in rutas if ruta not in self.etiquetas_importadas or ruta.is_file()]
        if not rutas:
            self.statusBar().showMessage("No hay fotografías disponibles para procesar.")
            return
        if self.motor is None:
            self.motor = MotorRapidOCR(self.config)
            self.coordinador = CoordinadorOCR(self.motor)
        self.lote = Lote(self.coordinador, [(ruta, self.ajustes[ruta]) for ruta in rutas],
                         self.automatica.isChecked(), self.metodo.currentText(), self.captura_config)
        self.panel.setEnabled(False)
        self.progreso = 0
        self.total = len(rutas)
        self.statusBar().showMessage(f"Procesando 0/{self.total}")
        self.lote.avance.connect(self.recibir)
        self.lote.finished.connect(self.terminar)
        self.lote.start()

    def recibir(self, ruta, resultado, error):
        self.progreso += 1
        automatica, metodo = self.lote.automatica, self.lote.metodo
        clave = ruta, automatica, metodo
        self.resultados[clave] = resultado
        self.errores[clave] = error
        self.ajustes_resultados[clave] = self.ajustes_csv(ruta, automatica, metodo)
        if ruta == self.actual:
            self.mostrar()
            self.mostrar_evaluacion(self.fila(ruta))
        detalle = error
        if resultado is not None:
            detalle = " · ".join(e for e in (resultado.error_original, resultado.error_recortes) if e)
        self.statusBar().showMessage(f"Procesadas {self.progreso}/{self.total} · {ruta.name} {detalle}")

    def terminar(self):
        self.panel.setEnabled(True)
        self.lote.deleteLater()
        self.lote = None
        if self.cierre_pendiente:
            self.close()
        else:
            self.actualizar_metricas()

    def importar_csv(self):
        if self.lote is not None:
            self.statusBar().showMessage("Espera a que termine el lote para importar resultados.")
            return
        ruta, _ = QFileDialog.getOpenFileName(self, "Importar lecturas OCR", str(DATOS), "CSV (*.csv)")
        if not ruta:
            return
        try:
            lecturas = importar_lecturas(Path(ruta))
            nuevas = {foto: lectura for foto, lectura in lecturas.items()
                      if lectura.procesamiento is not None or lectura.resultado is not None
                      or lectura.error or foto not in self.ajustes}
            preprocesamiento = {}
            for foto, lectura in nuevas.items():
                campos = lectura.ajustes
                ajustes = ajustes_desde_campos(campos)
                if (ajustes.grados not in (0, 90, 180, 270) or not 0.1 <= ajustes.contraste <= 3
                        or not 0 <= ajustes.nitidez <= 3 or not 0.25 <= ajustes.escala <= 3):
                    raise ValueError(f"Ajustes de imagen fuera de rango para {foto}.")
                if foto not in self.ajustes:
                    preprocesamiento[foto] = ajustes
        except (OSError, ValueError, OverflowError) as exc:
            QMessageBox.warning(self, "Importar CSV", str(exc))
            return
        self.etiquetas_importadas.update({foto: lectura.etiqueta for foto, lectura in lecturas.items()})
        for foto, lectura in nuevas.items():
            automatica = lectura.ajustes["rotacion_automatica"].lower() == "true"
            metodo = lectura.ajustes["metodo"] or ORIGINAL
            clave = foto, automatica, metodo
            informe = lectura.procesamiento
            if informe is None and lectura.resultado is not None:
                informe = ProcesamientoFoto(original=lectura.resultado, coordenadas_originales=automatica)
            self.resultados[clave] = informe
            self.errores[clave] = lectura.error
            self.ajustes_resultados[clave] = dict(lectura.ajustes, metodo=metodo)
        self.agregar(lecturas)
        self.ajustes.update(preprocesamiento)
        modos = {(l.ajustes["rotacion_automatica"].lower() == "true", l.ajustes["metodo"] or ORIGINAL)
                 for l in lecturas.values()}
        if len(modos) == 1:
            automatica, metodo = modos.pop()
            self.automatica.setChecked(automatica)
            self.metodo.setCurrentText(metodo)
        self.seleccionar(self.galeria.currentItem(), None)
        self.actualizar_metricas()
        self.statusBar().showMessage(f"Importadas {len(lecturas)} filas para evaluación.")

    def ajustes_csv(self, ruta, automatica, metodo):
        ajustes = asdict(self.ajustes[ruta])
        if automatica:
            ajustes["grados"] = 0
        captura = self.captura_config if metodo != ORIGINAL else None
        return dict(ajustes, dispositivo_solicitado=self.config.dispositivo,
                    umbral_deteccion=self.config.deteccion, umbral_reconocimiento=self.config.reconocimiento,
                    rotacion_automatica=automatica, metodo=metodo,
                    confianza_yolo=captura.confidence if captura else "",
                    resolucion_yolo=captura.inference_size if captura else "",
                    margen_recorte=captura.margin if captura else "")

    def csv(self):
        filas = self.filtrar([self.fila(ruta) for ruta in self.ajustes])
        if not filas:
            self.statusBar().showMessage("No hay filas que coincidan con los filtros.")
            return
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar evaluación", str(DATOS / "evaluacion.ocr.csv"),
                                              "Resultados OCR (*.ocr.csv)")
        if ruta:
            destino = Path(ruta)
            if not destino.name.lower().endswith(".ocr.csv"):
                destino = destino.with_suffix(".ocr.csv")
                if destino.exists() and QMessageBox.question(self, "Exportar", f"¿Reemplazar {destino}?") != QMessageBox.StandardButton.Yes:
                    return
            for fila in filas:
                ruta_imagen = Path(fila["archivo"])
                clave = self.clave(ruta_imagen)
                automatica, metodo = clave[1:]
                informe = self.resultados.get(clave)
                resultado = None
                if informe is not None:
                    resultado = informe.original if metodo == ORIGINAL else informe.recortes
                fila["procesamiento_json"] = json.dumps(asdict(informe), ensure_ascii=False) if informe else ""
                fila["segundos_deteccion_yolo"] = informe.segundos_deteccion if informe else None
                fila["segundos_deteccion_recorte"] = informe.segundos_captura if informe else None
                fila["segundos_ocr_total"] = informe.segundos_ocr if informe else None
                fila["segundos_total"] = informe.segundos_total if informe else None
                fila["foto_completa_sin_detecciones"] = informe.respaldo if informe else None
                fila["dispositivo_yolo"] = informe.dispositivo_yolo if informe else ""
                fila["regiones_json"] = json.dumps(
                    [asdict(r) for r in resultado.regiones], ensure_ascii=False) if resultado is not None else ""
                fila["orientaciones_json"] = ""
                if isinstance(resultado, ResultadoRotaciones):
                    fila["orientaciones_json"] = json.dumps(
                        [asdict(o) for o in resultado.orientaciones], ensure_ascii=False)
                base = fila.pop("base", {})
                original = fila.pop("original", {})
                campos = ("lectura", "resultado", "resultado_codigo", "ediciones", "segundos",
                          "codigos_reconocidos", "reconocidos_json", "omitidos_json", "error")
                for prefijo, evaluacion in (("base", base), ("original", original)):
                    for campo in campos:
                        fila[f"{prefijo}_{campo}"] = evaluacion.get(campo, "")
                ajustes = self.ajustes_resultados.get(clave)
                if ajustes is None:
                    ajustes = self.ajustes_csv(ruta_imagen, automatica, metodo)
                fila.update(ajustes)
            try:
                exportar(destino, filas)
            except OSError as exc:
                QMessageBox.warning(self, "Exportar CSV", str(exc))
                return
            self.statusBar().showMessage(f"Exportado a {destino}")

    def closeEvent(self, evento):
        if self.lote is not None:
            self.cierre_pendiente = True
            self.lote.requestInterruption()
            self.statusBar().showMessage("Finalizando la imagen en curso antes de cerrar…")
            evento.ignore()
            return
        self.etiquetas.db.close()
        if self.coordinador is not None:
            self.coordinador.cerrar()
        super().closeEvent(evento)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ventana = Laboratorio()
    ventana.show()
    sys.exit(app.exec())
