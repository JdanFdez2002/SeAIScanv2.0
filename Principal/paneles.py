import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)
from Compartido.identificadores import Clase, Validacion
from Interfaz.componentes import boton, desplazable, etiqueta, tarjeta, confirmar
from Registros.dialogos import VisorEvidencias, fecha_local, texto_solo

CLASES = (Clase.PATENTE, Clase.CONTENEDOR, Clase.PRECINTO)
DATO = Qt.ItemDataRole.UserRole


def vaciar(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()


def estado(g):
    if g["seleccionada"]:
        return "Seleccionado"
    if g.get("rechazada"):
        return "Descartado"
    if g["codigo_pendiente"]:
        return "Pendiente"
    return "Sugerido" if g["sugerida"] else "Por revisar"


class Candidatos(QWidget):
    def __init__(self, acciones):
        super().__init__()
        self.acciones = acciones
        self.grupos = []
        layout = QVBoxLayout(self)
        filtros = QHBoxLayout()
        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar código o texto OCR")
        self.clase = QComboBox()
        self.clase.addItems(["Todos los tipos", *Clase])
        self.estado = QComboBox()
        self.estado.addItems(["Todos los estados", "Sugerido", "Por revisar", "Descartado", "Seleccionado", "Pendiente"])
        for campo in (self.buscar, self.clase, self.estado):
            filtros.addWidget(campo)
        layout.addLayout(filtros)
        cuerpo = QWidget()
        self.filas = QVBoxLayout(cuerpo)
        self.scroll = desplazable(cuerpo)
        layout.addWidget(self.scroll, 1)
        self.buscar.textChanged.connect(self.renderizar)
        self.clase.currentIndexChanged.connect(self.renderizar)
        self.estado.currentIndexChanged.connect(self.renderizar)

    def mostrar(self, grupos):
        self.grupos = grupos
        self.renderizar()

    def renderizar(self, *_):
        barra = self.scroll.verticalScrollBar()
        posicion = barra.value()
        vaciar(self.filas)
        texto = self.buscar.text().strip().casefold()
        filas = [g for g in self.grupos
                 if texto in (g["codigo"] + " " + g["texto_original"]).casefold()
                 and (not self.clase.currentIndex() or g["tipo"] == self.clase.currentText())
                 and (not self.estado.currentIndex() or estado(g) == self.estado.currentText())]
        for g in filas:
            self.filas.addWidget(self.acciones.tarjeta_lectura(g, padre=self))
        if not filas:
            self.filas.addWidget(etiqueta("Sin coincidencias"))
        self.filas.addStretch()
        barra.setValue(posicion)


class PanelInspeccion(QWidget):
    def __init__(self, acciones, historial=False):
        super().__init__()
        self.acciones = acciones
        self.historial = historial
        self.grupos = []
        self.sesion = None
        self.dialogo = None
        layout = QVBoxLayout(self)
        margen = 12 if historial else 0
        layout.setContentsMargins(margen, margen, margen, margen)
        encabezado = QHBoxLayout()
        self.titulo = etiqueta("Sin inspección activa", "titulo")
        encabezado.addWidget(self.titulo, 1)
        self.agregar = boton("Agregar…", acciones.manual)
        encabezado.addWidget(self.agregar)
        layout.addLayout(encabezado)
        cuerpo = QWidget()
        self.tarjetas = QVBoxLayout(cuerpo)
        self.tarjetas.setContentsMargins(0, 4, 0, 4)
        scroll = desplazable(cuerpo)
        if historial:
            self.tabs = QTabWidget()
            self.tabs.addTab(scroll, "Identificadores seleccionados")
            self.candidatos = Candidatos(acciones)
            self.tabs.addTab(self.candidatos, "Candidatos")
            self.evidencias = QListWidget()
            self.evidencias.setWordWrap(True)
            self.evidencias.itemActivated.connect(self.abrir_evidencia)
            evidencia = QWidget()
            contenido = QVBoxLayout(evidencia)
            contenido.addWidget(self.evidencias, 1)
            contenido.addWidget(boton("Abrir evidencia", self.abrir_evidencia))
            self.tabs.addTab(evidencia, "Evidencias")
            self.tabs.currentChanged.connect(self.actualizar_pestana)
            layout.addWidget(self.tabs, 1)
        else:
            layout.addWidget(scroll, 1)
            self.ver = boton("Ver candidatos (0)", self.abrir_candidatos)
            layout.addWidget(self.ver)
            self.ver.setEnabled(False)
        self.agregar.setEnabled(False)

    def mostrar(self, sesion, grupos):
        self.sesion, self.grupos = sesion, grupos
        self.agregar.setEnabled(sesion is not None)
        self.titulo.setText(f"#{sesion['id']}, {sesion['nombre']}" if sesion else "Sin inspección")
        seleccionados = [g for g in grupos if g["seleccionada"]]
        pendientes = [g for g in grupos if estado(g) == "Pendiente"]
        sugeridos = sorted((g for g in grupos if estado(g) == "Sugerido"),
                           key=lambda g: g["validacion"] != Validacion.VERIFICADO)
        vaciar(self.tarjetas)
        secciones = [("Seleccionados", seleccionados)]
        if not self.historial:
            secciones.append(("Sugeridos", sugeridos[:3]))
        secciones.append(("Pendientes", pendientes))
        for titulo, filas in secciones:
            if filas:
                self.tarjetas.addWidget(etiqueta(titulo, "subtitulo"))
            for g in filas:
                self.tarjetas.addWidget(self.acciones.tarjeta_lectura(g))
        if self.tarjetas.count() == 0:
            self.tarjetas.addWidget(etiqueta("Sin identificadores seleccionados" if sesion else
                                              "La primera captura puede abrir la inspección."))
        self.tarjetas.addStretch()
        if self.historial:
            self.actualizar_pestana(self.tabs.currentIndex())
        else:
            total = sum(not g["seleccionada"] for g in grupos)
            self.ver.setText(f"Ver candidatos ({total})")
            self.ver.setEnabled(total > 0)
            if self.dialogo:
                self.candidatos.mostrar(grupos)

    def abrir_candidatos(self):
        self.dialogo = QDialog(self)
        self.dialogo.setWindowTitle("Candidatos de la inspección")
        self.dialogo.resize(820, 620)
        self.candidatos = Candidatos(self.acciones)
        layout = QVBoxLayout(self.dialogo)
        layout.addWidget(self.candidatos)
        layout.addWidget(boton("Cerrar", self.dialogo.accept), alignment=Qt.AlignmentFlag.AlignRight)
        self.candidatos.mostrar(self.grupos)
        self.dialogo.exec()
        self.dialogo.deleteLater()
        self.dialogo = None

    def actualizar_pestana(self, indice):
        if indice == 1:
            self.candidatos.mostrar(self.grupos)
        elif indice == 2:
            self.evidencias.clear()
            if self.sesion:
                id_ = self.sesion["id"]
                self.acciones.v.esperar(self.acciones.v.servicio.consultar_evidencias(id_),
                                        lambda lecturas: self.listar_evidencias(id_, lecturas))

    def listar_evidencias(self, sesion, datos):
        if not self.sesion or self.sesion["id"] != sesion or self.tabs.currentIndex() != 2:
            return
        self.evidencias.clear()
        intentos, lecturas = datos
        for intento in intentos:
            titulo = f"Captura {intento['numero']}" if intento["numero"] is not None else "Intento sin fotografía"
            fecha = fecha_local(intento["fecha_foto"] or intento["inicio"])
            item = QListWidgetItem(f"{titulo} ({fecha})\n{intento['lecturas']} lecturas, {intento['estado']}")
            item.setData(DATO, intento["id"])
            self.evidencias.addItem(item)
        for r in lecturas:
            item = QListWidgetItem(f"{r['codigo'] or 'Sin código'} ({r['tipo']})\n"
                                   f"{fecha_local(r['instante'])}, Lectura #{r['id']} sin intento asociado")
            item.setData(DATO, r["id"])
            self.evidencias.addItem(item)

    def abrir_evidencia(self, item=None):
        item = item or self.evidencias.currentItem()
        if not item:
            return
        id_ = item.data(DATO)
        if isinstance(id_, int):
            self.acciones.detalle(id_)
        else:
            v = self.acciones.v
            sesion = self.sesion["id"]
            def mostrar(intento):
                if self.isVisible() and self.tabs.currentIndex() == 2 and self.sesion and self.sesion["id"] == sesion:
                    self.ver_captura(intento)
            v.esperar(v.servicio.evidencia_intento(id_, sesion), mostrar)

    def ver_captura(self, intento):
        ruta = intento["foto"]
        procesamiento = intento["traza"]["procesamiento"] or {}
        recortes = (procesamiento.get("recortes") or {}).get("recortes", ())
        evidencias = [{"ruta": ruta, "rol": "original", "limites": None, "nombre": "Foto completa"}] if ruta else []
        evidencias.extend({"ruta": r.get("archivo") or ruta, "rol": "recorte", "limites": r["limites"], "nombre": str(i)}
                          for i, r in enumerate(recortes, 1))
        dialogo = QDialog(self)
        dialogo.setWindowTitle(f"Captura {intento['numero']}" if ruta else "Intento sin fotografía")
        dialogo.resize(820, 600)
        tabs = QTabWidget()
        QVBoxLayout(dialogo).addWidget(tabs)
        tabs.addTab(VisorEvidencias(self.acciones.v.servicio, evidencias), "Fotografía y recortes")
        lecturas = QListWidget()
        lecturas.setWordWrap(True)
        for r in intento["lecturas"]:
            item = QListWidgetItem(f"#{r['id']} {r['codigo'] or 'Sin código'} ({r['tipo']})")
            item.setData(DATO, r["id"])
            lecturas.addItem(item)
        def abrir(item=None):
            item = item or lecturas.currentItem()
            if item:
                self.acciones.detalle(item.data(DATO), dialogo, foto_intento=ruta)
        pagina = QWidget()
        layout = QVBoxLayout(pagina)
        layout.addWidget(lecturas)
        ver = boton("Abrir lectura", abrir)
        ver.setEnabled(False)
        layout.addWidget(ver)
        lecturas.currentItemChanged.connect(lambda actual, _: ver.setEnabled(actual is not None))
        lecturas.itemActivated.connect(abrir)
        tabs.addTab(pagina, f"Lecturas ({lecturas.count()})")
        tabs.addTab(texto_solo(json.dumps(intento, ensure_ascii=False, indent=2)), "Traza técnica")
        dialogo.exec()
        dialogo.deleteLater()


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

    def mostrar(self, sesiones, grupos):
        self.sesiones = sesiones
        self.grupos = {s["id"]: [] for s in sesiones}
        for g in grupos:
            self.grupos[g["sesion_id"]].append(g)
        self.marcadas.intersection_update(self.grupos)
        self.renderizar()

    def renderizar(self, *_):
        elegido = None
        texto = self.buscar.text().strip().casefold()
        with QSignalBlocker(self.lista):
            self.lista.clear()
            for s in self.sesiones:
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
