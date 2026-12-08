from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QSplitter, QVBoxLayout, QWidget,
)
from Compartido.identificadores import Clase
from Interfaz.componentes import boton, etiqueta, tarjeta, confirmar
from Interfaz.inspeccion import PanelInspeccion, estado
from Registros.dialogos import fecha_local

CLASES = (Clase.PATENTE, Clase.CONTENEDOR, Clase.PRECINTO)
DATO = Qt.ItemDataRole.UserRole


class HistorialInspecciones(QWidget):
    def __init__(self, acciones):
        super().__init__()
        self.acciones = acciones
        self.sesiones = []
        self.grupos = {}
        self.marcadas = set()
        self.actual = None
        self.eliminando = False
        layout = QVBoxLayout(self)
        split = self.split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(8)
        layout.addWidget(split)
        izquierda = tarjeta()
        columna = QVBoxLayout(izquierda)
        columna.setContentsMargins(12, 12, 12, 12)
        columna.addWidget(etiqueta("Inspecciones", "titulo"))
        self.jornada = None
        self.vinculadas = set()
        self.alcance = QComboBox()
        self.alcance.addItems(["Jornada actual", "Todas las inspecciones"])
        self.alcance.hide()
        self.alcance.currentIndexChanged.connect(self.renderizar)
        columna.addWidget(self.alcance)
        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar nombre, fecha, estado o código")
        columna.addWidget(self.buscar)
        self.lista = QListWidget()
        self.lista.setWordWrap(True)
        self.lista.setTextElideMode(Qt.TextElideMode.ElideNone)
        columna.addWidget(self.lista, 1)
        self.ver_lecturas = boton("Ver lecturas de la inspección",
                                 lambda: self.acciones.abrir_lecturas_inspeccion(self.actual))
        columna.addWidget(self.ver_lecturas)
        self.json = boton("Exportar JSON", self.exportar_operacion)
        columna.addWidget(self.json)
        columna.addWidget(boton("Exportar respaldo técnico…", self.exportar_tecnico))
        self.eliminar = boton("Eliminar inspecciones…", self.eliminar_inspecciones)
        self.eliminar.setProperty("destructivo", True)
        columna.addWidget(self.eliminar)
        split.addWidget(izquierda)
        self.panel = PanelInspeccion(acciones, historial=True)
        split.addWidget(self.panel)
        split.setSizes([340, 720])
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        self.buscar.textChanged.connect(self.renderizar)
        self.lista.currentItemChanged.connect(self.cambiar)
        self.lista.itemChanged.connect(self.marcar)

    def mostrar(self, sesiones, grupos, jornada=None, vinculadas=()):
        if jornada != self.jornada:
            with QSignalBlocker(self.alcance):
                self.alcance.setCurrentIndex(0)
        self.jornada, self.vinculadas = jornada, vinculadas
        self.alcance.setVisible(bool(jornada))
        self.sesiones = sesiones
        self.grupos = {s["id"]: [] for s in sesiones}
        for g in grupos:
            self.grupos[g["sesion_id"]].append(g)
        self.marcadas.intersection_update(self.grupos)
        self.renderizar()

    def renderizar(self, *_):
        elegido = None
        texto = self.buscar.text().strip().casefold()
        if self.jornada and self.alcance.currentIndex() == 0:
            self.marcadas.intersection_update(self.vinculadas)
        with QSignalBlocker(self.lista):
            self.lista.clear()
            for s in self.sesiones:
                if self.jornada and self.alcance.currentIndex() == 0 and s["id"] not in self.vinculadas:
                    continue
                filas = self.grupos[s["id"]]
                estado_sesion = "Cerrada" if s["fin"] else "Activa"
                titulo = f"#{s['id']}, {s['nombre']}\n{fecha_local(s['inicio'])}, {estado_sesion}"
                cantidades = [f"{c.value}: {sum(g['seleccionada'] and g['tipo'] == c for g in filas)}"
                              for c in CLASES]
                cantidades.append(f"Pendientes: {sum(estado(g) == 'Pendiente' for g in filas)}")
                if texto not in (" ".join([titulo, *(g["codigo"] for g in filas)])).casefold():
                    continue
                item = QListWidgetItem(titulo + "\n" + ", ".join(cantidades))
                item.setData(DATO, s)
                item.setCheckState(Qt.CheckState.Checked if s["id"] in self.marcadas else Qt.CheckState.Unchecked)
                self.lista.addItem(item)
                if self.actual == s["id"]:
                    elegido = item
            elegido = elegido or self.lista.item(0)
            if elegido:
                self.lista.setCurrentItem(elegido)
        self.cambiar(elegido)

    def cambiar(self, item, *_):
        s = item.data(DATO) if item else None
        self.actual = s["id"] if s else None
        self.panel.mostrar(s, self.grupos.get(self.actual, []))
        self.estado_exportacion()

    def marcar(self, item):
        id_ = item.data(DATO)["id"]
        if item.checkState() == Qt.CheckState.Checked:
            self.marcadas.add(id_)
        else:
            self.marcadas.discard(id_)
        self.estado_exportacion()

    def estado_exportacion(self):
        self.json.setText(f"Exportar JSON, {len(self.marcadas)} marcadas" if self.marcadas else "Exportar JSON")
        self.json.setEnabled(bool(self.marcadas or self.actual))
        self.ver_lecturas.setEnabled(self.actual is not None)
        self.eliminar.setEnabled(bool(self.marcadas or self.actual) and not self.eliminando)

    def eliminar_inspecciones(self):
        ids = sorted(self.marcadas or ({self.actual} if self.actual is not None else set()))
        if not ids:
            return
        v = self.acciones.v
        elegidas = [s for s in self.sesiones if s["id"] in ids]
        contiene_abierta = any(s["fin"] is None for s in elegidas)
        if not v.puede_eliminar_inspecciones(ids, contiene_abierta):
            return
        lecturas = sum(s["lecturas"] for s in elegidas)
        if confirmar(self, "Eliminar inspecciones",
                                f"¿Eliminar permanentemente {len(ids)} inspección(es) y {lecturas} lectura(s)?",
                                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if v.puede_eliminar_inspecciones(ids, contiene_abierta):
            self.eliminando = True
            self.estado_exportacion()
            def liberar():
                self.eliminando = False
                self.estado_exportacion()
            v.eliminar_inspecciones(ids, liberar)

    def exportar_operacion(self):
        ids = sorted(self.marcadas) if self.marcadas else [self.actual]
        if ids == [None]:
            return
        dialogo = QMessageBox(self)
        dialogo.setWindowTitle("Exportar identificadores")
        dialogo.setText(f"Exportar {len(ids)} inspección(es)")
        dialogo.setStandardButtons(QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel)
        pendientes = QCheckBox("Incluir pendientes sin código")
        pendientes.setChecked(True)
        dialogo.setCheckBox(pendientes)
        if dialogo.exec() != QMessageBox.StandardButton.Save:
            return
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportación operativa", "inspecciones.registros.json", "JSON (*.json)")
        if ruta:
            if not Path(ruta).suffix:
                ruta += ".json"
            v = self.acciones.v
            v.esperar(v.servicio.exportar_operacion(ruta, ids, incluir_pendientes=pendientes.isChecked()),
                      lambda cantidad: v.aviso(f"{cantidad} inspecciones exportadas, {ruta}"))

    def exportar_tecnico(self):
        ruta, _ = QFileDialog.getSaveFileName(self, "Respaldo técnico completo de Registros", "respaldo.registros.zip", "ZIP (*.zip)")
        if ruta:
            if not Path(ruta).suffix:
                ruta += ".zip"
            v = self.acciones.v
            v.esperar(v.servicio.exportar_tecnico(ruta), lambda destino: v.aviso(f"Respaldo guardado, {destino}"))
