"""Aplicación independiente para evaluaciones de terreno."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import sqlite3
import sys
from time import monotonic
from uuid import uuid4

if __name__ == "__main__" and not __package__:
    os.chdir(Path(__file__).resolve().parents[1])
    os.execv(sys.executable, [sys.executable, "-m", "Laboratorio.laboratorio", *sys.argv[1:]])

from PySide6.QtCore import QEvent, QItemSelectionModel, QSettings, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QInputDialog, QLineEdit, QMainWindow, QMessageBox, QTableWidget,
                               QSizePolicy, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from Compartido.identificadores import Clase
from Configuracion.camara import load_camera_settings
from Configuracion.seguimiento import load_tracking_settings
from Interfaz.columnas import Columnas
from Interfaz.componentes import (LECTURA_PROTEGIDA, LecturaProtegida, aplicar_tema, boton,
                                  confirmar, etiqueta, mensaje)
from Interfaz.inspeccion import PanelInspeccion, tarjeta_identificador
from Laboratorio import AccionCampo, EstadoReferencia, MotorLaboratorio
from Laboratorio.formularios import (Formulario, categorias_marcables, condiciones, datos_jornada,
                                     nombre_objetivo, opciones, texto_dato)
from Laboratorio.fuentes import Fuentes
from Laboratorio.registros import RegistrosCampo
from Registros.seleccion import agrupar
from Registros.dialogos import Correccion, FechaTabla, fecha_local, llenar, tabla


TIPOS = (Clase.PATENTE, Clase.CONTENEDOR, Clase.PRECINTO)
ROL = Qt.ItemDataRole.UserRole


def filas_seleccionadas(vista):
    return [vista.item(i.row(), 0).data(ROL) for i in vista.selectionModel().selectedRows()]


def cargar_tabla(vista, filas, seleccion=()):
    with QSignalBlocker(vista):
        vista.setSortingEnabled(False)
        llenar(vista, [valores for _, valores in filas], ajustar_columnas=False)
        for n, (id_, valores) in enumerate(filas):
            fecha = FechaTabla(valores[0])
            fecha.setData(ROL, id_)
            vista.setItem(n, 0, fecha)
        vista.setSortingEnabled(True)
        for n in range(vista.rowCount()):
            if vista.item(n, 0).data(ROL) in seleccion:
                vista.selectionModel().select(vista.model().index(n, 0),
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)


class TablaJornadas(QTableWidget):
    espacio_vacio = Signal()

    def mousePressEvent(self, evento):
        if not self.indexAt(evento.position().toPoint()).isValid():
            self.clearSelection()
            self.espacio_vacio.emit()
            return
        super().mousePressEvent(evento)


class Laboratorio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SeAIScan, Laboratorio de terreno")
        self.resize(1240, 820)
        self.prefs = QSettings("SVTI", "SeAIScan Laboratorio")
        self.cola = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Laboratorio")
        self.lab = self.fuentes = self.tarea = None
        self.cerrando = self.cerrado = self.avanzar = self.capturando = False
        self.jornadas = []
        self.datos = {}
        self.id_jornada = self.prefs.value("jornada") or None
        self.seleccion_jornadas = {self.id_jornada} if self.id_jornada else set()
        self.seleccion_inicial = not self.prefs.contains("jornada")
        self.recargar = False
        self.version = None
        self.revisar_pendientes = 0
        self.proxima_consulta = 0
        self.ultimo = self.activa = None
        self.serie = uuid4().hex
        self.plan = ()
        self.tabs = QTabWidget()
        centro = QWidget()
        layout = QVBoxLayout(centro)
        barra = QHBoxLayout()
        self.titulo = etiqueta("Seleccione una jornada", "cabecera")
        barra.addWidget(self.titulo, 1)
        tema = opciones(((t, t) for t in ("Oscuro", "Claro")), self.prefs.value("tema", "Oscuro"))
        self.tema_control = tema
        tema.currentTextChanged.connect(self.tema)
        layout.addLayout(barra)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(centro)
        self.tema(tema.currentText())
        if self.prefs.contains("geometria"):
            self.restoreGeometry(self.prefs.value("geometria"))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pulso)
        self.timer.start(40)
        self.ejecutar(self.abrir_motor, self.inicializar)

    def tema(self, tema):
        self.prefs.setValue("tema", tema)
        aplicar_tema(tema == "Oscuro")

    @staticmethod
    def abrir_motor():
        camara = load_camera_settings()
        return MotorLaboratorio(seguimiento=replace(load_tracking_settings(), detection_enabled=True)), camara

    def inicializar(self, recursos):
        self.lab, camara = recursos
        if self.cerrando:
            return
        self.campo = self.lab.campo
        self.monitor = self.campo.observar_cambios()
        self.pagina_jornadas()
        self.pagina_evaluacion(camara)
        self.registros = RegistrosCampo(self)
        self.tabs.addTab(self.registros, "Historial")
        self.resultados = tabla(["Camión", "Identificadores seleccionados", "Cierre"])
        self.anchos_resultados = Columnas(self.resultados, self.resultados.horizontalHeader(), identificadores=(1,),
                                         preferencias=self.prefs, clave="anchos_resultados")
        self.tabs.addTab(self.resultados, "Resultados")
        config = QWidget()
        ajustes = QVBoxLayout(config)
        ajustes.addWidget(etiqueta("Tema de la aplicación", "subtitulo"))
        ajustes.addWidget(self.tema_control)
        ajustes.addWidget(etiqueta("Operador de la evaluación", "subtitulo"))
        self.autor = QLineEdit(self.prefs.value("operador", ""))
        self.autor.editingFinished.connect(lambda: self.prefs.setValue("operador", self.autor.text().strip()))
        ajustes.addWidget(self.autor)
        ajustes.addStretch()
        self.tabs.addTab(config, "Configuración")
        self.tabs.currentChanged.connect(self.cambiar_pestana)
        for clave, split in (("jornadas_split", self.split_jornadas), ("evaluacion", self.split),
                            ("evaluacion_vertical", self.fuentes.split),
                            ("registros", self.registros.split), ("detalle_historial", self.registros.split_detalle)):
            if self.prefs.contains(clave):
                split.restoreState(self.prefs.value(clave))
        self.refrescar()

    def ejecutar(self, trabajo, listo=None):
        if self.tarea is not None or self.cerrando:
            return False
        self.tarea = (self.cola.submit(trabajo), listo)
        self.disponibilidad()
        return True

    def aviso(self, texto):
        self.statusBar().showMessage(str(texto), 15000)

    def pulso(self):
        if self.tarea and self.tarea[0].done():
            futuro, listo = self.tarea
            self.tarea = None
            try:
                resultado = futuro.result()
                if listo and (not self.cerrando or self.lab is None):
                    listo(resultado)
            except Exception as exc:
                self.aviso(exc)
                self.version = None
                if self.lab is None:
                    mensaje(self, "No se pudo abrir Laboratorio", str(exc))
                elif self.capturando:
                    self.fuentes.auto.setChecked(False)
                    self.estado_captura.setText(str(exc))
                    if not self.cerrando:
                        self.refrescar()
            finally:
                if self.capturando:
                    self.capturando = False
                    if self.avanzar and not self.tarea and not self.cerrando:
                        self.siguiente()
                self.disponibilidad()
        if self.cerrando and not self.tarea:
            self.terminar_cierre()

        elif (self.fuentes and not self.tarea and not self.cerrando and
              QApplication.activeModalWidget() is None):
            if self.recargar:
                self.refrescar()
            elif self.tabs.currentIndex() in (0, 2) and monotonic() >= self.proxima_consulta:
                self.proxima_consulta = monotonic() + 2
                try:
                    version = self.monitor.execute("PRAGMA data_version").fetchone()[0]
                except sqlite3.OperationalError:
                    return
                pendientes = any(j["pendiente"] for j in self.jornadas)
                if self.version != version or (pendientes and monotonic() >= self.revisar_pendientes):
                    solo_lista = self.version == version
                    self.revisar_pendientes = monotonic() + 15
                    self.version = version
                    self.refrescar(solo_lista=solo_lista)

    def refrescar(self, jornada=None, *, solo_lista=False):
        if jornada:
            self.seleccion_jornadas = {jornada}
        seleccion = self.seleccion_jornadas.copy()
        destino = next(iter(seleccion)) if len(seleccion) == 1 else None
        if self.tarea:
            self.recargar = True
            return
        self.recargar = False
        inicial = self.seleccion_inicial

        def leer():
            jornadas = self.campo.listar_jornadas()
            if solo_lista:
                return jornadas
            elegida = next((j["id"] for j in jornadas if j["id"] == destino), None)
            if inicial and not seleccion and jornadas:
                elegida = next((j["id"] for j in jornadas if j["estado"] == "activa"), jornadas[-1]["id"])
            datos = self.campo.consultar_jornada(elegida) if elegida else {}
            capturas = {c["id"]: c for c in datos.get("intentos", [])}
            grupos = agrupar([dict(l, jornada=elegida, objetivo=l["objetivo"] or
                capturas.get(l["intento_id"], {}).get("entrada", {}).get("serie_provisional") or l["intento_id"])
                for l in datos.get("lecturas", [])])
            return jornadas, datos, self.campo.categorias(), grupos

        def mostrar(resultado):
            if seleccion != self.seleccion_jornadas:
                return
            if QApplication.activeModalWidget() is not None:
                self.recargar = True
                return
            if solo_lista:
                if self.jornadas != resultado:
                    self.jornadas = resultado
                    self.render_jornadas()
                return
            self.seleccion_inicial = False
            if inicial and resultado[1]:
                self.seleccion_jornadas = {resultado[1]["id"]}
            self.actualizar(resultado)
        self.ejecutar(leer, mostrar)

    def actualizar(self, resultado):
        self.jornadas, self.datos, self.categorias, self.grupos = resultado
        jornada = self.datos.get("id")
        if jornada != self.id_jornada:
            self.ultimo = None
            self.nueva_serie()
            self.fuentes.detener()
        self.id_jornada = jornada
        self.prefs.setValue("jornada", jornada or "")
        self.activa = next((s for s in self.datos.get("inspecciones", []) if s["fin"] is None), None)
        nombre = self.datos.get("nombre", "Seleccione una jornada")
        procedencia = self.datos.get("registro_principal") or {}
        origen = ", registro de Principal" if procedencia.get("activo") else ", datos de Principal" if procedencia else ""
        if procedencia.get("cierre"):
            origen = ", cierre solicitado"
        self.titulo.setText(f"{nombre} ({self.datos['estado']}{origen})" if jornada else nombre)
        self.seleccion_jornadas.intersection_update(j["id"] for j in self.jornadas)
        self.render_jornadas()
        self.render_evaluacion()
        self.registros.actualizar(self.datos)
        if self.avanzar:
            self.siguiente()

    def mutar(self, funcion, *args, **kwargs):
        self.ejecutar(lambda: funcion(*args, **kwargs), lambda _: self.refrescar())

    def pagina_jornadas(self):
        pagina = QWidget()
        layout = QVBoxLayout(pagina)
        barra = QHBoxLayout()
        self.busca_jornadas = QLineEdit()
        self.busca_jornadas.setPlaceholderText("Buscar por nombre, fecha, ubicación o responsable")
        self.filtro = opciones((t, t) for t in ("Todas", "creada", "activa", "finalizada"))
        self.crear = boton("Crear jornada", self.crear_jornada)
        self.crear.setObjectName("primario")
        barra.addWidget(self.busca_jornadas, 1)
        barra.addWidget(self.filtro)
        layout.addLayout(barra)
        self.lista_jornadas = tabla(["Fecha", "Jornada", "Ubicación", "Responsable", "Estado"], multiple=True, clase=TablaJornadas)
        expandir = QSizePolicy.Policy.Expanding
        self.lista_jornadas.setSizePolicy(expandir, expandir)
        cabecera = self.lista_jornadas.horizontalHeader()
        cabecera.setDefaultSectionSize(145)
        if self.prefs.contains("columnas_jornadas"):
            cabecera.restoreState(self.prefs.value("columnas_jornadas"))
        self.anchos_jornadas = Columnas(self.lista_jornadas, cabecera, preferencias=self.prefs,
                                       clave="anchos_jornadas", conservar_anchos=self.prefs.contains("columnas_jornadas"))
        self.lista_jornadas.setItemDelegate(LecturaProtegida(self.lista_jornadas, 1))
        self.split_jornadas = QSplitter()
        self.split_jornadas.setChildrenCollapsible(False)
        layout.addWidget(self.split_jornadas, 1)
        self.split_jornadas.addWidget(self.lista_jornadas)
        panel = QWidget()
        acciones = QVBoxLayout(panel)
        acciones.setAlignment(Qt.AlignmentFlag.AlignTop)
        acciones.addWidget(self.crear)
        self.detalle_jornada = etiqueta("")
        acciones.addWidget(self.detalle_jornada)
        self.split_jornadas.addWidget(panel)
        self.split_jornadas.setSizes([850, 320])
        self.split_jornadas.setStretchFactor(0, 1)
        self.split_jornadas.setStretchFactor(1, 0)
        self.editar = boton("Corregir jornada", self.editar_jornada)
        self.transicion = boton("Iniciar jornada", self.transitar)
        self.eliminar = boton("Eliminar jornadas", self.eliminar_jornadas)
        self.nota = boton("Agregar acotación", self.observar)
        for b in (self.editar, self.transicion, self.nota, self.eliminar):
            acciones.addWidget(b)
        self.busca_jornadas.textChanged.connect(self.render_jornadas)
        self.filtro.currentIndexChanged.connect(self.render_jornadas)
        self.lista_jornadas.espacio_vacio.connect(self.recuperar_activa)
        self.lista_jornadas.itemSelectionChanged.connect(self.seleccionar_jornadas)
        self.lista_jornadas.itemSelectionChanged.connect(self.recuperar_activa)
        self.tabs.addTab(pagina, "Jornadas")

    def render_jornadas(self, *_):
        buscar = self.busca_jornadas.text().strip().casefold()
        estado = self.filtro.currentData()
        filas = []
        for j in self.jornadas:
            valores = [j[k] or "" for k in ("fecha", "nombre", "ubicacion", "responsable", "estado")]
            if estado in ("Todas", j["estado"]) and buscar in " ".join([*valores, fecha_local(valores[0])]).casefold():
                filas.append((j["id"], valores))
        vista = self.lista_jornadas
        x, y = vista.horizontalScrollBar().value(), vista.verticalScrollBar().value()
        cargar_tabla(vista, filas, self.seleccion_jornadas)
        self.anchos_jornadas.programar()
        protegidas = {j["id"]: j for j in self.jornadas if j["estado"] == "activa" or j["pendiente"]}
        for n in range(vista.rowCount()):
            j = protegidas.get(vista.item(n, 0).data(ROL))
            if j:
                for col in range(vista.columnCount()):
                    vista.item(n, col).setData(LECTURA_PROTEGIDA, True)
                motivo = "Jornada activa" if j["estado"] == "activa" else "Entrega pendiente de verificar"
                vista.item(n, 1).setToolTip("Protegida: " + motivo)
        vista.horizontalScrollBar().setValue(x)
        vista.verticalScrollBar().setValue(y)
        self.seleccionar_jornadas()
        limite = self.datos.get("max_intentos") or "Sin límite"
        ambiente = texto_dato(self.datos.get("condiciones"))
        self.detalle_jornada.setText(f"{self.datos.get('nombre', '')}\nMáximo por objetivo: {limite}\nCondiciones: {ambiente}" if self.datos else "")
        self.disponibilidad()

    def crear_jornada(self):
        try:
            valores = datos_jornada(self)
        except ValueError as exc:
            self.aviso(exc)
            return
        if valores:
            self.ejecutar(lambda: self.lab.crear_jornada(**valores), self.refrescar)

    def seleccionar_jornadas(self):
        seleccion = set(filas_seleccionadas(self.lista_jornadas))
        if not seleccion:
            activas = {j["id"] for j in self.jornadas if j["estado"] == "activa"}
            for fila in range(self.lista_jornadas.rowCount()):
                id_ = self.lista_jornadas.item(fila, 0).data(ROL)
                if id_ in activas:
                    with QSignalBlocker(self.lista_jornadas):
                        self.lista_jornadas.selectRow(fila)
                    seleccion = {id_}
                    break
        if seleccion != self.seleccion_jornadas:
            self.seleccion_jornadas = seleccion
            self.recargar = True
        self.disponibilidad()

    def recuperar_activa(self):
        if not self.seleccion_jornadas and any(j["estado"] == "activa" for j in self.jornadas):
            with QSignalBlocker(self.busca_jornadas), QSignalBlocker(self.filtro):
                self.busca_jornadas.clear()
                self.filtro.setCurrentIndex(0)
            self.render_jornadas()

    def eliminar_jornadas(self):
        ids = tuple(self.seleccion_jornadas)
        botones = QMessageBox.StandardButton
        if ids and confirmar(self, "Eliminar jornadas", f"¿Eliminar las {len(ids)} jornadas seleccionadas "
                             "y sus registros técnicos?", defaultButton=botones.No) == botones.Yes:
            def eliminadas(rutas):
                if rutas:
                    self.aviso(f"Jornadas eliminadas. Quedaron {len(rutas)} archivos huérfanos en disco.")
                self.refrescar()
            self.ejecutar(lambda: self.campo.eliminar_jornadas(ids), eliminadas)

    def editar_jornada(self):
        try:
            valores = datos_jornada(self, self.datos)
        except ValueError as exc:
            self.aviso(exc)
            return
        if valores and (operador := self.operador()):
            self.mutar(self.campo.editar_jornada, self.id_jornada, operador, **valores)

    def transitar(self):
        estado = self.datos["estado"]
        accion = {"creada": self.campo.iniciar_jornada, "activa": self.campo.finalizar_jornada,
                  "finalizada": self.campo.reabrir_jornada}[estado]
        jornada = self.id_jornada
        def terminado(_):
            if estado != "activa":
                self.tabs.setCurrentIndex(1)
            self.refrescar(jornada)
        self.ejecutar(lambda: accion(jornada), terminado)

    def pagina_evaluacion(self, camara):
        pagina = QWidget()
        layout = QVBoxLayout(pagina)
        self.split = QSplitter()
        layout.addWidget(self.split, 1)
        self.fuentes = Fuentes(self.lab, self.prefs, camara)
        self.fuentes.aviso.connect(self.aviso)
        self.fuentes.preparado.connect(lambda: self.capturar("automático"))
        self.split.addWidget(self.fuentes)
        panel = QWidget()
        columna = QVBoxLayout(panel)
        self.siguiente_boton = boton("Siguiente camión", self.siguiente)
        self.siguiente_boton.setObjectName("avance")
        columna.addWidget(self.siguiente_boton)
        self.panel = PanelInspeccion(self)
        columna.addWidget(self.panel, 1)
        self.contadores = etiqueta("")
        columna.addWidget(self.contadores)
        acciones = QHBoxLayout()
        self.condiciones = boton("Condiciones", lambda: self.ambiente(self.activa["id"]))
        self.acotacion = boton("Acotación rápida", self.observar_evaluacion)
        acciones.addWidget(self.condiciones)
        acciones.addWidget(self.acotacion)
        columna.addLayout(acciones)
        self.disparo = boton("Capturar y leer", self.capturar)
        self.disparo.setObjectName("primario")
        self.fuentes.controles_fuente.insertWidget(1, self.disparo)
        self.estado_captura = etiqueta("")
        self.estado_captura.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.estado_captura)
        self.fuentes.serie_nueva.connect(self.nueva_serie)
        self.fuentes.ptz.contenido.layout().addWidget(boton("Leer otro objetivo del camión", self.nueva_serie), 5, 0, 1, 4)
        self.split.addWidget(panel)
        self.split.setSizes([790, 440])
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.tabs.addTab(pagina, "Evaluación")

    def render_evaluacion(self):
        sesion = self.activa["id"] if self.activa else None
        capturas = self.datos.get("intentos", [])
        caps = [c for c in capturas if c["sesion_id"] == sesion]
        self.ultimo = caps[-1]["id"] if caps else None
        self.panel.mostrar(self.activa, [g for g in self.grupos if g["sesion_id"] == sesion])
        sesiones = self.datos.get("inspecciones", [])
        total = sum(c["foto"] is not None for c in capturas)
        camion = sum(c["foto"] is not None for c in caps)
        self.contadores.setText(f"Jornada: {len(sesiones)} camiones, {total} capturas. Camión actual: {camion} capturas.")
        llenar(self.resultados, [(c["nombre"], ", ".join(g["codigo"] for g in self.grupos
              if g["sesion_id"] == c["id"] and g["seleccionada"]), fecha_local(c["fin"]) or "En curso") for c in sesiones], ajustar_columnas=False)
        self.anchos_resultados.programar()

    def nueva_serie(self):
        self.serie = uuid4().hex
        self.plan = ()
        self.fuentes.auto.setChecked(False)

    def tarjeta_lectura(self, grupo, padre=None):
        marco, _ = tarjeta_identificador(grupo, lambda: self.operar(grupo, "corregir"),
            lambda: self.operar(grupo, "incluir"), lambda: self.operar(grupo, "descartar"))
        return marco

    def autor_actual(self):
        autor = self.autor.text().strip()
        if not autor:
            autor = self.operador()
            if autor:
                self.autor.setText(autor)
        return autor

    def operar(self, grupo, accion):
        if self.tarea or not self.activa or grupo["sesion_id"] != self.activa["id"]:
            return
        lectura = next(l for l in self.datos["lecturas"] if l["id"] == grupo["id"])
        autor = self.autor_actual()
        if not autor:
            return
        if accion == "descartar":
            self.mutar(self.campo.descartar_grupo, grupo["ids"], autor, self.activa["id"])
            return
        valores = {}
        if accion == "corregir":
            dlg = Correccion(lectura, self)
            if not dlg.exec():
                return
            valores = dict(codigo=dlg.codigo.text(), tipo=dlg.tipo.currentText(), motivo=dlg.motivo.text())
            modo = AccionCampo.MANUAL if lectura["codigo_pendiente"] else AccionCampo.CORREGIR
            if not lectura["codigo_pendiente"] and valores["codigo"] == lectura["codigo"] and valores["tipo"] != lectura["tipo"]:
                modo = AccionCampo.CLASIFICAR
        elif lectura["tipo"] not in TIPOS:
            tipo, ok = QInputDialog.getItem(self, "Confirmar identificador", "Tipo", list(TIPOS), editable=False)
            if not ok:
                return
            modo, valores = AccionCampo.CLASIFICAR, dict(tipo=tipo)
        else:
            cap = next((c for c in self.datos["intentos"] if c["id"] == lectura["intento_id"]), {})
            modo = AccionCampo.SUGERENCIA if lectura["id"] in (cap.get("sugeridos") or []) else AccionCampo.CANDIDATO
            if lectura["modo"] in ("manual", "corregida") or cap.get("sugeridos") is None:
                modo = AccionCampo.INCLUIR
        self.mutar(self.campo.intervenir, modo, autor, lectura=lectura["id"], **valores)

    def manual(self):
        if self.tarea or not self.activa:
            return
        dlg = Formulario(self, "Agregar identificador")
        codigo = dlg.texto("Código")
        tipo = dlg.campo("Tipo", opciones((t.value, t.value) for t in TIPOS))
        if dlg.aceptar() and (autor := self.autor_actual()):
            self.mutar(self.campo.intervenir, AccionCampo.MANUAL, autor, inspeccion=self.activa["id"],
                       intento=self.ultimo, codigo=codigo.text(), tipo=tipo.currentData())

    def disponibilidad(self):
        if self.fuentes is None:
            return
        libre = self.tarea is None and not self.cerrando and not self.recargar
        desde_principal = (self.datos.get("registro_principal") or {}).get("activo")
        activa = self.datos.get("estado") == "activa" and not desde_principal
        self.fuentes.bloquear_fuente(not libre)
        self.crear.setEnabled(libre)
        unica = bool(self.id_jornada and self.seleccion_jornadas == {self.id_jornada})
        for indice in (1, 2, 3):
            self.tabs.setTabEnabled(indice, unica)
        cierre = (self.datos.get("registro_principal") or {}).get("cierre")
        for control in (self.editar, self.nota, self.transicion):
            control.setVisible(unica)
            control.setEnabled(libre)
        self.transicion.setVisible(unica and not cierre and
            (not self.activa or desde_principal or self.datos.get("estado") != "activa"))
        protegidas = {j["id"] for j in self.jornadas if j["estado"] == "activa" or j["pendiente"]}
        self.eliminar.setVisible(bool(self.seleccion_jornadas) and self.seleccion_jornadas.isdisjoint(protegidas))
        self.eliminar.setEnabled(libre)
        self.transicion.setText({"activa": "Finalizar jornada", "finalizada": "Reabrir jornada"}.get(
            self.datos.get("estado"), "Iniciar jornada"))
        self.disparo.setEnabled(libre and activa)
        self.panel.setEnabled(libre)
        self.condiciones.setEnabled(libre and bool(self.activa))
        self.acotacion.setEnabled(libre and bool(self.id_jornada))
        self.siguiente_boton.setEnabled(bool(self.activa or self.capturando) and (libre or self.capturando)
                                        and not self.avanzar and not self.cerrando and not desde_principal)

    def objetos(self, sesion):
        return [o for o in self.datos.get("objetivos", []) if o["sesion_id"] == sesion]

    def operador(self):
        anterior = self.prefs.value("operador", "") or self.datos.get("responsable") or ""
        operador, ok = QInputDialog.getText(self, "Identificar operador", "Operador", text=anterior)
        if ok and operador.strip():
            self.prefs.setValue("operador", operador.strip())
            return operador.strip()

    def agregar_objetivo(self, sesion=None):
        if self.tarea or not self.id_jornada:
            return
        dlg = Formulario(self, "Agregar objetivo físico")
        tipo = dlg.campo("Tipo", opciones((str(t), str(t)) for t in TIPOS))
        descripcion = dlg.texto("Ubicación o descripción")
        limite = dlg.limite(vacio="Usar el límite de la jornada")
        if dlg.aceptar():
            clase, detalle, maximo = tipo.currentData(), descripcion.text(), limite.value() or None
            jornada = self.id_jornada
            nombre = f"Camión {len(self.datos['inspecciones']) + 1}"
            def guardar():
                camion = sesion or self.campo.iniciar_inspeccion(jornada, nombre)
                self.campo.registrar_objetivo(camion, clase, detalle, max_intentos=maximo)
            self.mutar(guardar)

    def capturar(self, disparo="manual"):
        if (self.tarea or self.avanzar or self.datos.get("estado") != "activa"
                or (self.datos.get("registro_principal") or {}).get("activo")):
            self.fuentes.auto.setChecked(False)
            return
        try:
            solicitud = self.fuentes.solicitud()
        except ValueError as exc:
            self.aviso(exc)
            return
        objetivos = self.plan
        limite = self.datos.get("max_intentos")
        if objetivos and disparo == "automático":
            objetivos = tuple(o["id"] for o in self.objetos(self.activa["id"]) if o["id"] in objetivos
                              and (not (maximo := o["max_intentos"] or limite) or o["capturas"] < maximo))
            if not objetivos:
                self.fuentes.auto.setChecked(False)
                self.aviso("Los objetivos previstos alcanzaron su límite de intentos.")
                return
        usados = sum(c["foto"] is not None and c["entrada"].get("serie_provisional") == self.serie
                     for c in self.datos.get("intentos", []))
        if not objetivos and limite and usados >= limite and disparo != "adicional manual":
            self.fuentes.auto.setChecked(False)
            self.aviso("Límite de la serie alcanzado. Puede iniciar otra serie o registrar un intento adicional en Historial.")
            return
        operador = self.operador() if disparo == "adicional manual" else None
        if disparo == "adicional manual" and not operador:
            return
        self.fuentes.pausar()
        if disparo != "automático":
            self.fuentes.auto.setChecked(False)
        sesion = self.activa["id"] if self.activa else None
        jornada = self.id_jornada
        nombre = f"Camión {len(self.datos.get('inspecciones', [])) + 1}"

        serie = self.serie

        def procesar():
            id_ = sesion if sesion is not None else self.campo.iniciar_inspeccion(jornada, nombre)
            return solicitud(id_, objetivos, disparo=disparo, operador=operador, serie=serie)

        self.capturando = True
        self.estado_captura.setText("Procesando y registrando la captura")
        self.ejecutar(procesar, self.captura_lista)

    def captura_lista(self, resultado):
        self.ultimo = resultado.intento_id
        self.estado_captura.setText(f"{len(resultado.lecturas)} lecturas, {len(resultado.pendientes)} pendientes")
        if resultado.traza.incidencias:
            self.aviso(resultado.traza.incidencias[0].motivo)
        if resultado.lecturas and not resultado.pendientes:
            self.fuentes.auto.setChecked(False)
        self.refrescar()

    def siguiente(self):
        self.fuentes.detener()
        if self.tarea:
            self.avanzar = True
            self.estado_captura.setText("Esperando el registro de la captura")
            self.disponibilidad()
            return
        self.avanzar = False
        if self.activa:
            self.nueva_serie()
            self.estado_captura.clear()
            self.mutar(self.campo.finalizar_inspeccion, self.activa["id"])
        else:
            self.disponibilidad()

    def cambiar_pestana(self, indice):
        if indice != 1:
            self.fuentes.detener()

    def event(self, evento):
        if evento.type() == QEvent.Type.WindowDeactivate and getattr(self, "fuentes", None):
            self.fuentes.detener()
        return super().event(evento)

    def intervenir(self, lectura=None):
        if self.tarea or self.cerrando:
            return
        sesion = lectura["sesion_id"] if lectura else self.activa["id"]
        intento = lectura["intento_id"] if lectura else self.ultimo
        cap = next((c for c in self.datos["intentos"] if c["id"] == intento), {})
        acciones = [AccionCampo.MANUAL] if lectura is None else [
            AccionCampo.REASOCIAR if lectura["objetivo"] else AccionCampo.ASOCIAR]
        if lectura and lectura["codigo_pendiente"]:
            acciones.append(AccionCampo.MANUAL)
        elif lectura:
            if lectura["candidato"] is not None and cap.get("sugeridos") is not None:
                acciones.insert(0, AccionCampo.SUGERENCIA if lectura["id"] in cap["sugeridos"] else AccionCampo.CANDIDATO)
            acciones.extend((AccionCampo.CORREGIR, AccionCampo.CLASIFICAR, AccionCampo.DESCARTAR))
        dlg = Formulario(self, "Revisar lectura" if lectura else "Ingresar código manual")
        if lectura:
            dlg.campo("Resultado vigente", etiqueta(lectura["codigo"] or "Pendiente"))
            if lectura["texto_original"]:
                original = dlg.multiple("Texto original", lectura["texto_original"])
                original.setReadOnly(True)
        accion = dlg.campo("Acción", opciones((a.value.capitalize(), a.value) for a in acciones))
        actual = lectura["objetivo"] if lectura else None
        objetivo = dlg.campo("Objetivo físico", self.selector_objetivo(sesion, actual))
        codigo = dlg.texto("Código", lectura["codigo"] if lectura else "")
        tipo = dlg.campo("Clase", opciones([("Según el objetivo", None), *((str(t), str(t)) for t in TIPOS)]))
        motivo = dlg.texto("Motivo (opcional)")
        operador = dlg.texto("Operador", self.prefs.value("operador", "") or self.datos.get("responsable"))
        def campos(*_):
            valor = AccionCampo(accion.currentData())
            codigo.setEnabled(valor in (AccionCampo.CORREGIR, AccionCampo.MANUAL))
            tipo.setEnabled(valor in (AccionCampo.CLASIFICAR, AccionCampo.MANUAL))
        accion.currentIndexChanged.connect(campos)
        campos()
        if dlg.aceptar():
            valor = AccionCampo(accion.currentData())
            self.mutar(self.campo.intervenir, valor, operador.text().strip(), lectura=lectura["id"] if lectura else None,
                       objetivo=objetivo.currentData(), intento=intento, codigo=codigo.text(),
                       tipo=tipo.currentData() if tipo.isEnabled() else None, motivo=motivo.text().strip() or None)

    def selector_objetivo(self, sesion, actual=None):
        return opciones([("Sin objetivo asignado", None),
                         *((nombre_objetivo(o), o["id"]) for o in self.objetos(sesion))], actual)

    def verificar(self, objetivo, intento=None):
        if self.tarea or self.cerrando:
            return
        obj = next((o for o in self.datos["objetivos"] if o["id"] == objetivo), None)
        if obj is None:
            return
        vigente = next((r for r in reversed(self.datos["referencias"]) if r["objetivo"] == objetivo), {})
        dlg = Formulario(self, "Verificar código real")
        dlg.campo("Objetivo físico", etiqueta(nombre_objetivo(obj)))
        estado = dlg.campo("Estado", opciones(((e.value.capitalize(), e.value) for e in EstadoReferencia),
                                             vigente.get("estado", EstadoReferencia.VERIFICADO)))
        codigos = dlg.multiple("Códigos comprobados, uno por línea", "\n".join(vigente.get("codigos", [])))
        operador = dlg.texto("Operador", self.prefs.value("operador", "") or self.datos.get("responsable"))
        def campos(*_):
            codigos.setEnabled(estado.currentData() == EstadoReferencia.VERIFICADO)
        estado.currentIndexChanged.connect(campos)
        campos()
        if dlg.aceptar():
            valores = tuple(s.strip() for s in codigos.toPlainText().splitlines() if s.strip()) if codigos.isEnabled() else ()
            self.mutar(self.campo.verificar, objetivo, estado.currentData(), operador.text().strip(),
                       codigos=valores, intento=intento)

    def revisar_asociacion(self, cap, objetivo=None):
        if self.tarea or not cap:
            return
        dlg = Formulario(self, "Revisar objetivos evaluados en la captura")
        selector = dlg.campo("Objetivo físico", self.selector_objetivo(cap["sesion_id"], objetivo))
        estado = dlg.campo("Evaluación", opciones([("Evaluado en esta captura", True), ("Retirar asociación", False)]))
        operador = dlg.texto("Operador", self.prefs.value("operador", "") or self.datos.get("responsable"))
        motivo = dlg.texto("Motivo (opcional)")
        if dlg.aceptar():
            if selector.currentData() is None:
                self.aviso("Seleccione un objetivo físico.")
                return
            self.mutar(self.campo.revisar_objetivo_intento, cap["id"], selector.currentData(),
                       estado.currentData(), operador.text().strip(), motivo.text().strip())

    def ambiente(self, sesion):
        if self.tarea:
            return
        previo = next(s["condiciones"] for s in self.datos["inspecciones"] if s["id"] == sesion)
        dlg = Formulario(self, "Condiciones de la inspección")
        entrada = dlg.multiple("Condiciones ambientales", texto_dato(previo))
        if dlg.aceptar():
            try:
                valor = condiciones(entrada.toPlainText(), previo)
            except ValueError as exc:
                self.aviso(exc)
                return
            self.mutar(self.campo.cambiar_condiciones, sesion, valor)

    def observar_evaluacion(self):
        self.observar(intento=self.ultimo,
                      sesion=self.activa["id"] if self.activa else None)

    def observar(self, *, objetivo=None, intento=None, sesion=None):
        if self.tarea or not self.id_jornada:
            return
        dlg = Formulario(self, "Registrar acotación")
        niveles = [("Jornada", (None, None))]
        for nombre, campo, id_ in (("Inspección", "inspeccion", sesion), ("Objetivo", "objetivo", objetivo),
                                   ("Intento", "intento", intento)):
            if id_ is not None:
                niveles.append((nombre, (campo, id_)))
        nivel = dlg.campo("Asociar a", opciones(niveles))
        nivel.setCurrentIndex(len(niveles) - 1)
        texto = dlg.multiple("Observación")
        categorias = dlg.campo("Categorías", categorias_marcables(self.categorias))
        if dlg.aceptar():
            campo, id_ = nivel.currentData()
            marcadas = tuple(categorias.item(i).text() for i in range(categorias.count())
                             if categorias.item(i).checkState() == Qt.CheckState.Checked)
            self.mutar(self.campo.anotar, self.id_jornada, texto=texto.toPlainText().strip() or None,
                       categorias=marcadas, **({campo: id_} if campo else {}))

    def closeEvent(self, evento):
        if self.cerrado:
            evento.accept()
            return
        evento.ignore()
        if self.cerrando:
            return
        self.cerrando = True
        self.tabs.setEnabled(False)
        self.prefs.setValue("geometria", self.saveGeometry())
        if self.fuentes:
            self.fuentes.detener()
            self.prefs.setValue("evaluacion_vertical", self.fuentes.split.saveState())
            self.prefs.setValue("evaluacion", self.split.saveState())
            self.prefs.setValue("columnas_camiones", self.registros.camiones.arbol.header().saveState())
            self.prefs.setValue("columnas_jornadas", self.lista_jornadas.horizontalHeader().saveState())
            self.prefs.setValue("jornadas_split", self.split_jornadas.saveState())
            self.prefs.setValue("detalle_historial", self.registros.split_detalle.saveState())
            self.prefs.setValue("registros", self.registros.split.saveState())
        self.aviso("Cerrando el Laboratorio y esperando el registro en curso")

    def terminar_cierre(self):
        if self.fuentes:
            self.fuentes.cerrar()
            self.fuentes = None
        if self.lab:
            futuro = self.lab.cerrar()
            if not futuro.done():
                return
            if futuro.exception():
                mensaje(self, "Cierre del coordinador", str(futuro.exception()))
        if hasattr(self, "monitor"):
            self.monitor.close()
        self.timer.stop()
        self.cola.shutdown(wait=False)
        self.cerrado = True
        self.close()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    ventana = Laboratorio()
    ventana.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
