"""Formularios y visor de evidencias de la interfaz independiente."""
import json
from datetime import datetime

from PySide6.QtCore import QDate, QDateTime, Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from Compartido.identificadores import Clase, Validacion
from Registros.motor import ESTADOS, IMAGENES


def fecha_local(texto):
    return datetime.fromisoformat(texto).astimezone().strftime("%d/%m/%Y %H:%M:%S") if texto else ""


def combo(valores, actual=None):
    widget = QComboBox()
    widget.addItems(list(valores))
    if actual is not None:
        widget.setCurrentText(actual)
    return widget


def botones(dialogo, aceptar="Aceptar"):
    caja = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    caja.button(QDialogButtonBox.StandardButton.Ok).setText(aceptar)
    caja.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    caja.accepted.connect(dialogo.accept)
    caja.rejected.connect(dialogo.reject)
    return caja


def tabla(columnas, multiple=False, *, clase=QTableWidget):
    vista = clase(0, len(columnas))
    vista.setHorizontalHeaderLabels(columnas)
    vista.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    modos = QAbstractItemView.SelectionMode
    vista.setSelectionMode(modos.ExtendedSelection if multiple else modos.SingleSelection)
    vista.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    vista.setAlternatingRowColors(True)
    vista.verticalHeader().hide()
    return vista


def llenar(vista, filas):
    vista.setRowCount(0)
    vista.setRowCount(len(filas))
    for i, valores in enumerate(filas):
        for j, valor in enumerate(valores):
            vista.setItem(i, j, QTableWidgetItem(str(valor) if valor is not None else ""))
    vista.resizeColumnsToContents()


def seleccion(vista):
    return [int(vista.item(i.row(), 0).text()) for i in vista.selectionModel().selectedRows()]


def imagen_local(parent):
    formatos = " ".join(f"*{ext}" for ext in sorted(IMAGENES))
    return QFileDialog.getOpenFileName(parent, "Seleccionar imagen", "", f"Imágenes ({formatos})")[0]


class Manual(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Ingresar lectura")
        form = QFormLayout(self)
        self.pendiente = QCheckBox("Guardar para completar el código después")
        form.addRow(self.pendiente)
        self.original = QLineEdit()
        self.motivo = QLineEdit()
        self.normalizado = QLineEdit()
        self.normalizado.setPlaceholderText("Se usará el original en mayúsculas")
        self.tipo = combo(Clase, Clase.DESCONOCIDO)
        self.validacion = combo(Validacion, Validacion.REVISION)
        self.confianza = QDoubleSpinBox()
        self.confianza.setRange(-0.01, 1)
        self.confianza.setSingleStep(0.01)
        self.confianza.setSpecialValueText("Sin dato")
        self.confianza.setValue(-0.01)
        self.fecha = QDateTimeEdit(QDateTime.currentDateTime())
        self.fecha.setCalendarPopup(True)
        self.fecha.setDisplayFormat("dd/MM/yyyy HH:mm:ss")
        for etiqueta, campo in (("Texto original", self.original), ("Texto normalizado", self.normalizado),
                                ("Tipo", self.tipo), ("Validación", self.validacion),
                                ("Confianza OCR", self.confianza), ("Fecha y hora local", self.fecha)):
            form.addRow(etiqueta, campo)
        form.addRow("Motivo del fallo", self.motivo)
        self.motivo.setPlaceholderText("Por ejemplo, código ilegible en la foto")
        self.motivo.setEnabled(False)
        self.pendiente.toggled.connect(self.motivo.setEnabled)
        self.pendiente.toggled.connect(self.normalizado.setDisabled)
        self.pendiente.toggled.connect(self.validacion.setDisabled)
        self.adjuntos = {}
        for rol in ("foto", "recorte"):
            boton = QPushButton("Seleccionar archivo…")
            boton.clicked.connect(lambda _, r=rol, b=boton: self.elegir(r, b))
            form.addRow(rol.capitalize(), boton)
        form.addRow(botones(self, "Guardar"))

    def elegir(self, rol, boton):
        ruta = imagen_local(self)
        if ruta:
            self.adjuntos[rol] = ruta
            boton.setText(ruta)

    def valores(self):
        confianza = self.confianza.value()
        datos = dict(tipo=self.tipo.currentText(), confianza=confianza if confianza >= 0 else None,
                     fecha=self.fecha.dateTime().toPython(), **self.adjuntos)
        if self.pendiente.isChecked():
            return dict(datos, motivo=self.motivo.text(), texto_original=self.original.text(),
                        foto=self.adjuntos.get("foto"))
        return dict(datos, original=self.original.text(), normalizado=self.normalizado.text() or None,
                    validacion=self.validacion.currentText())


class Filtros(QDialog):
    def __init__(self, f, parent):
        super().__init__(parent)
        self.setWindowTitle("Filtrar historial")
        form = QFormLayout(self)
        self.desde = self.fecha(form, "Desde", f.desde)
        self.hasta = self.fecha(form, "Hasta", f.hasta)
        self.tipo = combo(["Todos", *Clase], f.tipo)
        self.validacion = combo(["Todas", *Validacion], f.validacion)
        self.estado = combo(["Todos", *ESTADOS], f.estado)
        self.asociacion = combo(["Todas", "Vinculadas", "Pendientes"],
                                {True: "Vinculadas", False: "Pendientes", None: "Todas"}[f.vinculada])
        for etiqueta, widget in (("Tipo", self.tipo), ("Validación", self.validacion),
                                 ("Estado", self.estado), ("Asociación", self.asociacion)):
            form.addRow(etiqueta, widget)
        self.minimo = self.confianza(form, "Confianza mínima", f.confianza_min)
        self.maximo = self.confianza(form, "Confianza máxima", f.confianza_max)
        form.addRow(botones(self, "Aplicar"))

    def fecha(self, form, etiqueta, valor):
        activar = QCheckBox(etiqueta)
        campo = QDateEdit(QDate(valor.year, valor.month, valor.day) if valor else QDate.currentDate())
        campo.setDisplayFormat("dd/MM/yyyy")
        campo.setCalendarPopup(True)
        activar.setChecked(valor is not None)
        campo.setEnabled(activar.isChecked())
        activar.toggled.connect(campo.setEnabled)
        form.addRow(activar, campo)
        return campo

    def confianza(self, form, etiqueta, valor):
        campo = QDoubleSpinBox()
        campo.setRange(-0.01, 1)
        campo.setSingleStep(0.01)
        campo.setSpecialValueText("Cualquiera")
        campo.setValue(-0.01 if valor is None else valor)
        form.addRow(etiqueta, campo)
        return campo

    def valores(self):
        return dict(desde=self.desde.date().toPython() if self.desde.isEnabled() else None,
                    hasta=self.hasta.date().toPython() if self.hasta.isEnabled() else None,
                    tipo=self.tipo.currentText() if self.tipo.currentIndex() else None,
                    validacion=self.validacion.currentText() if self.validacion.currentIndex() else None,
                    estado=self.estado.currentText() if self.estado.currentIndex() else None,
                    vinculada=(None, True, False)[self.asociacion.currentIndex()],
                    confianza_min=self.minimo.value() if self.minimo.value() >= 0 else None,
                    confianza_max=self.maximo.value() if self.maximo.value() >= 0 else None)


class Correccion(QDialog):
    def __init__(self, lectura, parent):
        super().__init__(parent)
        pendiente = lectura["codigo_pendiente"]
        accion = "Completar código" if pendiente else "Corregir lectura"
        self.setWindowTitle(f"{accion}, {lectura['id']}")
        form = QFormLayout(self)
        original = QLineEdit(lectura["texto_original"])
        original.setReadOnly(True)
        form.addRow("Texto original", original)
        if pendiente:
            form.addRow("Motivo del fallo", QLabel(lectura["motivo_fallo"]))
        self.codigo = QLineEdit(lectura["codigo"])
        self.tipo = combo(Clase, lectura["tipo"])
        self.motivo = QLineEdit("Ingreso manual del código" if pendiente else "")
        form.addRow("Código vigente", self.codigo)
        form.addRow("Tipo", self.tipo)
        form.addRow("Motivo", self.motivo)
        form.addRow(botones(self, "Guardar código" if pendiente else "Guardar corrección"))


def texto_solo(texto):
    area = QPlainTextEdit()
    area.setReadOnly(True)
    area.setPlainText(texto)
    return area


def texto_historial(eventos):
    lineas = []
    for e in eventos:
        lineas.append(f"{fecha_local(e['instante'])}, {e['accion']}")
        for etiqueta, campo in (("Antes", "anterior"), ("Después", "posterior")):
            if e[campo] is not None:
                lineas.append(f"  {etiqueta}: {json.dumps(e[campo], ensure_ascii=False)}")
        if e["motivo"]:
            lineas.append(f"  Motivo: {e['motivo']}")
        lineas.append("")
    return "\n".join(lineas)


class Detalle(QDialog):
    def __init__(self, motor, lectura, parent):
        super().__init__(parent)
        codigo = lectura["codigo"] or "Código pendiente"
        self.setWindowTitle(f"Lectura {lectura['id']}, {codigo}")
        self.resize(820, 610)
        layout = QVBoxLayout(self)
        cabecera = texto_solo("\n".join([
            f"Original: {lectura['texto_original']}    Normalizado: {lectura['texto_normalizado']}",
            f"Código vigente: {codigo}    Tipo: {lectura['tipo']}    Estado: {lectura['estado']}",
            f"Modo: {lectura['modo']}    Origen: {lectura['origen']}",
            f"Validación de origen: {lectura['validacion']}    Confianza OCR: {lectura['confianza_ocr'] if lectura['confianza_ocr'] is not None else 'Sin dato'}",
            f"Fecha de {lectura['origen_fecha']}: {fecha_local(lectura['instante'])}",
            *([f"Motivo del fallo: {lectura['motivo_fallo']}"] if lectura["motivo_fallo"] else []),
        ]))
        cabecera.setMaximumHeight(145)
        layout.addWidget(cabecera)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        tabs.addTab(VisorEvidencias(motor, lectura["evidencias"]), "Fotografías y recortes")
        tabs.addTab(texto_solo(texto_historial(lectura["historial"])), "Historial")
        if lectura["candidato"]:
            tabs.addTab(texto_solo(json.dumps(lectura["candidato"], ensure_ascii=False, indent=2)),
                        "Resultado de Identificadores")


class VisorEvidencias(QWidget):
    def __init__(self, motor, evidencias, parent=None):
        super().__init__(parent)
        self.motor = motor
        self.evidencias = evidencias
        pagina = QVBoxLayout(self)
        self.lista = QComboBox()
        for e in self.evidencias:
            limites = f", {e['limites']}" if e["limites"] else ""
            falta = "" if e["ruta"] else ", archivo ausente"
            self.lista.addItem(f"{e['rol'].capitalize()}, {e['nombre']}{limites}{falta}")
        pagina.addWidget(self.lista)
        self.completa = QCheckBox("Tamaño original")
        pagina.addWidget(self.completa)
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.imagen = QLabel()
        self.scroll.setWidget(self.imagen)
        pagina.addWidget(self.scroll)
        self.lista.currentIndexChanged.connect(self.cargar)
        self.completa.toggled.connect(self.escalar)
        self.pixmap = QPixmap()
        self.cargar(self.lista.currentIndex())

    def cargar(self, indice):
        self.pixmap = QPixmap()
        mensaje = "La lectura no tiene fotografías adjuntas."
        if indice >= 0:
            e = self.evidencias[indice]
            mensaje = "La fotografía de origen no estaba disponible al guardar la lectura."
            if e["ruta"]:
                reader = QImageReader(str(self.motor.ruta_evidencia(e["ruta"])))
                reader.setAutoTransform(True)
                imagen = reader.read()
                mensaje = reader.errorString()
                if not imagen.isNull() and e["limites"]:
                    x, y, derecha, abajo = e["limites"]
                    if derecha <= imagen.width() and abajo <= imagen.height():
                        imagen = imagen.copy(x, y, derecha - x, abajo - y)
                    else:
                        mensaje = "Los límites del recorte exceden el tamaño de la fotografía."
                        imagen = QImage()
                self.pixmap = QPixmap.fromImage(imagen)
        if self.pixmap.isNull():
            self.imagen.setText(mensaje)
            self.imagen.adjustSize()
        else:
            self.escalar()

    def escalar(self):
        if self.pixmap.isNull():
            return
        pixmap = self.pixmap
        if not self.completa.isChecked():
            pixmap = pixmap.scaled(self.scroll.viewport().size(), Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
        self.imagen.setPixmap(pixmap)
        self.imagen.adjustSize()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "pixmap"):
            self.escalar()

    def showEvent(self, event):
        super().showEvent(event)
        self.escalar()
