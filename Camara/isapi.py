import os
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import ip_address
from math import isfinite
from threading import Condition, Thread
from time import monotonic

import requests
from requests.auth import HTTPDigestAuth

from Compartido.camara import CameraConnection, PtzSnapshot


PTZ_CHANNEL = "/ISAPI/PTZCtrl/channels/1"
FOCUS_PATH = "/ISAPI/System/Video/inputs/channels/1/focus"
XML_NS = "http://www.hikvision.com/ver20/XMLSchema"
ZERO = {"ptz": (0, 0, 0), "focus": (0,)}


class _IsapiError(Exception):
    def __init__(self, message: str, *, unsupported: bool = False, auth: bool = False) -> None:
        super().__init__(message)
        self.unsupported = unsupported
        self.auth = auth


class _ControlBusy(Exception):
    pass


@contextmanager
def _exclusive_control(host: str) -> Iterator[None]:
    address = ip_address(host)
    address = getattr(address, "ipv4_mapped", None) or address
    name = f"SeAIScan.PTZ.{address.packed.hex()}"
    if os.name != "nt":
        import fcntl
        from pathlib import Path
        from tempfile import gettempdir

        with (Path(gettempdir()) / name).open("a+b") as lock_file:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise _ControlBusy from None
            yield
        return

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel.CreateMutexW
    create_mutex.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    handle = create_mutex(None, False, f"Global\\{name}")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        if error == 183:  # ERROR_ALREADY_EXISTS
            raise _ControlBusy
        yield
    finally:
        close_handle(handle)


class IsapiController:
    """Autoridad PTZ de una cámara, con órdenes asíncronas y parada prioritaria."""

    def __init__(self, connection: CameraConnection) -> None:
        self._connection = connection
        self._base_url = f"http://{connection.url_host}:{connection.http_port}"
        self._condition = Condition()
        self._desired: dict[str, tuple[int, ...]] = {}
        self._stops: set[str] = set()
        self._unconfirmed: dict[str, str] = {}
        self._available: set[str] = set()
        self._deadline: float | None = None
        self._closing = False
        self._status = "Consultando capacidades…"
        self._session: requests.Session
        self._thread = Thread(target=self._run, name="Cámara ISAPI")
        self._thread.start()

    def snapshot(self) -> PtzSnapshot:
        with self._condition:
            return PtzSnapshot(frozenset(self._available), self._status, bool(self._unconfirmed))

    def command(self, pan: int = 0, tilt: int = 0, zoom: int = 0, focus: int = 0,
                *, until: float | None = None) -> None:
        if any(type(value) is not int or not -100 <= value <= 100
               for value in (pan, tilt, zoom, focus)):
            raise ValueError("Las velocidades PTZ deben ser enteros entre −100 y 100.")
        if until is not None and not isfinite(until):
            raise ValueError("El vencimiento PTZ debe ser un tiempo monotónico finito.")
        with self._condition:
            if self._closing or self._unconfirmed:
                return
            if "direction" not in self._available:
                pan = tilt = 0
            if "zoom" not in self._available:
                zoom = 0
            desired = {}
            if pan or tilt or zoom:
                desired["ptz"] = (pan, tilt, zoom)
            if focus and "focus" in self._available:
                desired["focus"] = (focus,)
            self._stops.update(self._desired.keys() - desired.keys())
            self._desired = desired
            self._deadline = until if desired else None
            self._condition.notify()

    def stop(self) -> None:
        """Descarta el movimiento solicitado y prioriza las órdenes a cero."""
        with self._condition:
            if not self._closing:
                self._queue_stop()

    def request_close(self) -> None:
        with self._condition:
            if not self._closing:
                self._closing = True
                self._queue_stop()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def close(self) -> None:
        self.request_close()
        self._thread.join()

    def _queue_stop(self) -> None:
        self._stops.update(self._desired)
        self._stops.update(self._unconfirmed)
        if self._available & {"direction", "zoom"}:
            self._stops.add("ptz")
        if "focus" in self._available:
            self._stops.add("focus")
        self._desired.clear()
        self._deadline = None
        self._condition.notify()

    def _request(self, method: str, path: str, data: bytes | None = None) -> dict[str, ET.Element]:
        headers = {"Content-Type": "application/xml"} if data is not None else None
        try:
            response = self._session.request(method, self._base_url + path, data=data,
                                             headers=headers, timeout=(1, 1.5), allow_redirects=False)
        except requests.Timeout:
            raise _IsapiError("Tiempo de espera agotado.") from None
        except requests.RequestException:
            raise _IsapiError("No se pudo comunicar con la cámara.") from None

        if response.status_code in (401, 403):
            raise _IsapiError(f"Acceso rechazado (HTTP {response.status_code}).", auth=True)
        fields = {}
        if response.content.strip():
            try:
                root = ET.fromstring(response.content)
                fields = {node.tag.rsplit("}", 1)[-1]: node for node in root.iter()}
            except ET.ParseError:
                if response.ok:
                    raise _IsapiError("Respuesta ISAPI no válida.") from None
        substatus = fields.get("subStatusCode")
        detail = (substatus.text or "").strip().casefold() if substatus is not None else ""
        if response.status_code in (404, 405, 501) or detail in {
            "notsupport", "notsupported", "operationnotsupported",
        }:
            raise _IsapiError("Función no compatible.", unsupported=True)
        if not 200 <= response.status_code < 300:
            raise _IsapiError(f"Error HTTP {response.status_code}.")
        status = fields.get("statusCode")
        if status is not None and (status.text or "").strip() not in {"0", "1"}:
            raise _IsapiError("La cámara rechazó la orden ISAPI.")
        return fields

    def _capabilities(self) -> set[str]:
        available = {"direction", "zoom", "focus"}
        try:
            ptz = self._request("GET", PTZ_CHANNEL + "/capabilities")
        except _IsapiError as error:
            if not error.unsupported:
                raise
            ptz = {}
        flags = {name: (node.text or "").strip().casefold() for name, node in ptz.items()}
        if flags.get("notSupportPTZContinuous") == "true":
            available.difference_update({"direction", "zoom"})
        if flags.get("isSupportPtGreyDisplay") == "true":
            available.discard("direction")
        if flags.get("isSupportZoom") == "false":
            available.discard("zoom")
        if flags.get("isSupportFocus") == "false":
            available.discard("focus")
        elif flags.get("isSupportFocus") != "true":
            try:
                image = self._request("GET", "/ISAPI/Image/channels/1/capabilities")
            except _IsapiError:
                image = {}
            focus_style = image.get("focusStyle")
            if focus_style is not None:
                modes = {mode.strip().casefold() for mode in focus_style.get("opt", "").split(",")}
                if modes == {"auto"}:
                    available.discard("focus")
        return available

    def _send(self, axis: str, values: tuple[int, ...]) -> None:
        if axis == "focus":
            path, root_tag, names = FOCUS_PATH, "FocusData", ("focus",)
        else:
            path, root_tag, names = PTZ_CHANNEL + "/continuous", "PTZData", ("pan", "tilt", "zoom")
        root = ET.Element(root_tag, {"version": "2.0", "xmlns": XML_NS})
        for name, value in zip(names, values):
            ET.SubElement(root, name).text = str(value)
        self._request("PUT", path, ET.tostring(root, encoding="utf-8"))

    def _ready_status(self) -> str:
        return "Disponible" if self._available else "Sin controles compatibles"

    def _run(self) -> None:
        try:
            with _exclusive_control(self._connection.host), requests.Session() as session:
                self._session = session
                session.trust_env = False
                session.auth = HTTPDigestAuth(self._connection.username, self._connection.password)
                self._serve()
        except _ControlBusy:
            with self._condition:
                self._status = "Otra aplicación local tiene el control PTZ de esta cámara."
        except OSError:
            with self._condition:
                self._status = "No fue posible reservar el control PTZ local."
        finally:
            with self._condition:
                self._available.clear()
                if self._closing and not self._unconfirmed:
                    self._status = "Desconectado"

    def _serve(self) -> None:
        while True:
            with self._condition:
                if self._closing:
                    return
            try:
                available = self._capabilities()
            except _IsapiError as error:
                with self._condition:
                    self._status = str(error)
                    if error.auth or self._condition.wait_for(lambda: self._closing, timeout=2):
                        return
            else:
                with self._condition:
                    if self._closing:
                        return
                    self._available = available
                    self._status = self._ready_status()
                break

        active: dict[str, tuple[int, ...]] = {}
        while True:
            with self._condition:
                while not (self._closing or self._stops or self._desired != active):
                    remaining = None if self._deadline is None else self._deadline - monotonic()
                    if remaining is not None and remaining <= 0:
                        break
                    self._condition.wait(remaining)
                if self._deadline is not None and monotonic() >= self._deadline:
                    self._stops.update(self._desired)
                    self._desired.clear()
                    self._deadline = None
                stops = self._stops | (active.keys() - self._desired.keys())
                self._stops.clear()
                previous_ptz = active.get("ptz", ZERO["ptz"])
                desired_ptz = self._desired.get("ptz", ZERO["ptz"])
                # Hikvision puede mantener un eje si recibe un cero junto a otro eje activo.
                # Detener el grupo y releer la orden pendiente antes de reanudarlo.
                if any(old and not new for old, new in zip(previous_ptz, desired_ptz)):
                    stops.add("ptz")
                if not stops:
                    if self._closing:
                        return
                    axis, values = next((axis, values) for axis, values in self._desired.items()
                                        if active.get(axis) != values)
                    groups = self._groups(axis, values)
                    if not groups <= self._available:
                        del self._desired[axis]
                        continue
                    previous = active.get(axis)
                    # Un PUT sin respuesta puede haber llegado al dispositivo.
                    active[axis] = values

            if stops:
                self._stop_axes(stops, active)
                continue
            try:
                self._send(axis, values)
            except _IsapiError as error:
                with self._condition:
                    self._status = str(error)
                    if error.unsupported and len(groups) == 1:
                        self._available.difference_update(groups)
                    if error.unsupported:
                        if previous is None:
                            active.pop(axis, None)
                        else:
                            active[axis] = previous
                    self._desired.clear()
                    self._deadline = None
                    self._stops.update(active)
            else:
                with self._condition:
                    self._status = self._ready_status()

    @staticmethod
    def _groups(axis: str, values: tuple[int, ...]) -> set[str]:
        if axis == "focus":
            return {"focus"}
        pan, tilt, zoom = values
        groups = {"direction"} if pan or tilt else set()
        if zoom:
            groups.add("zoom")
        return groups

    def _stop_axes(self, stops: set[str], active: dict[str, tuple[int, ...]]) -> None:
        failed = {}
        ordered = sorted(stops, key=lambda axis: (axis not in active, axis == "focus"))
        for _ in range(2):
            failed.clear()
            for axis in ordered:
                try:
                    self._send(axis, ZERO[axis])
                except _IsapiError as error:
                    if error.unsupported:
                        groups = {"focus"} if axis == "focus" else {"direction", "zoom"}
                        with self._condition:
                            self._available.difference_update(groups)
                            if axis in active or axis in self._unconfirmed:
                                failed[axis] = str(error)
                    else:
                        failed[axis] = str(error)
            ordered = list(failed)
            if not ordered:
                break

        with self._condition:
            had_unconfirmed = bool(self._unconfirmed)
            for axis in stops:
                active.pop(axis, None)
                self._unconfirmed.pop(axis, None)
            self._unconfirmed.update(failed)
            if self._unconfirmed:
                self._desired.clear()
                self._deadline = None
                detail = next(iter(self._unconfirmed.values()))
                self._status = f"Parada sin confirmar. {detail}"
            elif had_unconfirmed or self._status == "Disponible":
                self._status = self._ready_status()
