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

from Compartido.camara import CameraConnection, PtzPosition, PtzPositionSample, PtzSnapshot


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
        self._position_request: tuple[float, float, bool] | None = None
        self._position_sample: PtzPositionSample | None = None
        self._position_unavailable = False
        self._zoom_range: tuple[str, str, float, float] | None = None
        self._zoom_sample: tuple[float, float | None] | None = None
        self._focus_request: tuple[tuple[int, int, int, int], float] | None = None
        self._focus_applied = False
        self._digital_zoom_configured = False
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
            self._focus_request = None
            if "direction" not in self._available:
                pan = tilt = 0
            if "zoom" not in self._available:
                zoom = 0
            desired = {}
            if pan or tilt or zoom:
                desired["ptz"] = (pan, tilt, zoom)
            if focus and "focus" in self._available:
                desired["focus"] = (focus,)
            if desired:
                self._position_request = None
            self._stops.update(self._desired.keys() - desired.keys())
            self._desired = desired
            self._deadline = until if desired else None
            self._condition.notify()

    def sample_position(self, observed_at: float, *, until: float, zoom_only: bool = False) -> None:
        """En reposo, solicita la posición PTZ o la fracción del recorrido óptico."""
        if not isfinite(observed_at) or not isfinite(until):
            raise ValueError("La observación y el vencimiento PTZ deben ser tiempos monotónicos finitos.")
        with self._condition:
            supported = self._zoom_range is not None if zoom_only else not self._position_unavailable
            if (not self._closing and supported and not self._unconfirmed
                    and not self._desired and self._position_request is None
                    and "direction" in self._available and monotonic() < until):
                self._position_request = (observed_at, until, zoom_only)
                self._condition.notify()

    def zoom_snapshot(self) -> tuple[tuple[float, float | None] | None, bool]:
        """Devuelve la última fracción del recorrido óptico y si el canal declara su rango."""
        with self._condition:
            return self._zoom_sample, self._zoom_range is not None

    def focus_region(self, rect: tuple[int, int, int, int], *, until: float) -> bool:
        """Solicita Regional Focus en coordenadas ISAPI 0–1000 cuando los ejes están quietos."""
        if len(rect) != 4 or any(type(v) is not int for v in rect) or not isfinite(until):
            raise ValueError("Rectángulo o vencimiento de enfoque inválido.")
        x1, y1, x2, y2 = rect
        if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
            raise ValueError("Región de enfoque fuera del encuadre.")
        with self._condition:
            if (self._closing or self._stops or self._unconfirmed or self._desired or monotonic() >= until
                    or "regional_focus" not in self._available or self._focus_request is not None):
                return False
            self._focus_request = (rect, until)
            self._focus_applied = False
            self._condition.notify()
            return True

    def regional_focus_status(self) -> str:
        with self._condition:
            if "regional_focus" not in self._available:
                return "Autofoco de cámara"
            if self._focus_request:
                return "Enfoque regional solicitado"
            return "Región de enfoque aceptada" if self._focus_applied else "Enfoque regional disponible"

    @property
    def digital_zoom_configured(self) -> bool:
        """Indica si el canal declaró un factor digital superior a 1× al conectar."""
        return self._digital_zoom_configured

    def cancel_region_focus(self) -> None:
        with self._condition:
            self._focus_request = None
            self._focus_applied = False

    def _apply_focus_region(self, request) -> None:
        rect, until = request
        root = ET.Element("RegionalFocus", {"version": "2.0", "xmlns": "http://www.isapi.com/ver20/XMLSchema"})
        for tag, x, y in (("StartPoint", *rect[:2]), ("EndPoint", *rect[2:])):
            point = ET.SubElement(root, tag)
            ET.SubElement(point, "positionX").text = str(x)
            ET.SubElement(point, "positionY").text = str(y)
        with self._condition:
            if self._focus_request is not request:
                return
            if self._closing or self._unconfirmed or self._desired or self._stops:
                self._focus_request = None
                return
        accepted = False
        try:
            if monotonic() < until:
                self._request("PUT", "/ISAPI/Image/channels/1/regionalFocus", ET.tostring(root), timeout=(0.25, 0.30))
                accepted = True
        except _IsapiError:
            with self._condition:
                self._available.discard("regional_focus")
        finally:
            with self._condition:
                if self._focus_request is request:
                    self._focus_request = None
                    self._focus_applied = accepted

    def position_snapshot(self) -> tuple[PtzPositionSample | None, bool]:
        """Devuelve la última lectura y si el control absoluto resultó incompatible."""
        with self._condition:
            return self._position_sample, self._position_unavailable

    def move_absolute(self, position: PtzPosition, *, until: float) -> bool:
        """Solicita o renueva un destino absoluto con parada al vencer el plazo."""
        if not isfinite(until):
            raise ValueError("El vencimiento PTZ debe ser un tiempo monotónico finito.")
        with self._condition:
            if (self._closing or self._unconfirmed or self._position_unavailable
                    or "direction" not in self._available or monotonic() >= until):
                return False
            values = (position.elevation, position.azimuth)
            if position.zoom is not None and "zoom" in self._available:
                values += (position.zoom,)
            desired = {"absolute": values}
            if self._desired and self._desired != desired:
                return False
            self._position_request = None
            self._desired = desired
            self._deadline = until
            self._focus_request = None
            self._condition.notify()
            return True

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
        self._focus_request = None
        self._focus_applied = False
        self._stops.update(self._desired)
        self._stops.update(self._unconfirmed)
        if self._available & {"direction", "zoom"}:
            self._stops.add("ptz")
        if "focus" in self._available:
            self._stops.add("focus")
        self._desired.clear()
        self._deadline = None
        self._position_request = None
        self._condition.notify()

    def _request(self, method: str, path: str, data: bytes | None = None,
                 *, timeout: tuple[float, float] = (1, 1.5)) -> dict[str, ET.Element]:
        headers = {"Content-Type": "application/xml"} if data is not None else None
        try:
            response = self._session.request(method, self._base_url + path, data=data,
                                             headers=headers, timeout=timeout, allow_redirects=False)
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
        try:
            image = self._request("GET", "/ISAPI/Image/channels/1/capabilities")
        except _IsapiError:
            image = {}
        region = image.get("isSupportRegionalFocus")
        if "DigitalZoom" in image:
            try:
                digital = self._request("GET", "/ISAPI/Image/channels/1").get("DigitalZoom")
                if digital is not None:
                    ratio = digital.findtext("{*}ZoomRatio", default="").strip().lower().removesuffix("x")
                    self._digital_zoom_configured = float(ratio) > 1.0
            except (_IsapiError, ValueError):
                pass
        if region is None:
            try:
                cap = self._request("GET", "/ISAPI/Image/channels/1/imageCap")
                region = cap.get("isSupportRegionalFocus")
            except _IsapiError:
                pass
        if region is not None and (region.text or "").strip().lower() in {"true", "1"}:
            available.add("regional_focus")
        if flags.get("isSupportFocus") == "false":
            available.discard("focus")
        elif flags.get("isSupportFocus") != "true":
            focus_style = image.get("focusStyle")
            if focus_style is not None:
                modes = {mode.strip().casefold() for mode in focus_style.get("opt", "").split(",")}
                if modes == {"auto"}:
                    available.discard("focus")
        if "zoom" in available and not self._digital_zoom_configured:
            self._zoom_range = self._optical_zoom_range(ptz)
        return available

    def _optical_zoom_range(self, ptz: dict[str, ET.Element]) -> tuple[str, str, float, float] | None:
        high = ptz.get("AbsoluteHigh")
        legacy = high.find("{*}absoluteZoom") if high is not None else None
        path = PTZ_CHANNEL + "/absoluteEx"
        try:
            fields = self._request("GET", path + "/capabilities", timeout=(0.25, 0.30))
        except _IsapiError:
            fields = {}
        for endpoint, name, node in ((path, "absoluteZoom", fields.get("absoluteZoom")),
                                     (path, "focalLen", fields.get("focalLen")),
                                     (PTZ_CHANNEL + "/status", "absoluteZoom", legacy)):
            if node is None:
                continue
            try:
                lower, upper = float(node.attrib["min"]), float(node.attrib["max"])
            except (KeyError, ValueError):
                continue
            if isfinite(lower) and isfinite(upper) and 0 <= lower < upper:
                return endpoint, name, lower, upper
        return None

    def _send(self, axis: str, values: tuple[int, ...]) -> None:
        if axis == "focus":
            path, root_tag, names = FOCUS_PATH, "FocusData", ("focus",)
        elif axis == "absolute":
            path, root_tag = PTZ_CHANNEL + "/absolute", "PTZData"
            names = ("elevation", "azimuth", "absoluteZoom")
        else:
            path, root_tag, names = PTZ_CHANNEL + "/continuous", "PTZData", ("pan", "tilt", "zoom")
        root = ET.Element(root_tag, {"version": "2.0", "xmlns": XML_NS})
        target = ET.SubElement(root, "AbsoluteHigh") if axis == "absolute" else root
        for name, value in zip(names, values):
            ET.SubElement(target, name).text = str(value)
        self._request("PUT", path, ET.tostring(root, encoding="utf-8"))

    def _read_position(self, request: tuple[float, float, bool]) -> None:
        with self._condition:
            if self._position_request is not request:
                return
        observed_at, until, zoom_only = request
        if zoom_only:
            self._read_zoom(request)
            return
        position = None
        unsupported = False
        if monotonic() < until:
            try:
                fields = self._request("GET", PTZ_CHANNEL + "/status", timeout=(0.25, 0.30))
                angles = {node.tag.rsplit("}", 1)[-1]: node.text for node in fields["AbsoluteHigh"].iter()}
                try:
                    zoom = int(angles["absoluteZoom"])
                except (KeyError, ValueError, TypeError):
                    zoom = None
                if zoom is not None and not 0 <= zoom <= 1000:
                    zoom = None
                position = PtzPosition(int(angles["elevation"]), int(angles["azimuth"]), zoom)
            except _IsapiError as error:
                unsupported = error.unsupported
            except (KeyError, ValueError, TypeError):
                unsupported = True
        with self._condition:
            if self._position_request is request:
                self._position_request = None
                self._position_unavailable = unsupported
                if position is not None and monotonic() < until:
                    self._position_sample = PtzPositionSample(observed_at, position)

    def _read_zoom(self, request: tuple[float, float, bool]) -> None:
        observed_at, until, _ = request
        fraction = None
        unsupported = False
        if self._zoom_range is not None and monotonic() < until:
            path, field, lower, upper = self._zoom_range
            try:
                fields = self._request("GET", path, timeout=(0.25, 0.30))
                raw = (fields["AbsoluteHigh"].findtext("{*}absoluteZoom")
                       if path.endswith("/status") else fields[field].text)
                value = float(raw)
                if lower <= value <= upper:
                    fraction = (value - lower) / (upper - lower)
            except _IsapiError as error:
                unsupported = error.unsupported
            except (KeyError, TypeError, ValueError):
                pass
        with self._condition:
            if self._position_request is request:
                self._position_request = None
                self._zoom_sample = (observed_at, fraction if monotonic() < until else None)
                if unsupported:
                    self._zoom_range = None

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
                while not (self._closing or self._stops or self._desired != active
                           or self._position_request is not None or self._focus_request is not None):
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
                if "absolute" in stops:
                    stops.remove("absolute")
                    stops.add("ptz")
                previous_ptz = active.get("ptz", ZERO["ptz"])
                desired_ptz = self._desired.get("ptz", ZERO["ptz"])
                # Hikvision puede mantener un eje si recibe un cero junto a otro eje activo.
                # Detener el grupo y releer la orden pendiente antes de reanudarlo.
                if any(old and not new for old, new in zip(previous_ptz, desired_ptz)):
                    stops.add("ptz")
                if not stops:
                    if self._closing:
                        return
                    request = self._position_request
                    focus_request = self._focus_request
                    if request is None and focus_request is None:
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
            if focus_request is not None:
                self._apply_focus_region(focus_request)
                continue
            if request is not None:
                self._read_position(request)
                continue
            try:
                self._send(axis, values)
            except _IsapiError as error:
                with self._condition:
                    self._status = str(error)
                    if axis == "absolute":
                        self._position_unavailable = True
                    elif error.unsupported and len(groups) == 1:
                        self._available.difference_update(groups)
                    if error.unsupported:
                        if previous is None:
                            active.pop(axis, None)
                        else:
                            active[axis] = previous
                    self._desired.clear()
                    self._deadline = None
                    self._position_request = None
                    self._stops.update(active)
            else:
                with self._condition:
                    self._status = self._ready_status()

    @staticmethod
    def _groups(axis: str, values: tuple[int, ...]) -> set[str]:
        if axis == "focus":
            return {"focus"}
        if axis == "absolute":
            return {"direction", "zoom"} if len(values) == 3 else {"direction"}
        pan, tilt, zoom = values
        groups = {"direction"} if pan or tilt else set()
        if zoom:
            groups.add("zoom")
        return groups

    def _stop_axes(self, stops: set[str], active: dict[str, tuple[int, ...]]) -> None:
        failed = {}
        active_axes = set(active)
        if "absolute" in active_axes:
            active_axes.add("ptz")
        ordered = sorted(stops, key=lambda axis: (axis not in active_axes, axis == "focus"))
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
                            if axis in active_axes or axis in self._unconfirmed:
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
                if axis == "ptz":
                    active.pop("absolute", None)
                self._unconfirmed.pop(axis, None)
            self._unconfirmed.update(failed)
            if self._unconfirmed:
                self._desired.clear()
                self._deadline = None
                self._position_request = None
                detail = next(iter(self._unconfirmed.values()))
                self._status = f"Parada sin confirmar. {detail}"
            elif had_unconfirmed or self._status == "Disponible":
                self._status = self._ready_status()
