import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from Compartido.identificadores import Clase, Validacion
from Interfaz.componentes import boton, desplazable, etiqueta, tarjeta
from Interfaz.visor_json import VisorJSON
from Registros.dialogos import VisorEvidencias, fecha_local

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
        evidencias.extend({"ruta": ruta or r.get("archivo"), "rol": "recorte", "limites": r["limites"], "nombre": str(i)}
                          for i, r in enumerate(recortes, 1))
        dialogo = QDialog(self)
        dialogo.setWindowTitle(f"Captura {intento['numero']}" if ruta else "Intento sin fotografía")
        dialogo.resize(820, 600)
        tabs = QTabWidget()
        QVBoxLayout(dialogo).addWidget(tabs)
        fotos = VisorEvidencias(self.acciones.v.servicio, evidencias,
                                detecciones=procesamiento.get("detecciones_originales", ()))
        tabs.addTab(fotos, "Fotografía y recortes")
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
        tabs.addTab(VisorJSON(json.dumps(intento, ensure_ascii=False, indent=2)), "Traza técnica")
        dialogo.exec()
        dialogo.deleteLater()


def tarjeta_identificador(grupo, corregir, incluir, descartar):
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
    fila.addWidget(boton("Corregir", corregir))
    if not grupo["codigo_pendiente"] and not grupo["seleccionada"]:
        fila.addWidget(boton("Incluir", incluir))
    if grupo["seleccionada"] or not grupo.get("rechazada"):
        fila.addWidget(boton("Descartar", descartar))
    fila.addStretch(1)
    return marco, cabecera
