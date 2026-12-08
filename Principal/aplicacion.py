import sys
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QEvent, QSettings, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton,
    QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)
from Compartido.camara import CHANNELS
from Compartido.identificadores import Clase, Validacion
from Configuracion.camara import load_camera_settings, save_camera_settings
from Coordinador import ContextoIntento, CoordinadorGeneral
from Principal.configuracion import Preferencias
from Principal.lecturas import Lecturas
from Interfaz.fotografia import VisorFotografia
from Interfaz.componentes import Seccion, aplicar_tema, boton, mensaje, texto_estado
from Seguimiento.vista import MOTIONS, VideoPreview


class Principal(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SeAIScan, Operación SVTI")
        pantalla = self.screen().availableGeometry()
        self.resize(min(1220, pantalla.width()), min(780, pantalla.height()))
        self.prefs = QSettings("SVTI", "SeAIScan Principal")
        self.activa = self.servicio = self.video = self.foto = self.ultimo_intento = None
        self.trabajo = self.desconexion = None
        self.teclas = set()
        self.arrastre = None
        self.teclas_raton = set()
        self.fin_rueda = 0
        self.futuros = []
        self.cerrando = self.listo_cierre = self.cambiando = False
        self.avanzar_al_terminar = False
        self.cambio_tecnico = False
        self.consulta_cierre = self.cierre_motor = self.guardado_cierre = None
        self.vinculo_mostrado = None
        self.proxima_revision = 0
        self.nuevo_objetivo()
        self.camara = load_camera_settings()
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self._operacion()
        self.historial = Lecturas(self, historial=True)
        self.tabs.addTab(self.historial, "Historial")
        self.config = Preferencias(self.prefs, self.tema)
        self.tabs.addTab(self.config, "Configuración")
        self.tabs.currentChanged.connect(self.cambiar_pestana)
        self.tema()
        self.iniciar.setEnabled(False)
        self.tabs.setEnabled(False)
        self.trabajador_inicio = ThreadPoolExecutor(max_workers=1)
        self.arranque = self.trabajador_inicio.submit(CoordinadorGeneral, edicion_en_paralelo=True)
        self.esperar(self.arranque, self.abierto)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pulso)
        self.timer.start(60)
        QApplication.instance().installEventFilter(self)
        if self.prefs.contains("geometria"):
            self.restoreGeometry(self.prefs.value("geometria"))
        if self.prefs.contains("paneles"):
            self.split.restoreState(self.prefs.value("paneles"))
        if self.prefs.contains("paneles_historial"):
            self.historial.panel.split.restoreState(self.prefs.value("paneles_historial"))
        self.controles.setChecked(self.prefs.value("mostrar_ptz", False, type=bool))

    def _operacion(self):
        pagina = QWidget()
        layout = QVBoxLayout(pagina)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        self.tabs.addTab(pagina, "Operación")
        barra = QHBoxLayout()
        layout.addLayout(barra)
        self.conexion = self.boton("Conectar cámara", self.conectar)
        self.local = self.boton("Abrir fotografía", self.abrir)
        self.canal = QComboBox()
        self.canal_foto = QComboBox()
        self.canal_foto.addItem("Canal visible", None)
        for canal in CHANNELS:
            self.canal.addItem(str(canal), canal)
            self.canal_foto.addItem(str(canal), canal)
        self.canal.setCurrentText(str(self.camara.channel))
        self.canal_foto.setCurrentIndex(max(0, self.canal_foto.findData(self.camara.capture_channel)))
        self.canal.currentIndexChanged.connect(self.canales)
        self.canal_foto.currentIndexChanged.connect(self.canales)
        barra.addWidget(self.conexion)
        barra.addWidget(self.local)
        barra.addStretch()
        self.resumen_tecnico = QLabel()
        self.resumen_tecnico.setTextFormat(Qt.TextFormat.PlainText)
        self.resumen_tecnico.setWordWrap(True)
        barra.addWidget(self.resumen_tecnico)
        self.reintento = self.boton("Recuperar pendientes", self.recuperar_tecnico)
        self.reintento.hide()
        barra.addWidget(self.reintento)
        self.registrar = self.boton("Registrar jornada técnica", self.jornada_tecnica)
        barra.addWidget(self.registrar)
        self.fuente = QLabel("Fuente local, Seleccione una fotografía")
        self.fuente.setWordWrap(True)
        layout.addWidget(self.fuente)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        izquierda = QWidget()
        izquierda.setObjectName("panelOperacion")
        col = QVBoxLayout(izquierda)
        self.visor = VideoPreview()
        self.visor.selected.connect(self.seleccionar)
        self.fuentes = QStackedWidget()
        local = QWidget()
        centro = QVBoxLayout(local)
        centro.addStretch()
        self.nombre_local = QLabel("Seleccione una fotografía o conecte la cámara")
        self.nombre_local.setAlignment(Qt.AlignmentFlag.AlignCenter)
        centro.addWidget(self.nombre_local)
        centro.addStretch()
        self.fuentes.addWidget(local)
        self.fuentes.addWidget(self.visor)
        self.fotografia = VisorFotografia()
        self.fuentes.addWidget(self.fotografia)
        col.addWidget(self.fuentes, 1)
        self.estado = QLabel("Seguimiento desactivado")
        self.estado.setWordWrap(True)
        col.addWidget(self.estado)
        acciones = QGridLayout()
        col.addLayout(acciones)
        self.leer = self.boton("Capturar y leer", self.capturar)
        self.leer.setObjectName("primario")
        self.leer.setMinimumHeight(42)
        self.auto = QCheckBox("Captura automática")
        self.auto.toggled.connect(self.modo)
        self.seguir = QCheckBox("Autoseguimiento")
        self.seguir.toggled.connect(self.seguimiento)
        self.parada = self.boton("Parada PTZ, Esc", self.detener)
        self.parada.setObjectName("parada")
        secundarios = Seccion("Cámara y seguimiento", "")
        self.controles = secundarios.cabecera
        self.otro = self.boton("Leer otro objetivo del camión", self.cambiar_objetivo)
        self.tipo = QComboBox()
        self.tipo.addItem("Automático", Clase.DESCONOCIDO.value)
        for clase in (Clase.PRECINTO, Clase.CONTENEDOR, Clase.PATENTE):
            self.tipo.addItem(clase.value, clase.value)
        self.tipo.currentIndexChanged.connect(lambda _: self.auto.setChecked(False))
        for i, w in enumerate((self.leer, self.parada, self.seguir, self.auto, QLabel("Tipo esperado"), self.tipo)):
            acciones.addWidget(w, i // 2, i % 2)
        grid = QGridLayout(secundarios.contenido)
        for i, widget in enumerate((QLabel("Canal de vídeo"), self.canal, QLabel("Canal de captura"), self.canal_foto)):
            grid.addWidget(widget, 0, i)
        grid.addWidget(self.otro, 3, 0, 1, 4)
        self.mandos = {}
        for i, (key, (texto, _, _, _, _, _)) in enumerate(MOTIONS.items()):
            mando = QPushButton(texto)
            mando.pressed.connect(lambda k=key: self.mando(k, True))
            mando.released.connect(lambda k=key: self.mando(k, False))
            grid.addWidget(mando, 1 + i // 4, i % 4)
            self.mandos[key] = mando
        col.addWidget(secundarios)
        derecha = QWidget()
        lateral = QVBoxLayout(derecha)
        self.iniciar = self.boton("Iniciar inspección", self.inspeccion)
        self.siguiente = self.boton("Siguiente camión", self.siguiente_camion)
        self.siguiente.setObjectName("avance")
        fila = QHBoxLayout()
        fila.addWidget(self.siguiente, 1)
        fila.addWidget(self.iniciar)
        lateral.addLayout(fila)
        self.lecturas = Lecturas(self)
        lateral.addWidget(self.lecturas)
        self.split.addWidget(izquierda)
        self.split.addWidget(derecha)
        self.split.setSizes([800, 360])
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 1)
        self.proceso = QLabel("Listo")
        layout.addWidget(self.proceso)

    boton = staticmethod(boton)

    def tema(self):
        posicion = self.prefs.value("panel_inspeccion", "Al costado")
        self.split.setOrientation(Qt.Orientation.Horizontal if posicion == "Al costado" else Qt.Orientation.Vertical)
        aplicar_tema(self.prefs.value("tema", "Oscuro") == "Oscuro")

    def abierto(self, servicio):
        self.servicio = servicio
        def recuperar(sesion):
            self.activa = sesion
            self.tabs.setEnabled(True)
            self.refrescar()
        self.recuperacion = servicio.inspeccion_activa()
        self.esperar(self.recuperacion, recuperar)

    def esperar(self, futuro, listo=None, siempre=None):
        self.futuros.append((futuro, listo, siempre))

    def jornada_tecnica(self):
        if self.cambio_tecnico:
            return
        self.cambio_tecnico = True
        if self.servicio.registro_tecnico.jornada:
            self.esperar(self.servicio.finalizar_registro_tecnico(),
                         lambda _: self.aviso("Jornada técnica finalizada."), self.fin_cambio_tecnico)
            return

        def elegir(jornadas):
            opciones = ["Crear nueva jornada"] + [
                f"{j['fecha']}, {j['nombre']} ({j['id']})" for j in jornadas]
            elegida, ok = QInputDialog.getItem(self, "Registrar jornada técnica", "Jornada de evaluación",
                                               opciones, editable=False)
            if not ok:
                return
            if elegida == opciones[0]:
                nombre, ok = QInputDialog.getText(self, "Crear jornada técnica", "Nombre de la jornada")
                if not ok or not nombre.strip():
                    return
                futuro = self.servicio.iniciar_registro_tecnico(nombre=nombre.strip())
            else:
                futuro = self.servicio.iniciar_registro_tecnico(jornada=jornadas[opciones.index(elegida) - 1]["id"])
            self.inicio_tecnico = futuro
            self.esperar(futuro, siempre=self.fin_cambio_tecnico)

        self.inicio_tecnico = None
        self.esperar(self.servicio.jornadas_compatibles(), elegir,
                     lambda: self.fin_cambio_tecnico() if self.inicio_tecnico is None else None)

    def fin_cambio_tecnico(self):
        self.cambio_tecnico = False

    def recuperar_tecnico(self):
        if not self.cambio_tecnico:
            self.cambio_tecnico = True
            self.esperar(self.servicio.recuperar_registro_tecnico(),
                         lambda _: self.aviso("Envíos técnicos recuperados."), self.fin_cambio_tecnico)

    def mostrar_registro_tecnico(self):
        registro = self.servicio.registro_tecnico
        vinculo = (registro.jornada, registro.periodo if registro.jornada else None)
        if not self.cambio_tecnico and monotonic() >= self.proxima_revision:
            if self.consulta_cierre is None:
                self.consultando_vinculo = vinculo
                self.consulta_cierre = (self.servicio.consultar_cierre_tecnico() if registro.jornada
                                       else self.servicio.consultar_reapertura_tecnica())
            elif self.consulta_cierre.done():
                consulta, self.consulta_cierre = self.consulta_cierre, None
                self.proxima_revision = monotonic() + 2
                if consulta.exception():
                    self.aviso(consulta.exception())
                elif consulta.result() and vinculo == self.consultando_vinculo:
                    if registro.jornada:
                        self.jornada_tecnica()
                    else:
                        self.cambio_tecnico = True
                        self.esperar(self.servicio.recuperar_registro_tecnico(), siempre=self.fin_cambio_tecnico)
        firma = (registro.jornada, registro.contadores[0])
        if firma != self.vinculo_mostrado:
            self.vinculo_mostrado = firma
            if self.tabs.currentWidget() is self.historial:
                self.historial.actualizar()
        self.registrar.setText("Finalizar registro técnico" if registro.jornada else "Registrar jornada técnica")
        self.registrar.setEnabled(not self.cambio_tecnico)
        self.reintento.setEnabled(not self.cambio_tecnico)
        self.reintento.setVisible(bool(registro.error or (registro.pendientes and not registro.jornada)))
        partes = []
        if registro.jornada:
            camiones, capturas, lecturas = registro.contadores
            partes.append(f"{registro.nombre}, {camiones} inspecciones, {capturas} capturas, {lecturas} lecturas")
        if registro.pendientes:
            partes.append(f"Envíos pendientes de guardar: {registro.pendientes}")
        if registro.error:
            partes.append(f"Fallo de registro técnico: {registro.error}")
        self.resumen_tecnico.setText("\n".join(partes))

    def aviso(self, texto):
        self.statusBar().showMessage(str(texto), 15000)

    def pulso(self):
        for tarea in tuple(self.futuros):
            futuro, listo, siempre = tarea
            if tarea in self.futuros and futuro.done():
                self.futuros.remove(tarea)
                try:
                    resultado = futuro.result()
                    if listo and not self.cerrando:
                        listo(resultado)
                except CancelledError:
                    self.aviso("Solicitud cancelada.")
                except Exception as exc:
                    self.aviso(exc)
                    if self.cerrando and futuro is self.desconexion:
                        mensaje(self, "Cierre de cámara", str(exc))
                    if futuro in (self.arranque, getattr(self, "recuperacion", None)) and not self.cerrando:
                        self.tabs.setEnabled(True)
                        self.tabs.setTabEnabled(0, False)
                        self.tabs.setTabEnabled(1, False)
                        self.tabs.setCurrentIndex(2)
                        mensaje(self, "No se pudo iniciar Principal", str(exc))
                finally:
                    if siempre:
                        siempre()
        if self.cerrando:
            self.terminar_cierre()
            return
        if not self.servicio:
            return
        self.mostrar_registro_tecnico()
        vivo = self.video
        lista = False
        disponible = ()
        if vivo:
            try:
                video, cajas, tracking, detector = vivo.actualizar()
            except Exception as exc:
                self.desconectar()
                self.aviso(f"Sesión de cámara interrumpida, {exc}")
                return
            lista = vivo.lista
            ptz = vivo.ptz.snapshot()
            disponible = ptz.available if lista and not ptz.stop_unconfirmed else ()
            if not lista and (self.teclas or self.teclas_raton or self.auto.isChecked()):
                self.detener()
            self.visor.show_frame(video.frame if lista else None, cajas, tracking.target if lista else None,
                                  tracking.target_result)
            self.fuente.setText(f"Cámara en directo, Canal {video.channel}, {texto_estado(video.status)}, {texto_estado(video.device or 'Sin dato')}")
            self.estado.setText(f"{texto_estado(tracking.status)}, YOLO {texto_estado(detector.device or detector.status)}, PTZ {texto_estado(ptz.status)}")
            with QSignalBlocker(self.seguir):
                self.seguir.setChecked(tracking.enabled)
            if not tracking.enabled or (self.intentos and tracking.target is None):
                self.auto.setChecked(False)
            if self.fin_rueda and monotonic() >= self.fin_rueda:
                self.fin_rueda = 0
                self.teclas_raton.clear()
                self.enviar_mando(disponible)
            if self.teclas or self.teclas_raton:
                self.enviar_mando(disponible)
            observacion = tracking.target_result
            if (self.auto.isChecked() and tracking.enabled and tracking.ready_for_capture and observacion
                    and observacion.captured_at > self.ultima_captura and monotonic() >= self.proxima
                    and not self.resuelto and self.intentos < int(self.prefs.value("limite", 3))
                    and not self.trabajo and not self.cambiando and (self.activa or self.inicio_automatico())):
                self.capturar(automatica=True)
        self.leer.setEnabled(bool((lista or self.foto) and not self.trabajo and not self.cambiando))
        self.seguir.setEnabled(bool("direction" in disponible and detector.enabled) if vivo else False)
        self.auto.setEnabled(bool(self.auto.isChecked() or (lista and self.seguir.isChecked()
                                                           and (self.activa or self.inicio_automatico()))))
        self.siguiente.setEnabled(bool((self.activa or (self.trabajo and self.inicio_automatico()))
                                       and not self.cambiando and not self.avanzar_al_terminar))
        self.tipo.setEnabled(not self.trabajo)
        self.parada.setEnabled(bool(vivo))
        self.otro.setEnabled(not self.trabajo)
        self.canal.setEnabled(not self.trabajo)
        self.canal_foto.setEnabled(not self.trabajo)
        self.iniciar.setEnabled(not self.cambiando and not self.avanzar_al_terminar
                               and (self.activa is not None or not self.trabajo))
        self.local.setEnabled(not self.trabajo and not self.desconexion)
        self.conexion.setEnabled(not self.desconexion and (bool(vivo) or not self.trabajo))
        for k, boton in self.mandos.items():
            boton.setEnabled(MOTIONS[k][1] in disponible)

    def conectar(self):
        if self.video:
            self.desconectar()
            return
        clave, ok = QInputDialog.getText(self, "Conectar cámara", f"Contraseña de {self.camara.username}",
                                         QLineEdit.EchoMode.Password)
        if ok:
            try:
                self.camara = load_camera_settings()
                self.video = self.servicio.conectar_video(self.camara, clave)
            except Exception as exc:
                self.aviso(exc)
                return
            self.foto = None
            self.fuentes.setCurrentWidget(self.visor)
            self.visor.show_frame(None)
            self.nuevo_objetivo()
            self.conexion.setText("Desconectar")
            self.visor.setFocus()

    def desconectar(self):
        self.detener()
        self.desconexion = self.servicio.desconectar_video()
        if self.desconexion:
            self.esperar(self.desconexion, siempre=lambda: setattr(self, "desconexion", None))
        self.video = None
        self.visor.show_frame(None)
        self.fuentes.setCurrentIndex(0)
        self.nombre_local.setText("Seleccione una fotografía o conecte la cámara")
        self.fuente.setText("Cámara desconectada")
        self.estado.setText("Seguimiento desactivado")
        self.conexion.setText("Conectar cámara")

    def abrir(self):
        self.detener()
        ruta, _ = QFileDialog.getOpenFileName(self, "Abrir fotografía local", "",
                                              "Fotografías (*.jpg *.jpeg *.jfif *.png *.bmp *.webp *.tif *.tiff)")
        if ruta:
            lector = QImageReader(ruta)
            lector.setAutoTransform(True)
            imagen = lector.read()
            if imagen.isNull():
                self.aviso(lector.errorString())
                return
            if self.video:
                self.desconectar()
            self.foto = ruta
            self.fuentes.setCurrentWidget(self.fotografia)
            self.fotografia.cargar(imagen)
            self.fotografia.lienzo.setFocus()
            self.fuente.setText(f"Fotografía local, {ruta}")
            self.estado.setText("Fuente local, Use Capturar y leer")

    def canales(self):
        try:
            anterior = self.camara.channel
            self.camara = replace(load_camera_settings(), channel=self.canal.currentData(),
                                  capture_channel=self.canal_foto.currentData())
            save_camera_settings(self.camara)
            if self.video and anterior != self.camara.channel:
                self.detener()
                self.video.cambiar_canal(self.camara.channel)
                self.nuevo_objetivo()
        except (ValueError, OSError) as exc:
            self.aviso(exc)

    def seguimiento(self, activo):
        if self.video:
            self.video.tracker.set_enabled(activo)
        if not activo:
            self.auto.setChecked(False)

    def seleccionar(self, resultado, caja):
        if self.video and self.video.lista and resultado.channel == self.camara.channel and not self.trabajo:
            if self.video.tracker.select_target(resultado, caja):
                self.cambiar_objetivo()

    def modo(self, activo):
        if not activo and getattr(self, "captura_auto", False) and self.trabajo and not self.avanzar_al_terminar:
            self.trabajo.cancel()
        if activo and (self.resuelto or self.intentos >= int(self.prefs.value("limite", 3))):
            self.auto.setChecked(False)
            self.aviso("Seleccione un nuevo objetivo para rearmar la captura.")

    def nuevo_objetivo(self):
        self.objetivo = uuid4().hex
        self.intentos = 0
        self.ultima_captura = self.proxima = 0
        self.resuelto = False
        self.ultimo_intento = None

    def cambiar_objetivo(self):
        self.auto.setChecked(False)
        self.nuevo_objetivo()
        self.proceso.setText("Listo para leer otro objetivo del mismo camión")

    def capturar(self, automatica=False):
        if self.trabajo or self.cambiando or not (self.foto or (self.video and self.video.lista)):
            return
        if not automatica:
            self.auto.setChecked(False)
        abrir = self.activa is None and self.inicio_automatico()
        contexto = ContextoIntento(date.today().isoformat(), self.objetivo, self.activa, False,
                                   Clase(self.tipo.currentData()))
        self.captura_auto = automatica
        self.ultima_captura = monotonic()
        self.intentos += 1
        parametros = dict(abrir_inspeccion=abrir, disparo="automático" if automatica else "manual",
                          preferencias=dict(inicio_automatico=self.inicio_automatico(),
                                            limite=int(self.prefs.value("limite", 3)),
                                            espera=int(self.prefs.value("espera", 5))))
        self.trabajo = (self.servicio.procesar_foto(self.foto, contexto, **parametros) if self.foto else
                        self.servicio.capturar(self.video.flujo, self.camara, contexto, **parametros))
        self.proceso.setText("Procesando captura…")
        def terminado(intento):
            if abrir:
                self.activa = intento.inspeccion_id
            if contexto.objetivo_id == self.objetivo and intento.numero is not None:
                self.ultimo_intento = intento
            self.resuelto = bool(not intento.pendientes and intento.lecturas and
                                 any(c.clase not in (Clase.ADICIONAL, Clase.DESCONOCIDO)
                                     and c.validacion in (Validacion.VERIFICADO, Validacion.FORMATO)
                                     for c in intento.traza.candidatos))
            self.proceso.setText(f"Intento {intento.numero or 'sin foto'}, {len(intento.lecturas)} lecturas, "
                                 f"{len(intento.pendientes)} pendientes")
            if intento.traza.incidencias:
                self.aviso(intento.traza.incidencias[0].motivo)
            self.refrescar()
        def liberar():
            self.trabajo = None
            if self.avanzar_al_terminar:
                self.avanzar_al_terminar = False
                if self.activa and not self.cerrando:
                    self.siguiente_camion()
            self.proxima = monotonic() + int(self.prefs.value("espera", 5))
            if self.proceso.text() == "Procesando captura…":
                self.proceso.setText("Procesamiento interrumpido")
            if self.resuelto or self.intentos >= int(self.prefs.value("limite", 3)):
                self.auto.setChecked(False)
        self.esperar(self.trabajo, terminado, liberar)

    def inicio_automatico(self):
        return self.prefs.value("abrir_inspeccion", True, type=bool)

    def siguiente_camion(self):
        if self.cambiando:
            return
        self.avanzar_al_terminar = bool(self.trabajo)
        self.detener()
        if self.trabajo:
            self.proceso.setText("Siguiente camión, esperando el registro de la captura")
        elif self.activa:
            self.transicion(self.servicio.finalizar_inspeccion(self.activa))

    def inspeccion(self):
        if self.cambiando or self.avanzar_al_terminar:
            return
        if self.activa is not None:
            self.siguiente_camion()
            return
        if self.trabajo:
            return
        self.detener()
        nombre, ok = QInputDialog.getText(self, "Iniciar inspección", "Nombre de la inspección")
        if ok and nombre.strip():
            self.iniciar_inspeccion(nombre)

    def iniciar_inspeccion(self, nombre):
        self.transicion(self.servicio.iniciar_inspeccion(nombre))

    def transicion(self, futuro):
        self.cambiando = True
        self.esperar(futuro, self.aplicar_inspeccion, lambda: setattr(self, "cambiando", False))

    def aplicar_inspeccion(self, sesion):
        self.activa = sesion
        self.nuevo_objetivo()
        if sesion is None:
            self.tipo.setCurrentIndex(0)
            if self.foto:
                self.foto = None
                self.visor.show_frame(None)
                self.fuentes.setCurrentIndex(0)
                self.fuente.setText("Listo para el siguiente camión")
        self.refrescar()

    def puede_eliminar_inspecciones(self, ids, contiene_abierta):
        abriendo = self.activa is None and self.trabajo and contiene_abierta
        if abriendo or (self.activa in ids and (self.trabajo or self.cambiando)):
            self.aviso("Espere a que termine el procesamiento de la inspección activa.")
            return False
        return True

    def eliminar_inspecciones(self, ids, liberar):
        elimina_activa = self.activa in ids
        if elimina_activa:
            self.detener()
            self.cambiando = True
        def eliminado(datos):
            inspecciones, lecturas, fallidas = datos
            if self.activa in ids:
                self.aplicar_inspeccion(None)
            else:
                self.refrescar()
            self.aviso_eliminacion(f"Inspecciones eliminadas: {inspecciones}, Lecturas eliminadas: {lecturas}", fallidas)
        def finalizar():
            if elimina_activa:
                self.cambiando = False
            liberar()
        self.esperar(self.servicio.eliminar_inspecciones(ids), eliminado, finalizar)

    def aviso_eliminacion(self, texto, fallidas):
        if fallidas:
            texto += f", Archivos que no pudieron retirarse: {len(fallidas)}"
        self.aviso(texto)

    def refrescar(self):
        self.iniciar.setText("Finalizar inspección" if self.activa else "Iniciar inspección")
        self.lecturas.actualizar()
        if self.tabs.currentWidget() is self.historial:
            self.historial.actualizar()

    def mutacion(self, futuro):
        self.esperar(futuro, lambda _: self.refrescar())

    def cambiar_pestana(self, indice):
        self.detener()
        if indice == 1 and self.servicio:
            self.historial.actualizar()

    def mando(self, tecla, pulsada):
        if not self.video:
            return
        if pulsada:
            if not self.mandos[tecla].isEnabled():
                return
            self.auto.setChecked(False)
            self.teclas.add(tecla)
        else:
            self.teclas.discard(tecla)
        self.enviar_mando(self.video.ptz.snapshot().available)

    def enviar_mando(self, disponibles):
        vectores = [MOTIONS[k][2] for k in self.teclas | self.teclas_raton if MOTIONS[k][1] in disponibles]
        ejes = [max(-100, min(100, sum(eje) * self.camara.speed)) for eje in zip(*vectores)]
        self.video.tracker.manual_command(*ejes)

    def detener(self):
        self.teclas.clear()
        self.teclas_raton.clear()
        self.arrastre = None
        self.fin_rueda = 0
        self.auto.setChecked(False)
        with QSignalBlocker(self.seguir):
            self.seguir.setChecked(False)
        if self.video:
            self.video.tracker.stop()

    def eventFilter(self, objeto, evento):
        tipo = evento.type()
        if tipo == QEvent.Type.WindowDeactivate and objeto is self:
            self.detener()
        if tipo == QEvent.Type.FocusOut and objeto is self.visor and (self.teclas or self.teclas_raton or self.arrastre is not None):
            self.detener()
        if self.video and self.video.lista and objeto is self.visor:
            if tipo == QEvent.Type.MouseButtonPress and evento.button() == Qt.MouseButton.RightButton:
                self.detener()
                self.visor.setFocus()
                self.arrastre = evento.position()
                return True
            if tipo == QEvent.Type.MouseMove and self.arrastre is not None:
                distancia = evento.position() - self.arrastre
                self.teclas_raton = {k for k, valor in (
                    (Qt.Key.Key_D, distancia.x()), (Qt.Key.Key_A, -distancia.x()),
                    (Qt.Key.Key_S, distancia.y()), (Qt.Key.Key_W, -distancia.y())) if valor > 12}
                self.enviar_mando(self.video.ptz.snapshot().available)
                return True
            if tipo == QEvent.Type.MouseButtonRelease and evento.button() == Qt.MouseButton.RightButton:
                self.detener()
                return True
            if tipo == QEvent.Type.Wheel and evento.angleDelta().y():
                self.auto.setChecked(False)
                self.teclas_raton = {Qt.Key.Key_I if evento.angleDelta().y() > 0 else Qt.Key.Key_K}
                self.fin_rueda = monotonic() + 0.15
                self.enviar_mando(self.video.ptz.snapshot().available)
                return True
        if self.video and tipo in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            tecla = evento.key()
            if tecla == Qt.Key.Key_Escape:
                self.detener()
            elif objeto is self.visor and tecla in MOTIONS:
                if not evento.isAutoRepeat():
                    self.mando(tecla, tipo == QEvent.Type.KeyPress)
                return True
        return super().eventFilter(objeto, evento)

    def closeEvent(self, evento):
        if self.listo_cierre:
            evento.accept()
            return
        evento.ignore()
        if not self.cerrando:
            self.cerrando = True
            self.detener()
            if self.video:
                self.desconectar()
            self.tabs.setEnabled(False)
            self.proceso.setText("Cerrando conexiones y guardando lecturas…")
            self.prefs.setValue("geometria", self.saveGeometry())
            self.prefs.setValue("paneles", self.split.saveState())
            self.prefs.setValue("paneles_historial", self.historial.panel.split.saveState())
            self.prefs.setValue("mostrar_ptz", self.controles.isChecked())

    def terminar_cierre(self):
        if not self.arranque.done():
            return
        if not self.arranque.exception():
            servicio = self.arranque.result()
            if self.guardado_cierre:
                if not self.guardado_cierre.done():
                    return
                if self.guardado_cierre.exception():
                    self.aviso(self.guardado_cierre.exception())
                self.guardado_cierre = None
            if self.cierre_motor is None:
                self.cierre_motor = servicio.cerrar()
            cierre = self.cierre_motor
            if not cierre.done():
                return
            if cierre.exception() and servicio.registro_tecnico.en_memoria:
                self.timer.stop()
                botones = QMessageBox.StandardButton
                cantidad = servicio.registro_tecnico.en_memoria
                respuesta = mensaje(self, "Registros técnicos pendientes",
                    f"Hay {cantidad} envíos guardados únicamente en memoria. "
                    "Reintente su almacenamiento o cancele el cierre para continuar trabajando.",
                    botones.Retry | botones.Cancel, defaultButton=botones.Cancel)
                self.cierre_motor = None
                if respuesta == botones.Retry:
                    self.guardado_cierre = servicio.recuperar_registro_tecnico()
                else:
                    self.cerrando = False
                    self.proceso.clear()
                    self.abierto(servicio)
                self.timer.start()
                return
            if cierre.exception():
                self.timer.stop()
                mensaje(self, "Cierre del coordinador", str(cierre.exception()))
        self.timer.stop()
        self.trabajador_inicio.shutdown(wait=False)
        self.listo_cierre = True
        self.close()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    ventana = Principal()
    ventana.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
