from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QEvent, QItemSelectionModel, QPersistentModelIndex, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget, QTabWidget, QMenu,
)
from shiboken6 import isValid
from Compartido.identificadores import Clase, Validacion
from Compartido.registros import FiltrosRegistros
from Interfaz.componentes import LECTURA_PROTEGIDA, TEXTO_PROTECCION, LecturaProtegida, boton, confirmar, etiqueta, tarjeta
from Principal.paneles import HistorialInspecciones, PanelInspeccion, estado
from Registros.dialogos import Correccion, Detalle, Filtros, fecha_local, llenar, seleccion, tabla

COLUMNAS_ORDENABLES = (2, 3, 4, 5)


class TablaLecturas(QTableWidget):
    def __init__(self, filas, columnas):
        super().__init__(filas, columnas)
        self._candado_actual = QPersistentModelIndex()
        self._espera_candado = QTimer(self)
        self._espera_candado.setSingleShot(True)
        self._espera_candado.setInterval(250)
        self._espera_candado.timeout.connect(self._mostrar_ayuda_candado)
        self.viewport().setMouseTracking(True)

    def viewportEvent(self, evento):
        if not hasattr(self, "_espera_candado"):
            return super().viewportEvent(evento)
        tipo = evento.type()
        if tipo == QEvent.Type.MouseMove:
            indice = self.indexAt(evento.position().toPoint())
            candado = (QPersistentModelIndex(indice) if indice.column() == 2 and indice.data(LECTURA_PROTEGIDA)
                       and evento.buttons() == Qt.MouseButton.NoButton else QPersistentModelIndex())
            if candado != self._candado_actual:
                self._ocultar_ayuda_candado()
                if candado.isValid():
                    self._candado_actual = candado
                    self._espera_candado.start()
        elif tipo in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            self._ocultar_ayuda_candado()
        return super().viewportEvent(evento)

    def _ocultar_ayuda_candado(self):
        self._espera_candado.stop()
        self._candado_actual = QPersistentModelIndex()
        if QToolTip.text() == TEXTO_PROTECCION:
            QToolTip.hideText()

    def _mostrar_ayuda_candado(self):
        punto = QCursor.pos()
        indice = self.indexAt(self.viewport().mapFromGlobal(punto))
        if self.isVisible() and indice.isValid() and QPersistentModelIndex(indice) == self._candado_actual:
            QToolTip.showText(punto, TEXTO_PROTECCION, self.viewport(), self.visualRect(indice))

    def mousePressEvent(self, evento):
        if evento.button() == Qt.MouseButton.LeftButton and not self.indexAt(evento.position().toPoint()).isValid():
            self.clearSelection()
        super().mousePressEvent(evento)

    def selectionCommand(self, indice, evento=None):
        if (indice.column() == 1 and evento is not None
                and evento.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
                and evento.button() == Qt.MouseButton.LeftButton
                and evento.modifiers() == Qt.KeyboardModifier.NoModifier):
            flags = QItemSelectionModel.SelectionFlag
            return flags.Toggle | flags.Rows if evento.type() == QEvent.Type.MouseButtonPress else flags.NoUpdate
        return super().selectionCommand(indice, evento)


class CeldaOrdenable(QTableWidgetItem):
    def __init__(self, texto, clave):
        super().__init__(texto)
        self.clave = clave

    def __lt__(self, otra):
        return self.clave < otra.clave


def estado_lectura(fila):
    if fila["codigo_pendiente"]:
        return "Pendiente"
    if fila["modo"] in ("manual", "corregida"):
        return fila["modo"].capitalize()
    if fila["validacion"] in (Validacion.VERIFICADO, Validacion.FORMATO):
        return "Formato reconocido"
    return "Revisar"


class Lecturas(QWidget):
    def __init__(self, ventana, historial=False, individual=False):
        super().__init__()
        self.v = ventana
        self.historial = historial
        self.individual = individual
        self.revision = 0
        layout = QVBoxLayout(self)
        self.vistas = None
        if not individual:
            if historial:
                self.vistas = QTabWidget()
                layout.addWidget(self.vistas)
                self.panel = HistorialInspecciones(self)
                self.vistas.addTab(self.panel, "Inspecciones")
                self.detalladas = Lecturas(ventana, historial=True, individual=True)
                self.vistas.addTab(self.detalladas, "Lecturas individuales")
                self.vistas.currentChanged.connect(self.actualizar)
            else:
                self.panel = PanelInspeccion(self)
                layout.addWidget(self.panel)
            return
        self.filtro = FiltrosRegistros()
        self.titulo = QLabel("Lecturas individuales")
        self.sesion = QComboBox()
        self.sesion.setAccessibleName("Filtrar por inspección")
        self.sesion.addItem("Todas las inspecciones", None)
        self.inspeccion_elegida = None
        self.filas_por_id = {}
        self.orden = (5, Qt.SortOrder.DescendingOrder)
        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar código, patente o contenedor")
        self.pendientes = QCheckBox("Solo pendientes")
        layout.addWidget(self.titulo)
        layout.addWidget(self.sesion)
        fila = QHBoxLayout()
        layout.addLayout(fila)
        fila.addWidget(self.buscar)
        self.boton(fila, "Buscar", self.actualizar)
        self.boton(fila, "Filtros…", self.filtros)
        fila.addWidget(self.pendientes)
        self.tabla = tabla(["ID", "Marcar", "Código", "Tipo", "Lectura", "Fecha", "Inspección"],
                           multiple=True, clase=TablaLecturas)
        self.tabla.setItemDelegate(LecturaProtegida(self.tabla, 2))
        self.tabla.setColumnHidden(0, True)
        self.tabla.setTextElideMode(Qt.TextElideMode.ElideNone)
        encabezado = self.tabla.horizontalHeader()
        encabezado.setSectionsClickable(True)
        encabezado.sectionClicked.connect(self.ordenar)
        encabezado.setSortIndicatorShown(True)
        encabezado.setSortIndicator(*self.orden)
        self.tabla.itemSelectionChanged.connect(self.sincronizar_marcas)
        layout.addWidget(self.tabla)
        seleccion_fila = QHBoxLayout()
        layout.addLayout(seleccion_fila)
        self.boton(seleccion_fila, "Seleccionar todo", self.tabla.selectAll)
        self.boton(seleccion_fila, "Desmarcar todo", self.tabla.clearSelection)
        seleccion_fila.addStretch()
        fila = QHBoxLayout()
        layout.addLayout(fila)
        self.boton(fila, "Corregir", self.corregir)
        self.boton(fila, "Incluir", lambda: self.seleccionar_individuales(True))
        self.boton(fila, "Descartar", lambda: self.seleccionar_individuales(False))
        self.boton(fila, "Evidencia", self.detalle)
        self.boton(fila, "Agregar…", self.manual)
        self.boton(fila, "Asociar…", self.asociar)
        self.eliminar = boton("Eliminar lecturas…", self.eliminar_marcadas)
        self.eliminar.setProperty("destructivo", True)
        fila.addWidget(self.eliminar)
        self.sesion.currentIndexChanged.connect(self.cambiar_filtro_inspeccion)
        self.buscar.returnPressed.connect(self.actualizar)
        self.pendientes.toggled.connect(self.actualizar)
        self.tabla.cellDoubleClicked.connect(lambda fila, _: self.corregir(int(self.tabla.item(fila, 0).text())))

    def boton(self, layout, texto, accion):
        boton = QPushButton(texto)
        boton.clicked.connect(lambda: accion())
        layout.addWidget(boton)

    def abrir_lecturas_inspeccion(self, id_):
        self.detalladas.tabla.setRowCount(0)
        self.detalladas.inspeccion_elegida = id_
        self.vistas.setCurrentWidget(self.detalladas)

    def cambiar_filtro_inspeccion(self, *_):
        self.tabla.setRowCount(0)
        self.inspeccion_elegida = self.sesion.currentData()
        self.actualizar()

    def sincronizar_marcas(self):
        seleccionadas = {i.row() for i in self.tabla.selectionModel().selectedRows()}
        for fila in range(self.tabla.rowCount()):
            marca = self.tabla.item(fila, 1)
            if marca is not None:
                marca.setCheckState(Qt.CheckState.Checked if fila in seleccionadas else Qt.CheckState.Unchecked)

    def ordenar(self, columna):
        if columna not in COLUMNAS_ORDENABLES:
            self.tabla.horizontalHeader().setSortIndicator(*self.orden)
            return
        orden = Qt.SortOrder.AscendingOrder
        if self.orden == (columna, orden):
            orden = Qt.SortOrder.DescendingOrder
        self.orden = columna, orden
        self.tabla.horizontalHeader().setSortIndicator(*self.orden)
        self.tabla.sortItems(*self.orden)
        self.sincronizar_marcas()

    def actualizar(self, *_):
        if self.v.cerrando or self.v.servicio is None:
            return
        self.revision += 1
        revision = self.revision
        if not self.individual:
            if self.vistas and self.vistas.currentIndex() == 1:
                self.detalladas.actualizar()
                return
            if not self.historial and self.v.activa is None:
                self.panel.mostrar(None, [])
                return
            def presentar(datos):
                if revision == self.revision:
                    if self.historial:
                        self.panel.mostrar(*datos)
                    else:
                        self.panel.mostrar(datos[0][0], datos[1])
            self.v.esperar(self.v.servicio.panel_camiones(None if self.historial else self.v.activa), presentar)
            return
        sesion = self.inspeccion_elegida
        f = replace(self.filtro, sesion_id=sesion, codigo=self.buscar.text().strip())
        def mostrar(datos):
            if revision != self.revision:
                return
            sesiones, filas = datos
            if self.historial:
                with QSignalBlocker(self.sesion):
                    self.sesion.clear()
                    self.sesion.addItem("Todas las inspecciones", None)
                    for s in sesiones:
                        estado = "Cerrada" if s["fin"] else "Activa"
                        self.sesion.addItem(f"#{s['id']}, {s['nombre']}, {estado}", s["id"])
                    self.sesion.setCurrentIndex(max(0, self.sesion.findData(sesion)))
                if self.sesion.currentData() != sesion:
                    self.inspeccion_elegida = self.sesion.currentData()
                    self.actualizar()
                    return
            self.titulo.setText(f"{len(filas)} lecturas individuales")
            self.filas_por_id = {r["id"]: r for r in filas}
            with QSignalBlocker(self.tabla):
                llenar(self.tabla, [(r["id"], "", r["codigo"] or "Sin código", r["tipo"], estado_lectura(r),
                                     fecha_local(r["instante"]), r["sesion"]) for r in filas])
                for i, r in enumerate(filas):
                    marca = self.tabla.item(i, 1)
                    marca.setFlags(marca.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                    for columna in COLUMNAS_ORDENABLES:
                        texto = self.tabla.item(i, columna).text()
                        clave = datetime.fromisoformat(r["instante"]).timestamp() if columna == 5 else texto.casefold()
                        self.tabla.setItem(i, columna, CeldaOrdenable(texto, clave))
                    if r["protegida"]:
                        for columna in range(self.tabla.columnCount()):
                            self.tabla.item(i, columna).setData(LECTURA_PROTEGIDA, True)
                        self.tabla.item(i, 2).setData(Qt.ItemDataRole.AccessibleDescriptionRole, TEXTO_PROTECCION)
                self.tabla.resizeColumnToContents(2)
                self.tabla.sortItems(*self.orden)
            self.sincronizar_marcas()
        self.v.esperar(self.v.servicio.consultar_operacion(f, True if self.pendientes.isChecked() else None), mostrar)

    def tarjeta_lectura(self, grupo, padre=None):
        marco = tarjeta()
        marco.setProperty("estado", estado(grupo))
        layout = QVBoxLayout(marco)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)
        codigo = etiqueta(grupo["codigo"] or "Sin código", "codigo")
        codigo.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cabecera = QHBoxLayout()
        layout.addLayout(cabecera)
        cabecera.addWidget(codigo, 1)
        validacion = grupo["validacion"] if estado(grupo) == "Sugerido" else ""
        layout.addWidget(etiqueta(", ".join(filter(None, (grupo["tipo"], estado(grupo), validacion)))))
        fila = QHBoxLayout()
        layout.addLayout(fila)
        padre = padre or self
        fila.addWidget(boton("Corregir", lambda: self.corregir(grupo["id"], padre)))
        if not grupo["codigo_pendiente"] and not grupo["seleccionada"]:
            fila.addWidget(boton("Incluir", lambda: self.incluir(grupo, padre)))
        if grupo["seleccionada"] or not grupo.get("rechazada"):
            fila.addWidget(boton("Descartar", lambda: self.v.mutacion(
                self.v.servicio.seleccionar_camion(grupo["ids"], grupo["sesion_id"], False))))
        fila.addStretch(1)
        acciones = QPushButton("Más…")
        menu = QMenu(acciones)
        menu.addAction("Ver evidencia", lambda: self.detalle(grupo["id"], padre))
        menu.addAction("Asociar…", lambda: self.asociar(grupo["ids"], padre))
        acciones.setMenu(menu)
        cabecera.addWidget(acciones)
        return marco

    def incluir(self, grupo, padre):
        tipo = None
        if grupo["tipo"] in (Clase.ADICIONAL, Clase.DESCONOCIDO):
            tipos = [Clase.PATENTE.value, Clase.CONTENEDOR.value, Clase.PRECINTO.value]
            tipo, ok = QInputDialog.getItem(padre, "Confirmar identificador", "Tipo", tipos, editable=False)
            if not ok:
                return
        self.v.mutacion(self.v.servicio.seleccionar_camion([grupo["id"]], grupo["sesion_id"], True, tipo=tipo))

    def filtros(self):
        dialogo = Filtros(self.filtro, self)
        if dialogo.exec():
            self.filtro = replace(self.filtro, **dialogo.valores())
            self.actualizar()

    def elegida(self, accion, id_=None):
        ids = [id_] if id_ is not None else (self.ids_marcadas() if self.individual else [])
        if len(ids) == 1:
            self.v.esperar(self.v.servicio.detalle_lectura(ids[0]), accion)
        else:
            self.v.aviso("Seleccione una sola lectura.")

    def detalle(self, id_=None, padre=None, foto_intento=None):
        ventana = padre.window() if padre is not None else None
        def mostrar(lectura):
            if padre is not None and not isValid(padre):
                return
            if isinstance(ventana, QDialog) and (not isValid(ventana) or not ventana.isVisible()):
                return
            if foto_intento:
                lectura["evidencias"] = [e for e in lectura["evidencias"]
                                         if not (e["rol"] == "original" and e["ruta"] == foto_intento)]
            Detalle(self.v.servicio, lectura, padre or self).exec()
        self.elegida(mostrar, id_)

    def corregir(self, id_=None, padre=None):
        def editar(r):
            dialogo = Correccion(r, padre or self)
            if dialogo.exec():
                self.v.mutacion(self.v.servicio.corregir(r["id"], dialogo.codigo.text(), dialogo.tipo.currentText(),
                                                         dialogo.motivo.text(), incluir_en_camion=True))
        self.elegida(editar, id_)

    def manual(self):
        if self.individual:
            sesion = self.sesion.currentData()
        elif self.historial:
            sesion = self.panel.actual
        else:
            sesion = self.v.activa
        if sesion is None:
            self.v.aviso("Seleccione una inspección en Historial o inicie una desde Operación.")
            return
        tipos = [Clase.PATENTE.value, Clase.CONTENEDOR.value, Clase.PRECINTO.value]
        previsto = self.v.tipo.currentData()
        indice = tipos.index(previsto) if not self.historial and previsto in tipos else 0
        tipo, ok = QInputDialog.getItem(self, "Identificador manual", "Tipo", tipos, indice, False)
        if ok:
            codigo, ok = QInputDialog.getText(self, "Identificador manual", "Código leído por el operador")
            if ok and codigo.strip():
                intento = self.v.ultimo_intento
                if not self.historial and intento and intento.inspeccion_id == sesion:
                    self.v.mutacion(self.v.servicio.agregar_manual(intento.intento_id, codigo, tipo))
                else:
                    self.v.mutacion(self.v.servicio.ingreso_manual(codigo, tipo, sesion))

    def asociar(self, ids=None, padre=None):
        if ids is None and self.individual:
            ids = self.ids_marcadas()
        if not ids:
            self.v.aviso("Seleccione las lecturas que desea asociar.")
            return
        def mover(datos):
            opciones = {"Sin inspección": None, **{f"#{s['id']}, {s['nombre']}": s["id"] for s in datos}}
            nombre, ok = QInputDialog.getItem(padre or self, "Asociar lecturas", "Inspección", list(opciones), editable=False)
            if ok:
                self.v.mutacion(self.v.servicio.asociar_lecturas(ids, opciones[nombre]))
        self.v.esperar(self.v.servicio.inspecciones(), mover)

    def ids_marcadas(self):
        return seleccion(self.tabla)

    def seleccionar_individuales(self, incluir):
        filas = [self.filas_por_id[id_] for id_ in self.ids_marcadas()]
        if not filas or any(r["sesion_id"] is None for r in filas):
            self.v.aviso("Seleccione lecturas asociadas a una inspección.")
            return
        if incluir and any(not r["codigo"] or r["tipo"] not in (Clase.PATENTE, Clase.CONTENEDOR, Clase.PRECINTO)
                           for r in filas):
            if len(filas) == 1 and filas[0]["codigo"]:
                self.incluir(filas[0], self)
            else:
                self.v.aviso("Complete el código y el tipo de las lecturas antes de incluirlas.")
            return
        por_inspeccion = {}
        for r in filas:
            por_inspeccion.setdefault(r["sesion_id"], []).append(r["id"])
        for sesion, ids in por_inspeccion.items():
            self.v.mutacion(self.v.servicio.seleccionar_camion(ids, sesion, incluir))

    def eliminar_marcadas(self):
        ids = self.ids_marcadas()
        if not ids:
            return
        self.eliminar.setEnabled(False)
        enviada = False

        def eliminado(datos):
            cantidad, fallidas = datos
            self.v.refrescar()
            if cantidad:
                self.v.aviso_eliminacion(f"Lecturas eliminadas: {cantidad}", fallidas)

        def confirmar_eliminacion(eliminables):
            nonlocal enviada
            if not eliminables:
                return
            if confirmar(self, "Eliminar lecturas", f"¿Eliminar permanentemente {len(eliminables)} lectura(s)?",
                         defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            futuro = self.v.servicio.eliminar_lecturas(eliminables)
            enviada = True
            self.v.esperar(futuro, eliminado, lambda: self.eliminar.setEnabled(True))

        def liberar_consulta():
            if not enviada:
                self.eliminar.setEnabled(True)

        self.v.esperar(self.v.servicio.lecturas_eliminables(ids), confirmar_eliminacion, liberar_consulta)
