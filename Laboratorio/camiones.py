"""Árbol maestro del historial de una jornada."""
from collections import defaultdict

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLineEdit, QMenu, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from Compartido.identificadores import Clase
from Interfaz.columnas import Columnas
from Interfaz.componentes import boton
from Laboratorio.formularios import opciones
from Registros.seleccion import lectura_incluida


COLUMNAS = ("N° Camión", "Camión", "Estado", "Precinto", "Id_Container", "Patente", "Origen")
TIPOS = (Clase.PRECINTO, Clase.CONTENEDOR, Clase.PATENTE)
ROL = Qt.ItemDataRole.UserRole


def decision(lectura, sugeridos):
    if lectura_incluida(lectura):
        return "Seleccionada"
    if lectura["estado"] != "vigente":
        return lectura["estado"].capitalize()
    if lectura["incluida"] == 0:
        return "Descartada"
    if lectura["codigo_pendiente"]:
        return "Pendiente"
    return "Sugerida" if lectura["id"] in sugeridos else "Candidata"


class Camiones(QWidget):
    cambio = Signal()

    def __init__(self, prefs):
        super().__init__()
        self.prefs = prefs
        self.jornada = None
        layout = QVBoxLayout(self)
        barra = QHBoxLayout()
        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar camión, código, estado u origen")
        self.filtro = opciones((t, t) for t in ("Todos", "Abierta", "Cerrada", "Seleccionada", "Candidata",
                                                 "Sugerida", "Pendiente", "Referencia pendiente"))
        barra.addWidget(self.buscar, 1)
        barra.addWidget(self.filtro)
        barra.addWidget(boton("Seleccionar camiones visibles", self.seleccionar_todos))
        layout.addLayout(barra)
        self.arbol = QTreeWidget()
        self.arbol.setHeaderLabels(COLUMNAS)
        self.arbol.setTreePosition(1)
        self.arbol.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.arbol.setAlternatingRowColors(True)
        self.arbol.setColumnHidden(6, True)
        cabecera = self.arbol.header()
        cabecera.setStretchLastSection(False)
        self.arbol.sortItems(0, Qt.SortOrder.AscendingOrder)
        if prefs.contains("columnas_camiones"):
            cabecera.restoreState(prefs.value("columnas_camiones"))
        for columna in range(len(COLUMNAS)):
            cabecera.moveSection(cabecera.visualIndex(columna), columna)
        cabecera.setSectionsMovable(False)
        self.arbol.setSortingEnabled(True)
        self.anchos = Columnas(self.arbol, cabecera, identificadores=(3, 4, 5),
                               preferencias=prefs, clave="anchos_camiones",
                               conservar_anchos=prefs.contains("columnas_camiones"))
        self.arbol.itemExpanded.connect(lambda _: self.anchos.programar())
        self.arbol.itemCollapsed.connect(lambda _: self.anchos.programar())
        cabecera.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        cabecera.customContextMenuRequested.connect(self.columnas)
        layout.addWidget(self.arbol, 1)
        self.arbol.itemSelectionChanged.connect(self.cambio.emit)
        self.buscar.textChanged.connect(self.filtrar)
        self.filtro.currentIndexChanged.connect(self.filtrar)

    def columnas(self, punto):
        menu = QMenu(self)
        for i, titulo in enumerate(COLUMNAS):
            accion = menu.addAction(titulo)
            accion.setCheckable(True)
            accion.setChecked(not self.arbol.isColumnHidden(i))
            accion.setEnabled(i not in (0, 1))
            accion.toggled.connect(lambda visible, col=i: self.arbol.setColumnHidden(col, not visible))
        menu.exec(self.arbol.header().mapToGlobal(punto))
        self.anchos.programar()
        self.prefs.setValue("columnas_camiones", self.arbol.header().saveState())

    def seleccion(self):
        return {tuple(item.data(0, ROL)) for item in self.arbol.selectedItems() if not item.isHidden()}

    def raices(self):
        return [self.arbol.topLevelItem(n) for n in range(self.arbol.topLevelItemCount())]

    def seleccionar_todos(self):
        with QSignalBlocker(self.arbol):
            self.arbol.clearSelection()
            for item in self.raices():
                if not item.isHidden() and item.data(0, ROL)[1] is not None:
                    item.setSelected(True)
        self.cambio.emit()

    def actualizar(self, datos, sugeridos):
        misma = self.jornada == datos.get("id")
        seleccion = self.seleccion() if misma else set()
        expandidas = {p.data(0, ROL)[1] for p in self.raices() if misma and p.isExpanded()}
        self.jornada = datos.get("id")
        hijos = defaultdict(list)
        resumen = defaultdict(lambda: defaultdict(list))
        referencias = {r["objetivo"]: r for r in datos.get("referencias", [])}

        def agregar(sesion, categoria, id_, nombre, estado, tipo, codigo, origen, extra=""):
            celdas = ["", nombre, estado, "", "", "", origen or ""]
            if tipo in TIPOS:
                celdas[3 + TIPOS.index(tipo)] = codigo
            elif codigo:
                celdas[1] += f" {codigo}"
            hijos[sesion].append(((categoria, sesion, id_), celdas, extra))

        for lectura in datos.get("lecturas", []):
            sesion, tipo = lectura["sesion_id"], lectura["tipo"]
            estado = decision(lectura, sugeridos)
            codigo = lectura["codigo"] or lectura["texto_original"]
            if estado == "Seleccionada" and codigo not in resumen[sesion][tipo]:
                resumen[sesion][tipo].append(codigo)
            fuente = "Principal" if lectura["lectura_operativa"] is not None else "Laboratorio"
            agregar(sesion, "lecturas", lectura["id"], tipo, estado, tipo, codigo,
                    f"{fuente}, {lectura['modo']}", lectura["texto_original"])
        for obj in datos.get("objetivos", []):
            ref = referencias.get(obj["id"], {})
            estado = obj["estado_referencia"]
            agregar(obj["sesion_id"], "objetivos", obj["id"], obj["descripcion"] or obj["tipo"],
                    "Referencia pendiente" if estado == "no verificado" else f"Referencia {estado}",
                    obj["tipo"], ", ".join(ref.get("codigos", [])), ref.get("operador", ""))
        for intento in datos.get("intentos", []):
            if intento["sesion_id"] is None:
                agregar(None, "intentos", intento["id"], "Captura independiente", intento["estado"],
                        None, "", intento["entrada"].get("origen"), intento["inicio"])

        camiones = [(s["id"], str(n), s["nombre"], "Cerrada" if s["fin"] else "Abierta",
                     "Principal" if s["inspeccion_operativa"] is not None else "Laboratorio")
                    for n, s in enumerate(datos.get("inspecciones", []), 1)]
        if None in hijos:
            camiones.append((None, "", "Capturas y lecturas independientes", "", ""))
        scroll = self.arbol.verticalScrollBar().value()
        with QSignalBlocker(self.arbol):
            self.arbol.clear()
            for sesion, numero, nombre, estado, origen in camiones:
                valores = [", ".join(resumen[sesion][tipo]) for tipo in TIPOS]
                padre = QTreeWidgetItem(self.arbol, [numero, nombre, estado, *valores, origen])
                if numero:
                    padre.setData(0, Qt.ItemDataRole.DisplayRole, int(numero))
                clave = ("inspecciones", sesion, sesion)
                padre.setData(0, ROL, clave)
                padre.setSelected(clave in seleccion)
                for clave_hijo, celdas, extra in hijos[sesion]:
                    hijo = QTreeWidgetItem(padre, celdas)
                    hijo.setData(0, ROL, clave_hijo)
                    hijo.setToolTip(1, extra or celdas[1])
                    hijo.setSelected(clave_hijo in seleccion)
                padre.setExpanded(sesion in expandidas)
            self.filtrar(notificar=False)
            self.arbol.verticalScrollBar().setValue(scroll)

    def filtrar(self, *_, notificar=True):
        texto = self.buscar.text().strip().casefold()
        filtro = self.filtro.currentData()

        def contiene(item):
            return texto in " ".join([item.text(i) for i in range(len(COLUMNAS))] + [item.toolTip(1)]).casefold()

        with QSignalBlocker(self.arbol):
            for padre in self.raices():
                nombre = contiene(padre)
                estado = filtro in ("Todos", padre.text(2))
                visible = nombre and estado
                for i in range(padre.childCount()):
                    hijo = padre.child(i)
                    coincide = (nombre or contiene(hijo)) and (estado or hijo.text(2) == filtro)
                    hijo.setHidden(not coincide)
                    if not coincide:
                        hijo.setSelected(False)
                    visible |= coincide
                padre.setHidden(not visible)
                if not visible:
                    padre.setSelected(False)
        self.anchos.programar()
        if notificar:
            self.cambio.emit()
