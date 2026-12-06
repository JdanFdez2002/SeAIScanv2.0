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
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from Configuracion.ocr import ConfigOCR, cargar, guardar
from OCR.evaluacion import (
    DATOS, DIFICULTADES, ESTADOS, PARTICIONES, RESULTADOS_CODIGO, Etiqueta, Etiquetas,
    evaluar, exportar, importar_lecturas, resumen,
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

    def __init__(self, motor, trabajos, automatica):
        super().__init__()
        self.motor = motor
        self.trabajos = trabajos
        self.automatica = automatica

    def run(self):
        for ruta, ajustes in self.trabajos:
            if self.isInterruptionRequested():
                break
            try:
                original = leer(ruta)
                if self.automatica:
                    preparada = replace(ajustes, grados=0).aplicar(original)
                    resultado = self.motor.procesar_rotaciones(preparada, forma_original=original.shape)
                else:
                    resultado = self.motor.procesar(ajustes.aplicar(original))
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
        self.etiquetas_importadas = {}
        self.ajustes_importados = {}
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
        }
        for nombre, control in zip(("Partición", "Dificultad", "Resultado"), self.filtros.values(), strict=True):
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
        self.automatica.toggled.connect(self.cambiar_rotacion)
        for senal in (self.rotacion.currentTextChanged, self.gris.toggled, self.binaria.toggled,
                      self.contraste.valueChanged, self.nitidez.valueChanged, self.escala.valueChanged):
            senal.connect(self.editar_imagen)
        for senal in (self.dispositivo.currentTextChanged, self.rec.valueChanged, self.det.valueChanged):
            senal.connect(self.configurar)
        for senal in (self.codigo.textEdited, self.adicionales.textChanged, self.estado.currentTextChanged,
                      self.dificultad.currentTextChanged, self.particion.currentTextChanged):
            senal.connect(self.anotar)
        self.actualizar_metricas()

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
        anterior = self.ajustes[self.actual]
        ajustes = AjustesImagen(int(self.rotacion.currentText()), self.gris.isChecked(),
            self.contraste.value(), self.nitidez.value(), self.escala.value(), self.binaria.isChecked())
        self.ajustes[self.actual] = ajustes
        modos = (False,) if replace(anterior, grados=ajustes.grados) == ajustes else (False, True)
        for automatica in modos:
            clave = self.actual, automatica
            self.resultados.pop(clave, None)
            self.errores.pop(clave, None)
            self.ajustes_importados.pop(clave, None)
        self.mostrar()
        self.actualizar_metricas()

    def cambiar_rotacion(self, automatica):
        self.rotacion.setEnabled(not automatica)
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
        self.ajustes_importados.clear()
        self.mostrar()
        self.actualizar_metricas()

    def mostrar(self):
        automatica = self.automatica.isChecked()
        clave = self.actual, automatica
        resultado = self.resultados.get(clave)
        regiones = resultado.regiones if resultado else ()
        if self.original is not None:
            pixels = self.original if automatica else self.ajustes[self.actual].aplicar(self.original)
            self.despues.mostrar(pixels, regiones)
        if resultado:
            lineas = [f"{resultado.dispositivo} · {resultado.segundos:.3f} s"]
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
            self.salida.setPlainText("\n".join(lineas))
        else:
            self.salida.setPlainText(self.errores.get(clave, "Pendiente"))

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
        clave = ruta, self.automatica.isChecked()
        etiqueta = self.etiqueta(ruta)
        resultado = self.resultados.get(clave)
        fila = evaluar(ruta, etiqueta, resultado, self.errores.get(clave, ""))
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
            item = QListWidgetItem(f'{ruta.name} · {fila["resultado_codigo"]}')
            item.setToolTip(str(ruta))
            item.setData(Qt.ItemDataRole.UserRole, str(ruta))
            self.fotos_evaluadas.addItem(item)
        if self.actual is not None:
            self.mostrar_evaluacion(self.fila(self.actual))

    def mostrar_evaluacion(self, fila):
        lineas = [f'Evaluación por código: {fila["resultado_codigo"]}',
                  f'Coincidencia exacta: {fila["resultado"]}']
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
        self.lote = Lote(self.motor, [(ruta, self.ajustes[ruta]) for ruta in rutas], self.automatica.isChecked())
        self.panel.setEnabled(False)
        self.progreso = 0
        self.total = len(rutas)
        self.statusBar().showMessage(f"Procesando 0/{self.total}")
        self.lote.avance.connect(self.recibir)
        self.lote.finished.connect(self.terminar)
        self.lote.start()

    def recibir(self, ruta, resultado, error):
        self.progreso += 1
        automatica = self.lote.automatica
        clave = ruta, automatica
        self.resultados[clave] = resultado
        self.errores[clave] = error
        self.ajustes_importados[clave] = self.ajustes_csv(ruta, automatica)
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
                      if lectura.resultado is not None or lectura.error or foto not in self.ajustes}
            preprocesamiento = {}
            for foto, lectura in nuevas.items():
                campos = lectura.ajustes
                ajustes = AjustesImagen(
                    grados=int(campos["grados"] or 0), gris=campos["gris"].lower() == "true",
                    contraste=float(campos["contraste"] or 1), nitidez=float(campos["nitidez"] or 0),
                    escala=float(campos["escala"] or 1), binaria=campos["binaria"].lower() == "true")
                if (ajustes.grados not in (0, 90, 180, 270) or not 0.1 <= ajustes.contraste <= 3
                        or not 0 <= ajustes.nitidez <= 3 or not 0.25 <= ajustes.escala <= 3):
                    raise ValueError(f"Ajustes de imagen fuera de rango para {foto}.")
                preprocesamiento[foto] = ajustes
        except (OSError, ValueError, OverflowError) as exc:
            QMessageBox.warning(self, "Importar CSV", str(exc))
            return
        self.etiquetas_importadas.update({foto: lectura.etiqueta for foto, lectura in lecturas.items()})
        for foto, lectura in nuevas.items():
            automatica = lectura.ajustes["rotacion_automatica"].lower() == "true"
            clave = foto, automatica
            self.resultados[clave] = lectura.resultado
            self.errores[clave] = lectura.error
            self.ajustes_importados[clave] = lectura.ajustes
            if automatica and foto in self.ajustes:
                preprocesamiento.pop(foto)
        self.agregar(lecturas)
        self.ajustes.update(preprocesamiento)
        modos = {l.ajustes["rotacion_automatica"].lower() == "true" for l in lecturas.values()}
        if len(modos) == 1:
            self.automatica.setChecked(modos.pop())
        self.seleccionar(self.galeria.currentItem(), None)
        self.actualizar_metricas()
        self.statusBar().showMessage(f"Importadas {len(lecturas)} filas para evaluación.")

    def ajustes_csv(self, ruta, automatica):
        ajustes = asdict(self.ajustes[ruta])
        if automatica:
            ajustes["grados"] = 0
        return dict(ajustes, dispositivo_solicitado=self.config.dispositivo,
                    umbral_deteccion=self.config.deteccion, umbral_reconocimiento=self.config.reconocimiento,
                    rotacion_automatica=automatica)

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
                automatica = self.automatica.isChecked()
                clave = ruta_imagen, automatica
                resultado = self.resultados.get(clave)
                fila["regiones_json"] = json.dumps(
                    [asdict(r) for r in resultado.regiones], ensure_ascii=False) if resultado is not None else ""
                fila["orientaciones_json"] = ""
                if isinstance(resultado, ResultadoRotaciones):
                    fila["orientaciones_json"] = json.dumps(
                        [asdict(o) for o in resultado.orientaciones], ensure_ascii=False)
                base = fila.pop("base", {})
                for campo in ("lectura", "resultado", "resultado_codigo", "ediciones", "segundos",
                              "codigos_reconocidos", "reconocidos_json", "omitidos_json", "error"):
                    fila[f"base_{campo}"] = base.get(campo, "")
                ajustes = self.ajustes_importados.get(clave)
                if ajustes is None:
                    ajustes = self.ajustes_csv(ruta_imagen, automatica)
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
        super().closeEvent(evento)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ventana = Laboratorio()
    ventana.show()
    sys.exit(app.exec())
