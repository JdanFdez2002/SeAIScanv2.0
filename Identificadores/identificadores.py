"""Interfaz independiente para identificar y revisar lecturas existentes."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from Interfaz.componentes import confirmar, mensaje
from Configuracion.identificadores import guardar
from Identificadores import Clase, ConfigIdentificadores, MotorIdentificadores, cargar_ocr, exportar_json, revisar


class Importacion(QThread):
    resultado = Signal(object)
    error = Signal(str)

    def __init__(self, ruta, motor, parent):
        super().__init__(parent)
        self.ruta = ruta
        self.motor = motor

    def run(self):
        try:
            candidatos = [c for foto in cargar_ocr(self.ruta) for c in self.motor.analizar_regiones(foto)]
        except Exception as exc:
            self.error.emit(str(exc))
        else:
            self.resultado.emit(candidatos)


def botones_dialogo(dialogo, layout):
    botones = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    botones.accepted.connect(dialogo.accept)
    botones.rejected.connect(dialogo.reject)
    layout.addRow(botones)


def porcentaje(valor):
    return "—" if valor is None else f"{valor:.1%}"


class Ventana(QMainWindow):
    def __init__(self, motor):
        super().__init__()
        self.motor = motor
        self.candidatos = []
        self.revisiones_pendientes = False
        self.trabajo = None
        self.setWindowTitle("SeAIScan, Identificadores")
        self.resize(1100, 760)
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.addWidget(QLabel("Entrada manual"))
        self.entrada = QPlainTextEdit()
        self.entrada.setPlaceholderText("Escriba o pegue una lectura por línea")
        self.entrada.setMaximumHeight(90)
        layout.addWidget(self.entrada)
        acciones = QHBoxLayout()
        layout.addLayout(acciones)
        for etiqueta, accion in (("Analizar texto", self.analizar), ("Abrir resultados OCR…", self.abrir),
                                 ("Configurar patrones…", self.patrones), ("Revisar candidato…", self.revision),
                                 ("Exportar JSON…", self.exportar)):
            boton = QPushButton(etiqueta)
            boton.clicked.connect(accion)
            acciones.addWidget(boton)
        divisor = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(divisor)
        titulos = ("Foto / fuente", "Texto original", "Identificador", "Clase", "Confianza OCR",
                   "Validación", "Motivo")
        self.tabla = QTableWidget(0, len(titulos))
        self.tabla.setHorizontalHeaderLabels(titulos)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla.itemSelectionChanged.connect(self.detalles)
        self.tabla.cellDoubleClicked.connect(lambda *_: self.revision())
        divisor.addWidget(self.tabla)
        self.detalle = QPlainTextEdit()
        self.detalle.setReadOnly(True)
        self.detalle.setPlaceholderText("Seleccione un candidato para ver su validación y evidencias")
        divisor.addWidget(self.detalle)
        divisor.setSizes([400, 200])
        self.statusBar().showMessage("Ingrese una lectura o abra un archivo exportado por OCR.")

    def descartar_revisiones(self):
        if not self.revisiones_pendientes:
            return True
        return confirmar(self, "Revisiones sin exportar", "¿Descartar las revisiones sin exportar?",
                                    defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def analizar(self):
        texto = self.entrada.toPlainText()
        if not texto.strip():
            self.statusBar().showMessage("Ingrese al menos una lectura.")
        elif self.descartar_revisiones():
            self.mostrar(self.motor.analizar_texto(texto))

    def abrir(self):
        ruta, _ = QFileDialog.getOpenFileName(self, "Abrir resultados OCR", "", "Resultados OCR (*.csv *.json)")
        if not ruta or not self.descartar_revisiones():
            return
        self.trabajo = Importacion(Path(ruta), self.motor, self)
        self.trabajo.resultado.connect(self.mostrar)
        self.trabajo.error.connect(self.error_importacion)
        self.trabajo.finished.connect(self.fin_importacion)
        self.centralWidget().setEnabled(False)
        self.statusBar().showMessage(f"Leyendo {Path(ruta).name}…")
        self.trabajo.start()

    def error_importacion(self, mensaje):
        self.statusBar().showMessage("Importación interrumpida.")
        mensaje(self, "Abrir resultados OCR", mensaje)

    def fin_importacion(self):
        self.centralWidget().setEnabled(True)
        self.trabajo.deleteLater()
        self.trabajo = None

    def mostrar(self, candidatos):
        self.candidatos = list(candidatos)
        self.revisiones_pendientes = False
        self.tabla.clearSelection()
        self.detalle.clear()
        self.tabla.setRowCount(len(self.candidatos))
        for i in range(len(self.candidatos)):
            self.actualizar_fila(i)
        for col, ancho in enumerate((145, 145, 155, 115, 105, 175, 340)):
            self.tabla.setColumnWidth(col, ancho)
        if self.candidatos:
            self.tabla.selectRow(0)
        self.statusBar().showMessage(f"{len(self.candidatos)} candidatos.")

    def actualizar_fila(self, i):
        c = self.candidatos[i]
        r = c.revision
        origen = c.evidencias[0].regiones[0]
        valores = (Path(origen.archivo).name or origen.metodo, c.texto_original, r.texto if r else c.texto_normalizado,
                   r.clase if r else c.clase, porcentaje(c.confianza_ocr),
                   "Confirmación manual" if r else c.validacion, r.motivo if r else c.motivo)
        for j, valor in enumerate(valores):
            item = QTableWidgetItem(valor)
            item.setToolTip(origen.archivo if j == 0 else valor)
            self.tabla.setItem(i, j, item)

    def detalles(self):
        i = self.tabla.currentRow()
        if not 0 <= i < len(self.candidatos):
            self.detalle.clear()
            return
        c = self.candidatos[i]
        lineas = [f"{c.texto_normalizado}, {c.clase}, {c.validacion}", c.motivo]
        if c.sugerencias:
            lineas.append("Sugerencias para revisión, " + ", ".join(c.sugerencias))
        if c.revision:
            lineas.append(f"Confirmación manual, {c.revision.texto}, {c.revision.clase}, {c.revision.motivo}")
        for n, e in enumerate(c.evidencias, 1):
            lineas.extend(("", f"Evidencia {n}, {e.texto_original}, {e.reconstruccion or 'Lectura individual'}"))
            for r in e.regiones:
                fuente = [r.archivo, r.metodo, f"Región {r.indice_region + 1}"]
                if r.recorte is not None:
                    fuente.append(f"Recorte {r.recorte + 1} {r.limites}")
                if r.grados is not None:
                    fuente.append(f"{r.grados}°")
                if r.deteccion:
                    fuente.append(f"YOLO {r.deteccion.label} {porcentaje(r.deteccion.confidence)}")
                lineas.append(", ".join(filter(None, fuente)))
                lineas.append(f"{r.texto}   {porcentaje(r.confianza)}   {r.puntos or ''}")
        self.detalle.setPlainText("\n".join(lineas))

    def revision(self):
        i = self.tabla.currentRow()
        if i < 0:
            self.statusBar().showMessage("Seleccione el candidato que desea revisar.")
            return
        c = self.candidatos[i]
        dialogo = QDialog(self)
        dialogo.setWindowTitle("Revisión manual")
        form = QFormLayout(dialogo)
        texto = QLineEdit(c.revision.texto if c.revision else c.texto_normalizado)
        clase = QComboBox()
        clase.addItems([v.value for v in Clase])
        clase.setCurrentText(c.revision.clase if c.revision else c.clase)
        motivo = QLineEdit(c.revision.motivo if c.revision else "")
        form.addRow("Lectura original", QLabel(c.texto_original))
        form.addRow("Texto confirmado", texto)
        form.addRow("Clasificación", clase)
        form.addRow("Motivo de la revisión (opcional)", motivo)
        botones_dialogo(dialogo, form)
        while dialogo.exec():
            try:
                self.candidatos[i] = revisar(c, texto.text(), Clase(clase.currentText()), motivo.text())
            except ValueError as exc:
                mensaje(self, "Revisión manual", str(exc))
                continue
            self.revisiones_pendientes = True
            self.actualizar_fila(i)
            self.detalles()
            break

    def patrones(self):
        dialogo = QDialog(self)
        dialogo.setWindowTitle("Patrones de reconocimiento")
        form = QFormLayout(dialogo)
        form.addRow(QLabel("Introduzca una expresión regular por línea. Se aplicarán al próximo análisis."))
        precintos = QPlainTextEdit("\n".join(self.motor.config.precintos))
        posibles = QPlainTextEdit("\n".join(self.motor.config.precintos_posibles))
        patentes = QPlainTextEdit("\n".join(self.motor.config.patentes))
        form.addRow("Precintos por fabricante", precintos)
        form.addRow("Posibles precintos", posibles)
        form.addRow("Patentes", patentes)
        botones_dialogo(dialogo, form)
        while dialogo.exec():
            try:
                config = ConfigIdentificadores(*(tuple(p.strip() for p in campo.toPlainText().splitlines() if p.strip())
                                                  for campo in (precintos, patentes, posibles)))
                guardar(config)
            except (ValueError, OSError) as exc:
                mensaje(self, "Patrones de reconocimiento", str(exc))
                continue
            self.motor = MotorIdentificadores(config)
            self.statusBar().showMessage("Patrones guardados para el próximo análisis.")
            break

    def exportar(self):
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar resultados", "identificadores.json", "JSON (*.json)")
        if ruta:
            try:
                exportar_json(Path(ruta), self.candidatos)
            except OSError as exc:
                mensaje(self, "Exportar resultados", str(exc))
                return
            self.revisiones_pendientes = False
            self.statusBar().showMessage(f"Resultados guardados en {ruta}")

    def closeEvent(self, evento):
        if self.trabajo is not None:
            self.statusBar().showMessage("Espere a que finalice la importación.")
            evento.ignore()
        elif self.descartar_revisiones():
            evento.accept()
        else:
            evento.ignore()


def main():
    app = QApplication(sys.argv)
    try:
        motor = MotorIdentificadores()
    except (ValueError, TypeError, OSError) as exc:
        mensaje(None, "Configuración de Identificadores", str(exc))
        return 1
    ventana = Ventana(motor)
    ventana.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
