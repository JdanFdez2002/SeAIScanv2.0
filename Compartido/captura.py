from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from numpy import uint8
from numpy.typing import NDArray

from Compartido.seguimiento import Detection


@dataclass(frozen=True, slots=True)
class Photo:
    acquired_at: datetime
    pixels: NDArray[uint8] = field(repr=False, compare=False)
    encoded: bytes = field(repr=False, compare=False)
    sharpness: float
    source_path: Path | None = None
    channel: int | None = None

    @property
    def resolution(self) -> tuple[int, int]:
        height, width = self.pixels.shape[:2]
        return width, height


@dataclass(frozen=True, slots=True)
class PreparedImage:
    photo: Photo
    detection: Detection | None
    crop_bounds: tuple[int, int, int, int]
    pixels: NDArray[uint8] = field(repr=False, compare=False)
    sharpness: float

    @property
    def resolution(self) -> tuple[int, int]:
        height, width = self.pixels.shape[:2]
        return width, height


@dataclass(frozen=True, slots=True)
class CaptureResult:
    photo: Photo
    detections: tuple[Detection, ...]
    selected_index: int | None
    prepared_images: tuple[PreparedImage, ...]
    device: str
    margin: int

    @property
    def selected_image(self) -> PreparedImage:
        index = self.selected_index if self.selected_index is not None else 0
        return self.prepared_images[index]

    @property
    def target(self) -> Detection | None:
        return self.selected_image.detection

    @property
    def crop_bounds(self) -> tuple[int, int, int, int]:
        return self.selected_image.crop_bounds

    @property
    def prepared(self) -> NDArray[uint8]:
        return self.selected_image.pixels

    @property
    def prepared_sharpness(self) -> float:
        return self.selected_image.sharpness

    @property
    def prepared_resolution(self) -> tuple[int, int]:
        return self.selected_image.resolution
