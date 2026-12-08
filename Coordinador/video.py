"""Sesión de vídeo de operación. El consumidor llama al seguimiento desde un único hilo."""
from time import monotonic
from dataclasses import asdict

from Camara.isapi import IsapiController
from Camara.rtsp import VideoStream
from Compartido.seguimiento import RESULT_MAX_AGE_SECONDS
from Seguimiento.motor import Tracker


class SesionVideo:
    def __init__(self, camara, clave, detector, preferencias):
        conexion = camara.connection(clave)
        self.detector = detector
        self.flujo = VideoStream(conexion, channel=camara.channel, decoder=camara.decoder)
        try:
            self.ptz = IsapiController(conexion)
        except BaseException:
            self.flujo.close()
            raise
        self.tracker = Tracker(self.ptz, preferencias)
        self.detector.reset()
        self.lista = False

    def actualizar(self):
        video = self.flujo.snapshot()
        frame = video.frame
        lista = frame is not None and monotonic() < frame.received_at + RESULT_MAX_AGE_SECONDS
        if self.lista and not lista:
            self.detector.reset()
        self.lista = lista
        if lista:
            self.detector.offer(frame, search_center=self.tracker.snapshot().search_center)
        deteccion = self.detector.snapshot()
        resultado = deteccion.result
        if not (lista and resultado and resultado.channel == frame.channel
                and resultado.sequence <= frame.sequence and resultado.shape == frame.pixels.shape[:2]
                and monotonic() < resultado.deadline):
            resultado = None
        seguimiento = self.tracker.update(resultado, video_ready=lista, detection_enabled=deteccion.enabled)
        return video, resultado, seguimiento, deteccion

    def cambiar_canal(self, canal):
        self.tracker.stop()
        self.detector.reset()
        self.lista = False
        self.flujo.select_channel(canal)

    def observacion_objetivo(self):
        seguimiento = self.tracker.snapshot()
        resultado = seguimiento.target_result
        if seguimiento.target is not None and resultado is not None and resultado.deadline > monotonic():
            return dict(resultado_video=asdict(resultado), deteccion=asdict(seguimiento.target),
                        seleccion_manual=seguimiento.manual_target)

    def detener(self):
        self.tracker.stop()
        self.ptz.request_close()
        self.flujo.request_close()

    def cerrar(self):
        self.ptz.close()
        self.flujo.close()
        if self.ptz.snapshot().stop_unconfirmed:
            raise RuntimeError("La cámara no confirmó la parada PTZ.")
