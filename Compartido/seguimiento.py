from dataclasses import dataclass, field


RESULT_HOLD_SECONDS = 0.20
RESULT_MAX_AGE_SECONDS = 0.45


@dataclass(frozen=True, slots=True)
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float
    class_id: int
    label: str
    sharpness: float | None = field(default=None, compare=False)
    complete: bool = field(default=True, compare=False)

    def contains(self, x: float, y: float) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2

    def center(self, shape: tuple[int, int]) -> tuple[float, float]:
        height, width = shape
        return (self.x1 + self.x2) / width - 1, (self.y1 + self.y2) / height - 1


@dataclass(frozen=True, slots=True)
class DetectionResult:
    shape: tuple[int, int]
    channel: int
    sequence: int
    boxes: tuple[Detection, ...]
    best_confidence: float | None
    threshold: float
    captured_at: float
    completed_at: float
    fps: float
    inference_ms: float
    regional: bool = False

    @property
    def deadline(self) -> float:
        return min(self.captured_at + RESULT_MAX_AGE_SECONDS,
                   self.completed_at + RESULT_HOLD_SECONDS)

    @property
    def latency_ms(self) -> float:
        return (self.completed_at - self.captured_at) * 1000
