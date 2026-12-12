"""Frame ranges on the output timeline, independent of source media clocks."""

from dataclasses import dataclass
from math import ceil


@dataclass(frozen=True)
class Span:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start

    def intersects(self, other: "Span") -> bool:
        return self.start < other.end and other.start < self.end

    def padded(self, seconds: float, limit: float) -> "Span":
        return Span(max(0, self.start - seconds), min(limit, self.end + seconds))


@dataclass(frozen=True)
class FrameRange:
    start: int
    end: int
    fps: int

    @classmethod
    def append(cls, start: int, duration: float, fps: int) -> "FrameRange":
        return cls(start, start + ceil(duration * fps - 1e-9), fps)

    @property
    def count(self) -> int:
        return self.end - self.start

    @property
    def time(self) -> Span:
        return Span(self.start / self.fps, self.end / self.fps)
