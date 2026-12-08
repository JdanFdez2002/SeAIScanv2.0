"""Consulta de trazas JSON con búsqueda literal en el documento completo."""
from PySide6.QtGui import QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPlainTextEdit, QTextEdit, QVBoxLayout, QWidget

from Interfaz.componentes import boton, etiqueta


class VisorJSON(QWidget):
    def __init__(self, texto):
        super().__init__()
        layout = QVBoxLayout(self)
        barra = QHBoxLayout()
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Buscar en el JSON")
        self.cantidad = etiqueta("")
        self.anterior = boton("Anterior", lambda: self.navegar(-1))
        self.siguiente = boton("Siguiente", lambda: self.navegar(1))
        barra.addWidget(self.busca, 1)
        barra.addWidget(self.cantidad)
        for control in (self.anterior, self.siguiente, boton("Limpiar", self.busca.clear)):
            control.setAutoDefault(False)
            barra.addWidget(control)
        layout.addLayout(barra)
        self.texto = QPlainTextEdit()
        self.texto.setReadOnly(True)
        self.texto.setPlainText(texto)
        layout.addWidget(self.texto, 1)
        self.atajo = QShortcut(QKeySequence.StandardKey.Find, self)
        self.atajo.activated.connect(self.enfocar)
        self.busca.textChanged.connect(self.buscar)
        self.busca.returnPressed.connect(lambda: self.navegar(1))
        self.buscar("")

    def enfocar(self):
        self.busca.setFocus()
        self.busca.selectAll()

    def buscar(self, termino):
        self.coincidencias = []
        documento = self.texto.document()
        cursor = QTextCursor(documento)
        while termino:
            cursor = documento.find(termino, cursor)
            if cursor.isNull():
                break
            seleccion = QTextEdit.ExtraSelection()
            seleccion.cursor = cursor
            seleccion.format.setBackground(QColor("#ffe096"))
            seleccion.format.setForeground(QColor("#201800"))
            self.coincidencias.append(seleccion)
        self.texto.setExtraSelections([])
        cursor = self.texto.textCursor()
        cursor.clearSelection()
        self.texto.setTextCursor(cursor)
        self.indice = -1
        self.anterior.setEnabled(bool(self.coincidencias))
        self.siguiente.setEnabled(bool(self.coincidencias))
        self.cantidad.setText("0 coincidencias" if termino else "")
        if self.coincidencias:
            self.navegar(1)

    def navegar(self, paso):
        if self.coincidencias:
            total = len(self.coincidencias)
            self.indice = (self.indice + paso) % total
            coincidencia = self.coincidencias[self.indice]
            activa = QTextEdit.ExtraSelection()
            activa.cursor = QTextCursor(coincidencia.cursor)
            activa.format.setBackground(QColor("#146281"))
            activa.format.setForeground(QColor("#ffffff"))
            self.texto.setExtraSelections([*self.coincidencias, activa])
            cursor = QTextCursor(activa.cursor)
            inicio = cursor.selectionStart()
            cursor.setPosition(cursor.selectionEnd())
            cursor.setPosition(inicio, QTextCursor.MoveMode.KeepAnchor)
            self.texto.setTextCursor(cursor)
            self.texto.centerCursor()
            self.texto.ensureCursorVisible()
            self.cantidad.setText(f"{self.indice + 1} de {total}")
