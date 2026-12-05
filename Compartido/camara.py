from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from ipaddress import ip_address
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from numpy import uint8
    from numpy.typing import NDArray


CHANNELS = (101, 102, 103)


class DecoderPreference(StrEnum):
    AUTO = "auto"
    CUDA = "cuda"
    CPU = "cpu"


@dataclass(frozen=True, slots=True)
class CameraConnection:
    host: str
    http_port: int
    rtsp_port: int
    username: str
    password: str = field(repr=False)

    @property
    def url_host(self) -> str:
        address = ip_address(self.host)
        return f"[{address}]" if address.version == 6 else str(address)


@dataclass(frozen=True, slots=True)
class VideoFrame:
    sequence: int
    channel: int
    received_at: float
    pixels: NDArray[uint8] = field(repr=False, compare=False)

    @property
    def resolution(self) -> tuple[int, int]:
        height, width = self.pixels.shape[:2]
        return width, height


@dataclass(frozen=True, slots=True)
class VideoSnapshot:
    channel: int
    status: str
    frame: VideoFrame | None = None
    fps: float | None = None
    device: Literal["CUDA", "CPU"] | None = None


@dataclass(frozen=True, slots=True)
class PtzSnapshot:
    available: frozenset[str]
    status: str
    stop_unconfirmed: bool


@dataclass(frozen=True, slots=True)
class PtzPosition:
    elevation: int
    azimuth: int
    zoom: int | None = None

    def __post_init__(self) -> None:
        if (type(self.elevation) is not int or not -900 <= self.elevation <= 2700
                or type(self.azimuth) is not int or not 0 <= self.azimuth <= 3600
                or (self.zoom is not None and (type(self.zoom) is not int or not 0 <= self.zoom <= 1000))):
            raise ValueError("La posición absoluta PTZ está fuera de rango.")


@dataclass(frozen=True, slots=True)
class PtzPositionSample:
    observed_at: float
    position: PtzPosition
