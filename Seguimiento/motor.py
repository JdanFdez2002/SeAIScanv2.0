from dataclasses import dataclass
from math import hypot
from time import monotonic

from Camara.isapi import IsapiController
from Compartido.seguimiento import Detection, DetectionResult
from Configuracion.seguimiento import TrackingSettings


COMMAND_INTERVAL = 0.12
MOTION_MAX_AGE_SECONDS = 0.55
MOTION_HOLD_SECONDS = 0.30
LOSS_SECONDS = 1.2
MATCH_RADIUS = 0.45
ZOOM_STEP_SECONDS = 0.20
MAX_WIDEN_STEPS = 3
MANUAL_LEASE_SECONDS = 0.4
EDGE_MARGIN = 0.06
CAPTURE_ZOOM_LIMIT = 0.90
CAPTURE_ZOOM_RESUME = 0.87
CAPTURE_ZOOM_SLOW_AT = 0.85
ZOOM_READ_SECONDS = 0.65
CAPTURE_STABLE_SECONDS = 0.30
CAPTURE_MIN_SHARPNESS = 6.0
STOPPED = (0, 0, 0)


def _tracking_axis(error: float, moving: int, near_speed: int, far_speed: int) -> int:
    distance = abs(error)
    if distance <= (0.07 if moving else 0.12):
        return 0
    fraction = (distance - 0.25) / (0.60 - 0.25)
    speed = round(near_speed + max(0.0, min(1.0, fraction)) * (far_speed - near_speed))
    return speed if error > 0 else -speed


def _box_size(box: Detection, shape: tuple[int, int]) -> float:
    height, width = shape
    return max((box.x2 - box.x1) / width, (box.y2 - box.y1) / height)


def _margin(box: Detection, shape: tuple[int, int]) -> float:
    height, width = shape
    return min(box.x1 / width, 1 - box.x2 / width, box.y1 / height, 1 - box.y2 / height)


@dataclass(frozen=True, slots=True)
class TrackingSnapshot:
    enabled: bool
    status: str
    target: Detection | None
    manual_target: bool
    search_center: tuple[float, float] | None = None
    target_result: DetectionResult | None = None
    preparing_capture: bool = False
    ready_for_capture: bool = False


class Tracker:
    """Coordina seguimiento y mando manual en un único controlador PTZ."""

    def __init__(self, ptz: IsapiController, settings: TrackingSettings = TrackingSettings()) -> None:
        self._ptz = ptz
        self._settings = settings
        self._enabled = self._manual_moving = False
        self._status = "Desactivado"
        self._processed_at = monotonic()
        self._motion = STOPPED
        self._motion_until = self._next_direction_at = 0.0
        self._clear_target()

    def _clear_target(self) -> None:
        self._target: Detection | None = None
        self._observation: DetectionResult | None = None
        self._manual_target = False
        self._velocity = (0.0, 0.0)
        self._recovery_steps = 0
        self._zoom_intent = 0
        self._zoom_ended_at = float("-inf")
        self._zoom_progress = (0.0, 0)
        self._zoom_check_at: float | None = None
        self._reset_capture()

    def _reset_capture(self) -> None:
        self._framing_limit = self._optical_limit = False
        self._stable_since: float | None = None
        self._focus_ready_at: float | None = None

    def configure(self, settings: TrackingSettings) -> None:
        if self._settings.maximum_closeup != settings.maximum_closeup:
            self._halt(monotonic())
            self._zoom_intent = 0
            self._zoom_progress = (0.0, 0)
            self._zoom_check_at = None
            self._reset_capture()
        self._settings = settings

    def snapshot(self) -> TrackingSnapshot:
        now = monotonic()
        observation, target = self._observation, self._target
        center = target.center(observation.shape) if observation is not None and target is not None else None
        if observation is not None and now >= observation.captured_at + LOSS_SECONDS:
            observation, target = None, None
        preparing = self._enabled and observation is not None and (self._framing_limit or self._optical_limit)
        ready = bool(preparing and observation is not None and self._stable_since is not None
                     and now < observation.deadline
                     and observation.captured_at == self._processed_at
                     and observation.captured_at - self._stable_since >= CAPTURE_STABLE_SECONDS)
        status = "Listo para captura" if ready else self._status
        return TrackingSnapshot(self._enabled, status, target, self._manual_target, center, observation,
                                preparing, ready)

    def set_enabled(self, enabled: bool) -> None:
        if enabled == self._enabled or (enabled and self._manual_moving):
            return
        if enabled:
            self._enabled = True
            if not self._manual_target:
                self._processed_at = monotonic()
            self._status = "Buscando objetivo…"
        else:
            self.stop()

    def stop(self) -> None:
        """La parada del operador cancela todos los ejes y cualquier recuperación."""
        self._ptz.stop()
        self._enabled = self._manual_moving = False
        self._processed_at = monotonic()
        self._motion = STOPPED
        self._motion_until = self._next_direction_at = 0.0
        self._clear_target()
        self._status = "Desactivado"

    def manual_command(self, pan: int = 0, tilt: int = 0, zoom: int = 0, focus: int = 0) -> None:
        if pan or tilt or zoom or focus:
            if self._enabled or self._manual_target:
                self.stop()
            self._manual_moving = True
            self._status = "Control manual"
            self._ptz.command(pan, tilt, zoom, focus, until=monotonic() + MANUAL_LEASE_SECONDS)
        elif self._manual_moving:
            self._manual_moving = False
            self._status = "Desactivado"
            self._ptz.command()

    def select_target(self, result: DetectionResult, box: Detection) -> bool:
        now = monotonic()
        if now >= result.deadline or box not in result.boxes or self._manual_moving:
            return False
        self._halt(now)
        self._clear_target()
        self._manual_target = True
        self._processed_at = result.captured_at
        self._observe(result, box)
        return True

    def _send(self, motion: tuple[int, int, int], until: float) -> None:
        self._stable_since = None
        if motion != self._motion or until != self._motion_until:
            self._ptz.command(*motion, until=until)
            self._motion, self._motion_until = motion, until

    def _halt(self, now: float) -> None:
        if self._motion != STOPPED:
            self._ptz.command()
            if self._motion[2]:
                self._zoom_ended_at = now
                self._zoom_check_at = None
            self._motion, self._motion_until = STOPPED, 0.0

    def _match(self, result: DetectionResult) -> Detection | None:
        if self._target is None:
            return max(result.boxes, key=lambda box: box.confidence, default=None)
        x, y = self._target.center(result.shape)

        def distance(box: Detection) -> float:
            cx, cy = box.center(result.shape)
            return hypot(cx - x, cy - y)

        candidates = (box for box in result.boxes if box.class_id == self._target.class_id)
        closest = min(candidates, key=distance, default=None)
        return closest if closest is not None and distance(closest) <= MATCH_RADIUS else None

    def _observe(self, result: DetectionResult, target: Detection) -> None:
        previous = self._observation
        dt = result.captured_at - previous.captured_at if previous is not None else 0.0
        if self._target is not None and dt > 0:
            center = target.center(result.shape)
            old_center = self._target.center(result.shape)
            dx, dy = center[0] - old_center[0], center[1] - old_center[1]
            old_size = _box_size(self._target, result.shape)
            new_size = _box_size(target, result.shape)
            if dt > MOTION_MAX_AGE_SECONDS or hypot(dx, dy) > 0.04 or abs(new_size - old_size) > old_size * 0.12:
                self._stable_since = None
            if dt < 0.38:
                alpha = dt / (dt + 0.10)
                self._velocity = tuple(speed + alpha * (max(-1.8, min(1.8, delta / dt)) - speed)
                                       for speed, delta in zip(self._velocity, (dx, dy)))
            else:
                self._velocity = (0.0, 0.0)
        else:
            self._velocity = (0.0, 0.0)
            self._stable_since = None
        self._observation, self._target = result, target

    def update(self, result: DetectionResult | None, *, video_ready: bool,
               detection_enabled: bool = True) -> TrackingSnapshot:
        """Acepta cada observación una vez y controla el PTZ también entre observaciones."""
        now = monotonic()
        if not video_ready:
            if self._enabled or self._manual_moving or self._manual_target:
                self.stop()
            return self.snapshot()
        if not self._enabled and not self._manual_target:
            return self.snapshot()
        if not detection_enabled:
            self._halt(now)
            self._clear_target()
            self._status = "En espera de detección" if self._enabled else "Desactivado"
            return self.snapshot()

        ptz = self._ptz.snapshot()
        if self._enabled and (ptz.stop_unconfirmed or "direction" not in ptz.available):
            self.stop()
            self._status = ptz.status
            return self.snapshot()

        if self._motion != STOPPED and now >= self._motion_until:
            self._halt(self._motion_until)

        if result is not None and self._processed_at < result.captured_at and now < result.deadline:
            self._processed_at = result.captured_at
            previous = self._observation
            if previous is not None and (previous.channel, previous.shape) != (result.channel, result.shape):
                self._halt(now)
                self._clear_target()
            target = self._match(result)
            if target is not None and (self._enabled or self._manual_target):
                if self._recovery_steps:
                    self._halt(now)
                    self._recovery_steps = 0
                    self._zoom_intent = 0
                    self._zoom_progress = (0.0, 0)
                self._observe(result, target)
            else:
                self._stable_since = None

        if self._enabled:
            can_zoom = "zoom" in ptz.available
            observation, target = self._observation, self._target
            if observation is None or target is None:
                self._status = "Buscando objetivo…"
            elif now >= observation.captured_at + LOSS_SECONDS:
                self._reset_capture()
                self._recover(now, can_zoom)
            else:
                self._follow(observation, target, now, can_zoom)
        return self.snapshot()

    def _recover(self, now: float, can_zoom: bool) -> None:
        if self._motion != STOPPED:
            return
        if can_zoom and now < self._zoom_ready_at:
            self._status = "Recuperando objetivo…"
            return
        if can_zoom and self._recovery_steps < MAX_WIDEN_STEPS:
            self._recovery_steps += 1
            self._send((0, 0, -min(20, self._settings.near_speed)), now + ZOOM_STEP_SECONDS)
            self._status = "Recuperando objetivo · Abriendo el plano…"
        elif self._manual_target:
            self._status = "Objetivo manual perdido"
        else:
            self._clear_target()
            self._status = "Objetivo perdido · Buscando…"

    @property
    def _zoom_ready_at(self) -> float:
        return self._zoom_ended_at + self._settings.focus_settle_ms / 1000

    def _follow(self, observation: DetectionResult, box: Detection, now: float, can_zoom: bool) -> None:
        until = min(observation.captured_at + MOTION_MAX_AGE_SECONDS,
                    observation.completed_at + MOTION_HOLD_SECONDS)
        if now >= until:
            self._status = "Manteniendo la última posición fiable…"
            return

        x, y = box.center(observation.shape)
        lead = self._settings.prediction_ms / 1000 * box.confidence
        speeds = self._settings.near_speed, self._settings.far_speed
        pan, tilt, active_zoom = self._motion
        direction = (_tracking_axis(x + self._velocity[0] * lead, pan, *speeds),
                     _tracking_axis(-y - self._velocity[1] * lead, tilt, *speeds))
        margin = _margin(box, observation.shape)
        size = _box_size(box, observation.shape)
        centered = not any(direction) and max(abs(x), abs(y)) <= 0.12
        if centered and box.complete:
            self._framing_limit = self._at_framing_limit(size, margin)
        if active_zoom:
            if not can_zoom or (active_zoom > 0 and
                                (any(direction) or margin < EDGE_MARGIN or self._framing_limit)):
                self._halt(now)
            else:
                return
        if any(direction):
            braking = any(old and (new * old <= 0 or abs(new) < abs(old))
                          for old, new in zip((pan, tilt), direction))
            if now < self._next_direction_at and not braking and (pan or tilt):
                direction = pan, tilt
            if direction != self._motion[:2]:
                self._next_direction_at = now + COMMAND_INTERVAL
            self._send((*direction, 0), until)
            self._status = "Centrando…"
            return

        self._halt(now)
        self._status = "Centrado"
        if not centered:
            self._stable_since = None
            return

        zoom = self._zoom_speed(box, size, margin) if can_zoom else 0
        waiting_for_zoom, fraction = False, None
        if (zoom > 0 or self._optical_limit) and can_zoom and not self._ptz.digital_zoom_configured:
            waiting_for_zoom, fraction = self._check_optical_zoom(now)
        if zoom >= 0 and (self._framing_limit or self._optical_limit):
            self._prepare_capture(observation, box, now)
            return
        self._stable_since = self._focus_ready_at = None
        if not zoom:
            self._zoom_intent = 0
            self._zoom_progress = (0.0, 0)
            return
        if zoom > 0 and self._ptz.digital_zoom_configured:
            self._status = "Centrado · Zoom digital habilitado en la cámara"
            return
        if zoom > 0 and waiting_for_zoom:
            self._status = "Centrado · Consultando posición del zoom…"
            return
        if now < self._zoom_ready_at:
            self._status = "Centrado · Estabilizando enfoque…"
            return
        if observation.captured_at <= self._zoom_ended_at:
            self._status = "Centrado · Esperando imagen posterior al zoom…"
            return

        if zoom > 0:
            baseline, steps = self._zoom_progress
            if size >= baseline * 1.02:
                baseline, steps = size, 0
            if steps >= 4:
                self._status = "Centrado · Zoom sin aumento observable"
                return
            self._zoom_progress = (baseline, steps + 1)
        else:
            self._zoom_progress = (0.0, 0)
        self._zoom_intent = zoom
        pulse = 0.08 if zoom > 0 and fraction is not None and fraction >= CAPTURE_ZOOM_SLOW_AT else ZOOM_STEP_SECONDS
        self._send((0, 0, zoom), min(now + pulse, until))
        self._status = "Acercando…" if zoom > 0 else "Abriendo el plano…"

    def _at_framing_limit(self, size: float, margin: float) -> bool:
        if self._settings.maximum_closeup:
            return margin <= EDGE_MARGIN + (0.025 if self._framing_limit else 0.0)
        limit = 0.24 if self._zoom_intent > 0 else 0.16
        return size >= limit - (0.025 if self._framing_limit else 0.0)

    def _check_optical_zoom(self, now: float) -> tuple[bool, float | None]:
        sample, supported = self._ptz.zoom_snapshot()
        if not supported:
            return False, None
        if self._zoom_check_at is None:
            self._zoom_check_at = now
        if sample is not None and sample[0] >= self._zoom_check_at:
            fraction = sample[1]
            if fraction is not None:
                limit = CAPTURE_ZOOM_RESUME if self._optical_limit else CAPTURE_ZOOM_LIMIT
                self._optical_limit = fraction >= limit
            return False, fraction
        until = self._zoom_check_at + ZOOM_READ_SECONDS
        if now < until:
            self._ptz.sample_position(self._zoom_check_at, until=until, zoom_only=True)
            return True, None
        return False, None

    def _prepare_capture(self, observation: DetectionResult, box: Detection, now: float) -> None:
        self._status = "Preparando captura…"
        if now >= observation.deadline or observation.captured_at != self._processed_at:
            return
        if not box.complete or observation.captured_at <= self._zoom_ended_at or now < self._zoom_ready_at:
            self._stable_since = None
            return
        if box.sharpness is None or box.sharpness < CAPTURE_MIN_SHARPNESS:
            self._stable_since = None
            if self._focus_ready_at is None:
                height, width = observation.shape
                rect = tuple(round(1000 * value / extent) for value, extent in
                             zip((box.x1, box.y1, box.x2, box.y2), (width, height, width, height)))
                if (0 <= rect[0] < rect[2] <= 1000 and 0 <= rect[1] < rect[3] <= 1000
                        and self._ptz.focus_region(rect, until=observation.deadline)):
                    self._focus_ready_at = now + self._settings.focus_settle_ms / 1000
            return
        if self._focus_ready_at is not None and observation.captured_at < self._focus_ready_at:
            return
        if self._stable_since is None:
            self._stable_since = observation.captured_at

    def _zoom_speed(self, box: Detection, size: float, margin: float) -> int:
        near, far = self._settings.near_speed, self._settings.far_speed
        if self._settings.maximum_closeup:
            if margin < EDGE_MARGIN / 2:
                return -min(12, near)
            if box.complete and margin > EDGE_MARGIN:
                return max(1, round(min(30, far) * min(1.0, (margin - EDGE_MARGIN) / 0.44)))
        else:
            if size >= (0.36 if self._zoom_intent < 0 else 0.44):
                return -min(35, far if size >= 0.55 else near)
            if size <= (0.24 if self._zoom_intent > 0 else 0.16):
                return min(30, far if size < 0.12 else near)
        return 0
