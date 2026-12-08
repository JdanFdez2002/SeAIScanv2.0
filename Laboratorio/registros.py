"""Consulta maestro-detalle de la jornada y sus evidencias."""
from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QSplitter,
                               QTabWidget, QVBoxLayout, QWidget)

from Interfaz.columnas import Columnas
from Interfaz.componentes import boton, etiqueta
from Interfaz.visor_json import VisorJSON
from Laboratorio.camiones import Camiones, decision
from Laboratorio.formularios import Formulario, opciones, texto_dato
from Registros.dialogos import FechaTabla, VisorEvidencias, fecha_local, llenar, tabla


VISTAS = {
    "Jornada": ("jornada", ("nombre", "fecha", "responsable", "estado")),
    "Inspecciones": ("inspecciones", ("id", "nombre", "inicio", "fin")),
    "Objetivos": ("objetivos", ("tipo", "descripcion", "sesion_id", "capturas", "estado_referencia", "estado_captura")),
    "Capturas e intentos": ("intentos", ("inicio", "sesion_id", "estado", "origen", "disparo")),
    "Lecturas": ("lecturas", ("id", "codigo", "tipo", "texto_original", "decision", "sesion_id")),
    "Intervenciones": ("intervenciones", ("instante", "accion", "operador", "lectura", "objetivo")),
    "Referencias": ("referencias", ("instante", "objetivo", "estado", "codigos", "operador")),
    "Observaciones": ("observaciones", ("instante", "texto", "categorias", "sesion_id", "objetivo", "intento")),
    "Asociaciones de captura": ("objetivos_intento", ("intento", "objetivo", "previsto", "evaluado", "numero_revisado")),
    "Revisiones de objetivos": ("revisiones_objetivo", ("instante", "intento", "objetivo", "evaluado", "operador", "motivo")),
    "Revisiones de detección": ("revisiones_deteccion", ("instante", "intento", "deteccion", "estado", "operador")),
    "Cambios de jornada": ("cambios", ("instante", "estado")),
    "Correcciones de jornada": ("ediciones", ("instante", "operador", "anterior", "posterior")),
    "Períodos de Principal": ("periodos_principal", ("inicio", "fin", "interrumpido")),
    "Bajas operativas": ("bajas_operativas", ("instante", "entidad", "fuente")),
}
FECHAS = {"fecha", "inicio", "fin", "instante"}

TITULOS = {"id": "ID", "sesion_id": "Camión", "estado_referencia": "Verificación", "estado_captura": "Cobertura",
           "numero_revisado": "Intento revisado", "descripcion": "Descripción", "codigos": "Códigos",
           "codigo": "Código", "texto_original": "Texto original", "decision": "Decisión", "categorias": "Categorías",
           "deteccion": "Detección", "fin": "Cierre"}


class RegistrosCampo(QWidget):
    def __init__(self, ventana):
        super().__init__()
        self.v = ventana
        self.datos = {}
        self.objetivos = self.intentos = self.lecturas = {}
        self.filas = []
        layout = QVBoxLayout(self)
        self.split = QSplitter()
        layout.addWidget(self.split, 1)
        self.camiones = Camiones(ventana.prefs)
        self.split.addWidget(self.camiones)
        panel = QWidget()
        lateral = QVBoxLayout(panel)
        self.ambito = etiqueta("Detalle de la jornada", "subtitulo")
        lateral.addWidget(self.ambito)
        barra = QHBoxLayout()
        self.tipo = opciones((nombre, nombre) for nombre in VISTAS)
        self.tipo.setCurrentText("Inspecciones")
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Filtrar detalle técnico")
        barra.addWidget(self.tipo)
        barra.addWidget(self.busca, 1)
        lateral.addLayout(barra)
        self.split_detalle = QSplitter(Qt.Orientation.Vertical)
        lateral.addWidget(self.split_detalle, 1)
        self.lista = tabla([], multiple=True)
        self.split_detalle.addWidget(self.lista)
        self.anchos = Columnas(self.lista, self.lista.horizontalHeader(),
                               preferencias=ventana.prefs, clave="anchos_detalle")
        detalle = QWidget()
        col = QVBoxLayout(detalle)
        self.split_detalle.addWidget(detalle)
        self.detalle = QPlainTextEdit()
        self.detalle.setReadOnly(True)
        col.addWidget(self.detalle)
        self.evidencia = boton("Abrir evidencia", self.ver_evidencia)
        self.revisar = boton("Revisar selección", self.revision)
        self.anotar = boton("Agregar observación", self.observacion)
        for w in (self.evidencia, self.revisar, self.anotar):
            col.addWidget(w)
        self.alta = boton("Registrar objetivo físico", self.agregar_objetivo)
        self.plan = boton("Evaluar los objetivos seleccionados", self.preparar)
        self.extra = boton("Intento manual adicional", lambda: self.v.capturar("adicional manual"))
        for w in (self.alta, self.plan, self.extra):
            col.addWidget(w)
        self.split.addWidget(panel)
        self.split.setSizes([700, 440])
        self.tipo.currentIndexChanged.connect(self.render)
        self.camiones.cambio.connect(self.cambiar_contexto)
        self.busca.textChanged.connect(self.render)
        self.lista.itemSelectionChanged.connect(self.mostrar)
        self.lista.itemDoubleClicked.connect(lambda *_: self.ver_evidencia() if self.evidencia.isEnabled() else self.revision())

    def actualizar(self, datos):
        misma = self.datos.get("id") == datos.get("id")
        self.datos = datos
        self.objetivos = {o["id"]: o for o in datos.get("objetivos", [])}
        self.intentos = {i["id"]: i for i in datos.get("intentos", [])}
        self.lecturas = {l["id"]: l for l in datos.get("lecturas", [])}
        self.sugeridos = {l for i in self.intentos.values() for l in (i["sugeridos"] or [])}
        self.camiones.actualizar(datos, self.sugeridos)
        self.render(conservar=misma)

    def cambiar_contexto(self):
        seleccion = self.camiones.seleccion()
        if len(seleccion) == 1:
            categoria, sesion, _ = next(iter(seleccion))
            if categoria == "inspecciones" and sesion is None:
                categoria = "intentos"
            nombre = next(k for k, (clave, _) in VISTAS.items() if clave == categoria)
            with QSignalBlocker(self.tipo):
                self.tipo.setCurrentText(nombre)
        with QSignalBlocker(self.busca):
            self.busca.clear()
        self.render()

    @staticmethod
    def identidad(fila):
        if "id" in fila:
            return fila["id"]
        return tuple(fila.get(k) for k in ("intento", "objetivo", "instante", "entidad", "fuente"))

    def sesion(self, fila):
        if self.clave == "inspecciones":
            return fila["id"]
        if self.clave in ("lecturas", "intentos", "objetivos"):
            return fila["sesion_id"]
        return (fila.get("sesion_id") or self.objetivos.get(fila.get("objetivo"), {}).get("sesion_id")
                or self.intentos.get(fila.get("intento"), {}).get("sesion_id")
                or self.lecturas.get(fila.get("lectura"), {}).get("sesion_id"))

    def render(self, *_, conservar=False):
        previas = {self.identidad(f) for f in self.seleccion()} if conservar else set()
        posicion = self.lista.verticalScrollBar().value()
        self.clave, campos = VISTAS[self.tipo.currentText()]
        filas = self.datos.get(self.clave, [])
        if self.clave == "jornada" and self.datos:
            filas = [{k: v for k, v in self.datos.items() if not isinstance(v, list)}]
        if self.clave == "intentos":
            filas = [dict(f, origen=f["entrada"]["origen"], disparo=f["entrada"].get("disparo")) for f in filas]
        if self.clave == "lecturas":
            filas = [dict(f, decision=decision(f, self.sugeridos)) for f in filas]
        seleccion = self.camiones.seleccion()
        sesiones = {s for _, s, _ in seleccion}
        padres = {s for categoria, s, _ in seleccion if categoria == "inspecciones"}
        elegidos = {id_ for categoria, _, id_ in seleccion if categoria == self.clave}
        nombres = [s["nombre"] for s in self.datos.get("inspecciones", []) if s["id"] in sesiones]
        if None in sesiones:
            nombres.append("Capturas y lecturas independientes")
        globales = {"jornada", "ediciones", "cambios", "periodos_principal", "bajas_operativas"}
        if self.clave in globales:
            self.ambito.setText("Detalle de la jornada")
        elif len(nombres) > 1:
            self.ambito.setText(f"{len(nombres)} grupos seleccionados")
        else:
            self.ambito.setText(nombres[0] if nombres else "Detalle de la jornada")
        buscar = self.busca.text().strip().casefold()
        visibles, celdas = [], []
        for fila in filas:
            if sesiones and self.clave not in globales and self.sesion(fila) not in sesiones:
                continue
            if elegidos and self.sesion(fila) not in padres and fila.get("id") not in elegidos:
                continue
            valores = [fecha_local(fila.get(k)) if k in FECHAS else texto_dato(fila.get(k)) for k in campos]
            if buscar and buscar not in " ".join([*valores, *(texto_dato(fila.get(k)) for k in campos if k in FECHAS),
                                             str(fila.get("id", ""))]).casefold():
                continue
            visibles.append(fila)
            celdas.append(valores)
        self.filas = visibles
        with QSignalBlocker(self.lista):
            self.lista.setSortingEnabled(False)
            self.lista.setColumnCount(len(campos))
            self.lista.setHorizontalHeaderLabels([TITULOS.get(k, k.capitalize()) for k in campos])
            llenar(self.lista, celdas, ajustar_columnas=False)
            for columna, campo in enumerate(campos):
                if campo in FECHAS:
                    for i, fila in enumerate(visibles):
                        self.lista.setItem(i, columna, FechaTabla(fila.get(campo)))
            for i in range(len(visibles)):
                self.lista.item(i, 0).setData(Qt.ItemDataRole.UserRole, i)
            self.lista.setSortingEnabled(True)
            for n in range(self.lista.rowCount()):
                fila = visibles[self.lista.item(n, 0).data(Qt.ItemDataRole.UserRole)]
                if self.identidad(fila) in previas:
                    flags = QItemSelectionModel.SelectionFlag
                    self.lista.selectionModel().select(self.lista.model().index(n, 0), flags.Select | flags.Rows)
            if visibles and not self.lista.selectionModel().selectedRows() and not (conservar and not previas):
                self.lista.selectRow(0)
            if conservar:
                self.lista.verticalScrollBar().setValue(posicion)
        self.anchos.contexto = self.clave
        self.anchos.identificadores = tuple(i for i, campo in enumerate(campos) if campo in ("codigo", "codigos"))
        self.anchos.programar()
        self.mostrar()

    def seleccion(self):
        return [self.filas[self.lista.item(i.row(), 0).data(Qt.ItemDataRole.UserRole)]
                for i in self.lista.selectionModel().selectedRows()]

    def captura(self):
        seleccion = self.seleccion()
        if len(seleccion) == 1:
            fila = seleccion[0]
            id_ = fila["id"] if self.clave == "intentos" else fila.get("intento_id") or fila.get("intento")
            return self.intentos.get(id_)

    def mostrar(self):
        seleccion = self.seleccion()
        self.alta.setVisible(self.clave == "inspecciones")
        self.alta.setEnabled(len(seleccion) == 1 or (not seleccion and self.datos.get("estado") == "activa"))
        self.plan.setVisible(self.clave == "objetivos")
        captura_local = self.datos.get("estado") == "activa" and not (self.datos.get("registro_principal") or {}).get("activo")
        self.plan.setEnabled(bool(captura_local and seleccion and self.v.activa and all(
            o["sesion_id"] == self.v.activa["id"] for o in seleccion)))
        self.extra.setVisible(bool(captura_local and self.v.activa and self.clave == "intentos"))
        cap = self.captura()
        self.evidencia.setEnabled(bool(cap or (self.clave == "lecturas" and len(seleccion) == 1)))
        self.revisar.setEnabled(len(seleccion) == 1 and self.clave in (
            "objetivos", "intentos", "lecturas", "objetivos_intento", "referencias", "inspecciones"))
        self.anotar.setEnabled(len(seleccion) == 1)
        if len(seleccion) != 1:
            self.detalle.setPlainText(f"{len(seleccion)} registros seleccionados")
            return
        fila = seleccion[0]
        lineas = [f"{TITULOS.get(k, k.capitalize())}: {texto_dato(v)}" for k, v in fila.items() if k != "traza"]
        if self.clave == "intentos":
            lineas.append("Lecturas de esta captura")
            for lectura in self.lecturas.values():
                if lectura["intento_id"] == fila["id"]:
                    lineas.append(f"{lectura['tipo']}: {lectura['texto_original']}  {decision(lectura, self.sugeridos)}")
        self.detalle.setPlainText("\n".join(lineas))

    def agregar_objetivo(self):
        filas = self.seleccion()
        if self.clave == "inspecciones" and len(filas) == 1:
            self.v.agregar_objetivo(filas[0]["id"])
        elif self.clave == "inspecciones" and not filas:
            self.v.agregar_objetivo(self.v.activa["id"] if self.v.activa else None)

    def preparar(self):
        if self.v.tarea:
            return
        self.v.nueva_serie()
        self.v.plan = tuple(o["id"] for o in self.seleccion())
        self.v.tabs.setCurrentIndex(1)
        self.v.aviso(f"Objetivos previstos para la captura: {len(self.v.plan)}")

    def ver_evidencia(self):
        cap = self.captura()
        if not cap:
            seleccion = self.seleccion()
            if self.clave == "lecturas" and len(seleccion) == 1:
                motor = self.v.lab.coordinador
                def mostrar(lectura):
                    dlg = QDialog(self)
                    dlg.setWindowTitle("Evidencias de la lectura")
                    dlg.resize(850, 620)
                    QVBoxLayout(dlg).addWidget(VisorEvidencias(motor, lectura["evidencias"]))
                    dlg.exec()
                self.v.ejecutar(lambda: motor.registros.detalle(seleccion[0]["id"]), mostrar)
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Evidencias de la captura")
        dlg.resize(850, 620)
        layout = QVBoxLayout(dlg)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        fotos = [dict(rol="original", nombre=cap["entrada"]["origen"], ruta=cap["foto"], limites=None)]
        traza = cap["traza"]
        recortes = ((traza["procesamiento"] or {}).get("recortes") or {}).get("recortes", [])
        for n, recorte in enumerate(recortes, 1):
            fotos.append(dict(rol="recorte", nombre=str(n), ruta=cap["foto"], limites=recorte["limites"]))
        cajas = (traza["procesamiento"] or {}).get("detecciones_originales", [])
        tabs.addTab(VisorEvidencias(self.v.lab.coordinador, fotos, detecciones=cajas), "Original y recortes")
        tecnico = VisorJSON(texto_dato(traza))
        tabs.addTab(tecnico, "Resultados y traza")
        if cajas and cap["estado"] != "en curso":
            def revision():
                if self.revisar_deteccion(cap, cajas):
                    dlg.accept()
            layout.addWidget(boton("Revisar detección", revision))
        dlg.exec()

    def revisar_deteccion(self, cap, cajas):
        if self.v.tarea:
            return False
        dlg = Formulario(self, "Revisar detección de la captura")
        caja = dlg.campo("Detección", opciones((f"{n + 1}. {c['label']}", n) for n, c in enumerate(cajas)))
        estado = dlg.campo("Dictamen", opciones((e.capitalize(), e) for e in ("confirmada", "falso positivo", "sin resolver")))
        obj = dlg.campo("Objetivo físico", self.v.selector_objetivo(cap["sesion_id"]))
        operador = dlg.texto("Operador", self.v.prefs.value("operador", "") or self.datos.get("responsable"))
        def campos(*_):
            obj.setEnabled(estado.currentData() == "confirmada")
        estado.currentIndexChanged.connect(campos)
        campos()
        if dlg.aceptar():
            self.v.mutar(self.v.campo.revisar_deteccion, cap["id"], caja.currentData(), estado.currentData(),
                         operador.text().strip(), objetivo=obj.currentData() if obj.isEnabled() else None)
            return True
        return False

    def revision(self):
        seleccion = self.seleccion()
        if len(seleccion) != 1:
            return
        f = seleccion[0]
        if self.clave in ("objetivos", "referencias"):
            self.v.verificar(f["id"] if self.clave == "objetivos" else f["objetivo"])
        elif self.clave == "lecturas":
            self.v.intervenir(f)
        elif self.clave in ("intentos", "objetivos_intento"):
            self.v.revisar_asociacion(self.captura(), f.get("objetivo"))
        elif self.clave == "inspecciones":
            self.v.ambiente(f["id"])

    def observacion(self):
        filas = self.seleccion()
        if len(filas) == 1:
            f = filas[0]
            cap = self.captura()
            self.v.observar(objetivo=f["id"] if self.clave == "objetivos" else f.get("objetivo"),
                            intento=cap["id"] if cap else None, sesion=self.sesion(f))
