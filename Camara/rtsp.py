from collections.abc import Callable, Generator
from contextlib import closing
from threading import Condition, Lock, Thread
from time import monotonic
from urllib.parse import quote

import av
from av.codec.hwaccel import HWAccel, hwdevices_available
from av.error import FFmpegError, InvalidDataError
from numpy import ascontiguousarray

from Compartido.camara import (
    CHANNELS, CameraConnection, DecoderPreference, VideoFrame, VideoSnapshot,
)


OPEN_TIMEOUT = 4.0
READ_TIMEOUT = 2.5
FRAME_TIMEOUT = 5.0


class CameraVideoError(Exception):
    """El flujo o la captura no pudo completarse."""


class _CudaUnavailable(CameraVideoError):
    pass


class VideoStream:
    """Lectura RTSP en segundo plano con un solo fotograma publicado."""

    def __init__(self, connection: CameraConnection, channel: int = 101,
                 decoder: DecoderPreference = DecoderPreference.AUTO) -> None:
        self._validate_channel(channel)
        self._connection = connection
        self._decoder = DecoderPreference(decoder)
        self._condition = Condition()
        self._photo_lock = Lock()
        self._revision = 0
        self._sequence = 0
        self._closing = False
        self._snapshot = VideoSnapshot(channel, "Conectando…")
        self._thread = Thread(target=self._run, name="Cámara RTSP")
        self._thread.start()

    @staticmethod
    def _validate_channel(channel: int) -> None:
        if type(channel) is not int or channel not in CHANNELS:
            raise ValueError("Selecciona el canal 101, 102 o 103.")

    def select_channel(self, channel: int) -> None:
        self._validate_channel(channel)
        with self._condition:
            if not self._closing and channel != self._snapshot.channel:
                self._revision += 1
                self._snapshot = VideoSnapshot(channel, "Cambiando de canal…")
                self._condition.notify_all()

    def snapshot(self) -> VideoSnapshot:
        with self._condition:
            return self._snapshot

    def latest_frame(self) -> VideoFrame | None:
        return self.snapshot().frame

    def request_close(self) -> None:
        with self._condition:
            if not self._closing:
                self._closing = True
                self._snapshot = VideoSnapshot(self._snapshot.channel, "Desconectando…")
                self._condition.notify_all()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def close(self) -> None:
        self.request_close()
        self._thread.join()
        with self._photo_lock:
            with self._condition:
                self._snapshot = VideoSnapshot(self._snapshot.channel, "Desconectado")

    def _cancelled(self, revision: int | None = None) -> bool:
        with self._condition:
            return self._closing or (revision is not None and revision != self._revision)

    def _rtsp_url(self, channel: int) -> str:
        config = self._connection
        user = quote(config.username, safe="")
        password = quote(config.password, safe="")
        return (f"rtsp://{user}:{password}@{config.url_host}:{config.rtsp_port}"
                f"/Streaming/channels/{channel}")

    def _decoded_frames(self, channel: int, use_cuda: bool,
                        cancelled: Callable[[], bool]) -> Generator[av.VideoFrame, None, None]:
        if cancelled():
            return
        accelerator = HWAccel("cuda", allow_software_fallback=False) if use_cuda else None
        options = {"rtsp_transport": "tcp", "fflags": "nobuffer", "allowed_media_types": "video"}
        with av.open(self._rtsp_url(channel), format="rtsp", options=options,
                     timeout=(OPEN_TIMEOUT, READ_TIMEOUT), hwaccel=accelerator) as container:
            if cancelled():
                return
            if not container.streams.video:
                raise CameraVideoError("El canal no ofrece video.")
            stream = container.streams.video[0]
            codec = stream.codec_context
            if codec is None:
                raise CameraVideoError("El códec del canal no está disponible.")
            if use_cuda and not codec.is_hwaccel:
                raise _CudaUnavailable
            if not use_cuda:
                codec.thread_count = 2
            deadline = monotonic() + FRAME_TIMEOUT
            for packet in container.demux(stream):
                if cancelled():
                    return
                if monotonic() >= deadline:
                    raise CameraVideoError("El flujo no entregó fotogramas a tiempo.")
                try:
                    frames = packet.decode()
                except InvalidDataError:
                    # El decodificador puede necesitar el siguiente fotograma clave.
                    continue
                except FFmpegError:
                    if use_cuda:
                        raise _CudaUnavailable from None
                    raise
                for frame in frames:
                    if cancelled():
                        return
                    deadline = monotonic() + FRAME_TIMEOUT
                    yield frame

    def _receive(self, channel: int, revision: int, use_cuda: bool) -> None:
        count = 0
        started = None
        fps = None
        device = "CUDA" if use_cuda else "CPU"
        status = "En directo"
        if not use_cuda and self._decoder != DecoderPreference.CPU:
            status = "En directo · NVDEC no disponible para este flujo"
        frames = self._decoded_frames(channel, use_cuda, lambda: self._cancelled(revision))
        with closing(frames):
            for decoded in frames:
                received_at = monotonic()
                pixels = ascontiguousarray(decoded.to_ndarray(format="bgr24"))
                pixels.flags.writeable = False
                if started is None:
                    started = received_at
                else:
                    count += 1
                    elapsed = received_at - started
                    if elapsed >= 1:
                        fps = count / elapsed
                        count = 0
                        started = received_at
                with self._condition:
                    if self._closing or revision != self._revision:
                        return
                    self._sequence += 1
                    frame = VideoFrame(self._sequence, channel, received_at, pixels)
                    self._snapshot = VideoSnapshot(channel, status, frame, fps, device)
                    self._condition.notify_all()

    def _run(self) -> None:
        can_try_cuda = self._decoder != DecoderPreference.CPU and "cuda" in hwdevices_available()
        use_cuda = can_try_cuda
        revision = -1
        retry_delay = 1.0
        try:
            while not self._cancelled():
                with self._condition:
                    channel = self._snapshot.channel
                    if revision != self._revision:
                        revision = self._revision
                        use_cuda = can_try_cuda
                        retry_delay = 1.0
                try:
                    self._receive(channel, revision, use_cuda)
                except (CameraVideoError, FFmpegError, RuntimeError, ValueError) as error:
                    fallback = use_cuda and (isinstance(error, _CudaUnavailable)
                                             or self.latest_frame() is None)
                else:
                    fallback = False
                with self._condition:
                    if self._closing or revision != self._revision:
                        continue
                    if fallback:
                        use_cuda = False
                        self._snapshot = VideoSnapshot(channel, "Probando decodificación por CPU…")
                        continue
                    had_video = self._snapshot.frame is not None
                    if had_video:
                        retry_delay = 1.0
                    use_cuda = can_try_cuda
                    status = "Flujo interrumpido" if had_video else "Sin video"
                    self._snapshot = VideoSnapshot(channel, f"{status} · Reconectando…")
                    self._condition.wait_for(lambda: self._cancelled(revision), timeout=retry_delay)
                    retry_delay = min(retry_delay * 2, 8.0)
        finally:
            with self._condition:
                self._snapshot = VideoSnapshot(self._snapshot.channel, "Desconectado")
                self._condition.notify_all()

    def capture_photo(self, channel: int | None = CHANNELS[0]) -> bytes:
        """Devuelve un JPEG a resolución original. None selecciona la vista actual."""
        if channel is None:
            channel = self.snapshot().channel
        self._validate_channel(channel)
        if not self._photo_lock.acquire(blocking=False):
            raise CameraVideoError("Ya hay una fotografía en curso.")
        try:
            return self._capture_photo(channel)
        finally:
            self._photo_lock.release()

    def _capture_photo(self, channel: int) -> bytes:
        requested_at = monotonic()

        def photo_ready() -> bool:
            frame = self._snapshot.frame
            return frame is not None and frame.received_at >= requested_at

        with self._condition:
            if self._snapshot.channel == channel:
                self._condition.wait_for(
                    lambda: self._closing or self._snapshot.channel != channel
                    or photo_ready(),
                    timeout=OPEN_TIMEOUT + FRAME_TIMEOUT,
                )
            if self._closing:
                raise CameraVideoError("Captura cancelada.")
            preview = self._snapshot
            if preview.channel == channel and not photo_ready():
                raise CameraVideoError(f"El canal {channel} no entregó una fotografía a tiempo.")

        try:
            if preview.channel == channel:
                frame = av.VideoFrame.from_ndarray(preview.frame.pixels, format="bgr24")
            else:
                with closing(self._decoded_frames(channel, False, self._cancelled)) as frames:
                    frame = next(frames, None)
            if frame is not None and not self._cancelled():
                return self._encode_photo(frame)
        except (CameraVideoError, FFmpegError, RuntimeError, ValueError):
            if not self._cancelled():
                raise CameraVideoError(f"No se pudo obtener una fotografía del canal {channel}.") from None
        if self._cancelled():
            raise CameraVideoError("Captura cancelada.")
        raise CameraVideoError(f"El canal {channel} no está disponible para capturar una fotografía.")

    @staticmethod
    def _encode_photo(frame: av.VideoFrame) -> bytes:
        codec = av.CodecContext.create("mjpeg", "w")
        codec.width, codec.height = frame.width, frame.height
        codec.pix_fmt = "yuvj420p"
        frame = frame.reformat(format=codec.pix_fmt, dst_color_range="JPEG")
        frame.pts = None
        frame.pict_type = 0
        packets = codec.encode(frame) + codec.encode(None)
        return b"".join(bytes(packet) for packet in packets)
