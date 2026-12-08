"""Vista de adquisición. Solo la sesión física posee un Tracker y un controlador PTZ."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import cv2
from PySide6.QtCore import QEvent, Qt, QSignalBlocker, QTimer, Signal
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QInputDialog, QLineEdit, QPushButton, QSpinBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from Compartido.camara import CHANNELS
from Compartido.laboratorio import EntradaEvaluacion, Fuente
from Configuracion.camara import load_camera_settings
from Interfaz.fotografia import VisorFotografia
from Interfaz.componentes import Seccion, boton, etiqueta, texto_estado
from Laboratorio.formularios import opciones
from Seguimiento.vista import MOTIONS, VideoPreview


@dataclass(frozen=True)
class Fotograma:
    imagen: QImage
    entrada: EntradaEvaluacion
    cantidad: int | None


class LectorVideo:
    """El trabajador de vídeo es el único propietario del decodificador local."""
    def __init__(self):
        self.video = self.ruta = None

    def cerrar(self):
        if self.video is not None:
            self.video.release()
        self.video = self.ruta = None

    def leer(self, ruta, indice):
        if ruta != self.ruta:
            self.cerrar()
            self.video = cv2.VideoCapture(ruta)
            if not self.video.isOpened():
                self.cerrar()
                raise ValueError("No se pudo abrir el vídeo.")
            self.ruta = ruta
        video = self.video
        posicion = video.get(cv2.CAP_PROP_POS_FRAMES)
        if indice is not None and (not isfinite(posicion) or int(posicion) != indice):
            if not video.set(cv2.CAP_PROP_POS_FRAMES, indice):
                raise ValueError("El vídeo no permite navegar a ese fotograma.")
        ok, pixels = video.read()
        if not ok:
            return None
        siguiente = video.get(cv2.CAP_PROP_POS_FRAMES)
        n = int(siguiente) - 1 if isfinite(siguiente) and siguiente >= 1 else None
        ms = video.get(cv2.CAP_PROP_POS_MSEC)
        tiempo = ms / 1000 if isfinite(ms) and (ms > 0 or (ms == 0 and n == 0)) else None
        fps = video.get(cv2.CAP_PROP_FPS)
        total = video.get(cv2.CAP_PROP_FRAME_COUNT)
        entrada = EntradaEvaluacion(Fuente.VIDEO, ruta, n, tiempo, fps if isfinite(fps) and fps > 0 else None)
        alto, ancho = pixels.shape[:2]
        imagen = QImage(pixels.data, ancho, alto, pixels.strides[0], QImage.Format.Format_BGR888).copy()
        return Fotograma(imagen, entrada, int(total) if isfinite(total) and total > 0 else None)


class Fuentes(QWidget):
    preparado = Signal()
    serie_nueva = Signal()
    aviso = Signal(str)

    def __init__(self, lab, prefs, base):
        super().__init__()
        self.lab = lab
        self.prefs = prefs
        self.sesion = self.camara = self.foto = self.fotograma = self.ruta_video = None
        self.lector = LectorVideo()
        self.cola = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Vídeo local")
        self.pendiente = self.desconexion = None
        self.generacion = 0
        self.reproduciendo = self.ocupada = False
        self.proxima = self.ultimo_disparo = 0
        self.tecla = None
        self.tenia_objetivo = False
        layout = QVBoxLayout(self)
        barra = QHBoxLayout()
        self.modo = max(0, min(2, prefs.value("fuente", 0, type=int)))
        self.conectar = boton("Conectar cámara", lambda: self.seleccionar(2))
        self.abrir_foto = boton("Abrir fotografía", lambda: self.seleccionar(0))
        self.abrir_video = boton("Abrir vídeo", lambda: self.seleccionar(1))
        for control in (self.conectar, self.abrir_foto, self.abrir_video):
            barra.addWidget(control)
        layout.addLayout(barra)
        self.visor = VideoPreview()
        self.visor.installEventFilter(self)
        self.arrastre = None
        self.zoom_hasta = 0
        self.visor.selected.connect(self.elegir_caja)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        self.vistas = QStackedWidget()
        self.vistas.addWidget(self.visor)
        self.fotografia = VisorFotografia()
        self.vistas.addWidget(self.fotografia)
        self.split.addWidget(self.vistas)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.split.addWidget(panel)
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([520, 150])
        self.controles_fuente = layout
        self.estado = etiqueta("Seleccione una fuente")
        layout.addWidget(self.estado)
        self.transporte = QWidget()
        fila = QHBoxLayout(self.transporte)
        self.play = boton("Reproducir", self.alternar)
        self.posicion = QSpinBox()
        self.posicion.setPrefix("Fotograma ")
        self.posicion.setRange(0, 2147483647)
        self.ir = boton("Ir al fotograma", lambda: self.navegar(self.posicion.value()))
        fila.addWidget(self.play)
        fila.addWidget(self.posicion)
        fila.addWidget(self.ir)
        layout.addWidget(self.transporte)
        self.ptz = Seccion("Cámara y seguimiento", "")
        grid = QGridLayout(self.ptz.contenido)
        self.seguir = QCheckBox("Autoseguimiento")
        self.auto = QCheckBox("Captura automática")
        self.seguir.toggled.connect(self.seguimiento)
        controles = QHBoxLayout()
        layout.addLayout(controles)
        controles.addWidget(self.seguir)
        controles.addWidget(self.auto)
        self.mandos = {}
        for i, tecla in enumerate(MOTIONS):
            mando = QPushButton(MOTIONS[tecla][0])
            mando.pressed.connect(lambda t=tecla: self.mover(t))
            mando.released.connect(lambda: self.mover(None))
            self.mandos[tecla] = mando
            grid.addWidget(mando, 1 + i // 4, i % 4)
        self.parada = boton("Parada PTZ", self.detener)
        controles.addWidget(self.parada)
        canales = [(str(c), c) for c in CHANNELS]
        self.canal = opciones(canales, prefs.value("canal", base.channel, type=int))
        self.canal_foto = opciones([("Canal visible", 0), *canales],
                                  prefs.value("canal_foto", base.capture_channel or 0, type=int))
        grid.addWidget(etiqueta("Canal de vídeo"), 4, 0)
        grid.addWidget(self.canal, 4, 1)
        grid.addWidget(etiqueta("Canal de captura"), 4, 2)
        grid.addWidget(self.canal_foto, 4, 3)
        self.canal.currentIndexChanged.connect(self.canales)
        self.canal_foto.currentIndexChanged.connect(self.canales)
        layout.addWidget(self.ptz)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pulso)
        self.timer.start(30)
        self.cambiar()

    def cambiar(self):
        self.detener()
        self.serie_nueva.emit()
        if self.sesion:
            self.desconexion = self.lab.coordinador.desconectar_video()
            self.sesion = None
        self.generacion += 1
        self.foto = self.fotograma = self.ruta_video = None
        self.cola.submit(self.lector.cerrar)
        self.vistas.setCurrentWidget(self.visor)
        self.visor.show_frame(None)
        self.estado.setText("Seleccione una fuente")
        indice = self.modo
        self.prefs.setValue("fuente", indice)
        self.conectar.setText("Conectar cámara")
        self.transporte.setVisible(indice == 1)
        self.ptz.setVisible(indice == 2)
        for control in (self.seguir, self.auto, self.parada):
            control.setVisible(indice == 2)

    def seleccionar(self, modo):
        if modo == 2:
            if self.sesion:
                self.cambiar()
                return
            try:
                camara = replace(load_camera_settings(), channel=self.canal.currentData(),
                                 capture_channel=self.canal_foto.currentData() or None)
                clave, ok = QInputDialog.getText(self, "Conectar cámara", f"Contraseña de {camara.username}",
                                                 QLineEdit.EchoMode.Password)
                if ok:
                    self.modo = modo
                    self.cambiar()
                    self.sesion = self.lab.coordinador.conectar_video(camara, clave)
                    self.camara = camara
                    self.conectar.setText("Desconectar cámara")
            except Exception as exc:
                self.aviso.emit(str(exc))
            return
        formatos = "Fotografías (*.png *.jpg *.jpeg *.jfif *.bmp *.webp *.tif *.tiff)" if modo == 0 else "Vídeos (*.mp4 *.avi *.mkv *.mov *.m4v *.ts *.webm);;Todos (*)"
        clave = "carpeta_fotos" if modo == 0 else "carpeta_videos"
        ruta, _ = QFileDialog.getOpenFileName(self, ("Abrir fotografía", "Abrir vídeo")[modo], self.prefs.value(clave, ""), formatos)
        if ruta:
            self.modo = modo
            self.prefs.setValue(clave, str(Path(ruta).parent))
            self.cambiar()
            if modo == 0:
                self.pendiente = (self.generacion, self.cola.submit(self._foto, ruta), ruta)
            else:
                self.ruta_video = ruta
                self.navegar(0)

    def canales(self):
        canal, foto = self.canal.currentData(), self.canal_foto.currentData()
        self.prefs.setValue("canal", canal)
        self.prefs.setValue("canal_foto", foto)
        if self.sesion:
            if canal != self.camara.channel:
                self.detener()
                self.serie_nueva.emit()
                self.sesion.cambiar_canal(canal)
            self.camara = replace(self.camara, channel=canal, capture_channel=foto or None)

    @staticmethod
    def _foto(ruta):
        lector = QImageReader(ruta)
        lector.setAutoTransform(True)
        img = lector.read()
        if img.isNull():
            raise ValueError(lector.errorString())
        return img

    def navegar(self, indice):
        if self.ruta_video:
            self.pausar()
            self.pendiente = (self.generacion, self.cola.submit(self.lector.leer, self.ruta_video, indice), None)

    def alternar(self):
        if self.reproduciendo:
            self.pausar()
        elif self.ruta_video:
            self.reproduciendo = True
            self.play.setText("Pausar")
            self.proxima = monotonic()

    def pausar(self):
        self.reproduciendo = False
        self.play.setText("Reproducir")

    def seguimiento(self, activo):
        if self.sesion:
            self.sesion.tracker.set_enabled(activo)
        if not activo:
            self.auto.setChecked(False)

    def mover(self, tecla):
        self.tecla = tecla
        if self.sesion:
            self.auto.setChecked(False)
            if tecla is None:
                self.sesion.tracker.manual_command()
            elif self.sesion.lista and MOTIONS[tecla][1] in self.sesion.ptz.snapshot().available:
                self.sesion.tracker.manual_command(*(v * self.camara.speed for v in MOTIONS[tecla][2]))

    def detener(self):
        self.pausar()
        self.tecla = None
        self.arrastre = None
        self.zoom_hasta = 0
        self.auto.setChecked(False)
        with QSignalBlocker(self.seguir):
            self.seguir.setChecked(False)
        if self.sesion:
            self.sesion.tracker.stop()

    def elegir_caja(self, resultado, caja):
        if self.sesion and self.sesion.lista:
            if self.sesion.tracker.select_target(resultado, caja):
                self.serie_nueva.emit()

    def eventFilter(self, objeto, evento):
        if objeto is self.visor and self.sesion and self.sesion.lista:
            tipo = evento.type()
            if tipo == QEvent.Type.FocusOut:
                self.detener()
            elif tipo in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                if evento.key() == Qt.Key.Key_Escape:
                    self.detener()
                    return True
                if evento.key() in MOTIONS:
                    if not evento.isAutoRepeat():
                        self.mover(evento.key() if tipo == QEvent.Type.KeyPress else None)
                    return True
            elif tipo == QEvent.Type.MouseButtonPress and evento.button() == Qt.MouseButton.RightButton:
                self.detener()
                self.visor.setFocus()
                self.arrastre = evento.position()
                return True
            elif tipo == QEvent.Type.MouseMove and self.arrastre is not None:
                delta = evento.position() - self.arrastre
                if max(abs(delta.x()), abs(delta.y())) < 12:
                    self.mover(None)
                elif abs(delta.x()) > abs(delta.y()):
                    self.mover(Qt.Key.Key_D if delta.x() > 0 else Qt.Key.Key_A)
                else:
                    self.mover(Qt.Key.Key_S if delta.y() > 0 else Qt.Key.Key_W)
                return True
            elif tipo == QEvent.Type.MouseButtonRelease and self.arrastre is not None:
                self.detener()
                return True
            elif tipo == QEvent.Type.Wheel and evento.angleDelta().y():
                self.mover(Qt.Key.Key_I if evento.angleDelta().y() > 0 else Qt.Key.Key_K)
                self.zoom_hasta = monotonic() + 0.15
                return True
        return super().eventFilter(objeto, evento)

    def pulso(self):
        if self.desconexion and self.desconexion.done():
            try:
                self.desconexion.result()
            except Exception as exc:
                self.aviso.emit(str(exc))
            self.desconexion = None
        if self.pendiente and self.pendiente[1].done():
            generacion, futuro, foto = self.pendiente
            self.pendiente = None
            if generacion == self.generacion:
                try:
                    dato = futuro.result()
                    if foto:
                        self.foto = foto
                        self.vistas.setCurrentWidget(self.fotografia)
                        self.fotografia.cargar(dato)
                        self.fotografia.lienzo.setFocus()
                        self.estado.setText(foto)
                    elif dato is None:
                        self.pausar()
                        self.estado.setText("Fin del vídeo")
                    else:
                        self.fotograma = dato
                        self.visor.show_photo(dato.imagen)
                        e = dato.entrada
                        indice = e.fotograma if e.fotograma is not None else "desconocido"
                        tiempo = f"{e.segundos_video:.3f} s" if e.segundos_video is not None else "desconocido"
                        self.estado.setText(f"{e.origen}, fotograma {indice}, tiempo {tiempo}")
                        self.posicion.setMaximum(min(dato.cantidad - 1, 2147483647) if dato.cantidad else 2147483647)
                        if not self.posicion.hasFocus() and e.fotograma is not None:
                            self.posicion.setValue(e.fotograma)
                except Exception as exc:
                    self.pausar()
                    self.aviso.emit(str(exc))
        if self.reproduciendo and not self.pendiente and monotonic() >= self.proxima:
            fps = self.fotograma.entrada.fps if self.fotograma else None
            self.proxima = monotonic() + 1 / (fps or 25)
            self.pendiente = (self.generacion, self.cola.submit(self.lector.leer, self.ruta_video, None), None)
        if self.sesion:
            try:
                self.actualizar_camara()
            except Exception as exc:
                self.detener()
                self.cambiar()
                self.aviso.emit(str(exc))

    def actualizar_camara(self):
        video, cajas, seguimiento, detector = self.sesion.actualizar()
        if self.tenia_objetivo and seguimiento.target is None:
            self.serie_nueva.emit()
        self.tenia_objetivo = seguimiento.target is not None
        ptz = self.sesion.ptz.snapshot()
        disponible = ptz.available if self.sesion.lista and not ptz.stop_unconfirmed else ()
        self.visor.show_frame(video.frame if self.sesion.lista else None, cajas, seguimiento.target, seguimiento.target_result)
        self.estado.setText(texto_estado(f"Canal {video.channel}, {video.status}, {seguimiento.status}, {detector.status}, {ptz.status}"))
        for tecla, mando in self.mandos.items():
            mando.setEnabled(MOTIONS[tecla][1] in disponible)
        if self.tecla:
            if self.zoom_hasta and monotonic() >= self.zoom_hasta:
                self.zoom_hasta = 0
                self.mover(None)
        if self.tecla:
            if MOTIONS[self.tecla][1] in disponible:
                self.mover(self.tecla)
            else:
                self.detener()
        self.seguir.setEnabled("direction" in disponible and detector.enabled)
        with QSignalBlocker(self.seguir):
            self.seguir.setChecked(seguimiento.enabled)
        if not seguimiento.enabled or not disponible:
            self.auto.setChecked(False)
        self.auto.setEnabled(seguimiento.enabled and bool(disponible))
        if (self.auto.isChecked() and not self.ocupada and seguimiento.ready_for_capture and seguimiento.target_result
                and seguimiento.target_result.captured_at > self.ultimo_disparo and monotonic() >= self.proxima):
            self.ultimo_disparo = monotonic()
            self.proxima = self.ultimo_disparo + 3
            self.preparado.emit()

    def solicitud(self):
        """Fija exactamente el archivo, fotograma o flujo mostrado al pulsar el disparador."""
        if self.sesion and self.sesion.lista:
            flujo, camara = self.sesion.flujo, self.camara
            observacion = self.sesion.observacion_objetivo()
            return lambda sesion, objetivos, **kw: self.lab.capturar(
                sesion, objetivos, flujo, camara, observacion_seguimiento=observacion, **kw).result()
        if self.foto:
            ruta = self.foto
            return lambda sesion, objetivos, **kw: self.lab.procesar_foto(sesion, objetivos, ruta, **kw).result()
        if self.fotograma and (self.reproduciendo or not self.pendiente):
            frame = self.fotograma
            def evaluar(sesion, objetivos, **kw):
                with TemporaryDirectory() as temp:
                    ruta = Path(temp) / "fotograma.png"
                    if not frame.imagen.save(str(ruta), "PNG"):
                        raise OSError("No se pudo conservar el fotograma seleccionado.")
                    return self.lab.procesar_fotograma(sesion, objetivos, ruta, frame.entrada, **kw).result()
            return evaluar
        raise ValueError("Seleccione una fotografía, un fotograma o una cámara con imagen disponible.")

    def bloquear_fuente(self, ocupada):
        self.ocupada = ocupada
        for control in (self.conectar, self.abrir_foto, self.abrir_video):
            control.setDisabled(ocupada)
        self.canal.setDisabled(ocupada)
        self.canal_foto.setDisabled(ocupada)

    def cerrar(self):
        self.detener()
        self.timer.stop()
        self.cola.submit(self.lector.cerrar)
        self.cola.shutdown(wait=False)
