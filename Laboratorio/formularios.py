"""Formularios y selección de entidades de campo."""
import json

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QComboBox, QDateEdit, QDialog, QFormLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QSpinBox)

from Registros.dialogos import botones


def opciones(pares, actual=None):
    control = QComboBox()
    for nombre, valor in pares:
        control.addItem(str(nombre), valor)
    indice = control.findData(actual)
    if indice >= 0:
        control.setCurrentIndex(indice)
    return control


def nombre_objetivo(obj):
    return f"{obj['tipo']} {obj['descripcion'] or ''} ({obj['id'][:8]})".strip()


def texto_dato(valor):
    if valor is None:
        return ""
    if isinstance(valor, str):
        return valor
    return json.dumps(valor, ensure_ascii=False, indent=2)


def condiciones(texto, anterior):
    # Los valores estructurados de la API también se pueden editar desde el formulario.
    if texto == texto_dato(anterior):
        return anterior
    if texto.strip().startswith(("{", "[")):
        return json.loads(texto)
    return texto.strip() or None


class Formulario(QDialog):
    def __init__(self, padre, titulo):
        super().__init__(padre)
        self.setWindowTitle(titulo)
        self.form = QFormLayout(self)
        self.setMinimumWidth(380)

    def campo(self, nombre, control):
        self.form.addRow(nombre, control)
        return control

    def texto(self, nombre, actual=""):
        return self.campo(nombre, QLineEdit(actual or ""))

    def multiple(self, nombre, actual=""):
        entrada = QPlainTextEdit()
        entrada.setPlainText(actual or "")
        entrada.setMaximumHeight(95)
        return self.campo(nombre, entrada)

    def limite(self, actual=None, vacio="Sin límite"):
        control = QSpinBox()
        control.setRange(0, 2147483647)
        control.setSpecialValueText(vacio)
        control.setValue(actual or 0)
        return self.campo("Máximo de intentos por objetivo", control)

    def aceptar(self, texto="Guardar"):
        self.form.addRow(botones(self, texto))
        return self.exec() == QDialog.DialogCode.Accepted


def datos_jornada(padre, datos=None):
    datos = datos or {}
    dlg = Formulario(padre, "Corregir jornada" if datos else "Crear jornada")
    nombre = dlg.texto("Nombre", datos.get("nombre"))
    fecha = dlg.campo("Fecha", QDateEdit(QDate.fromString(datos["fecha"], Qt.DateFormat.ISODate)
                                         if datos else QDate.currentDate()))
    fecha.setCalendarPopup(True)
    resp = dlg.texto("Responsable", datos.get("responsable"))
    lugar = dlg.texto("Ubicación", datos.get("ubicacion"))
    ambiente = dlg.multiple("Condiciones ambientales", texto_dato(datos.get("condiciones")))
    limite = dlg.limite(datos.get("max_intentos") if datos else 3)
    if dlg.aceptar():
        return dict(nombre=nombre.text().strip(), fecha=fecha.date().toString(Qt.DateFormat.ISODate),
                    responsable=resp.text().strip() or None, ubicacion=lugar.text().strip() or None,
                    condiciones=condiciones(ambiente.toPlainText(), datos.get("condiciones")),
                    max_intentos=limite.value() or None)


def categorias_marcables(nombres):
    lista = QListWidget()
    for nombre in nombres:
        item = QListWidgetItem(nombre, lista)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
    return lista
