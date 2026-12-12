"""Two-point audio alignment in the reference video clock."""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel

from speedcut.media import ffmpeg, probe
from speedcut.project import ProjectError

RATE = 16_000
MIN_CORRELATION = 0.48
MAX_RESIDUAL_MS = 45


@dataclass(frozen=True)
class Media:
    role: str
    path: Path
    duration: float
    video: bool
    audio: bool


def inspect(role: str, path: Path) -> Media:
    data = probe(path)
    visual = any(s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
                 for s in data["streams"])
    sound = any(s["codec_type"] == "audio" for s in data["streams"])
    times = [s.get("duration") for s in data["streams"]
             if s["codec_type"] == ("video" if visual else "audio")]
    times.append(data["format"].get("duration"))
    duration = next((float(t) for t in times if t not in {None, "", "N/A"} and float(t) > 0), 0)
    if not isfinite(duration) or duration <= 0 or not (visual or sound):
        raise ProjectError(f"미디어 길이 또는 스트림을 확인할 수 없습니다. {path.name}")
    return Media(role, path, duration, visual, sound)


class Alignment(BaseModel):
    track: str
    start_offset_ms: float
    end_offset_ms: float
    drift_ratio: float
    correlation_start: float | None = None
    correlation_end: float | None = None
    clap_detected: bool
    clock_offset_ms: float
    reference_anchors_sec: tuple[float, float]
    track_anchors_sec: tuple[float, float]
    residual_ms: tuple[float, float] | None = None
    method: Literal["correlation", "manual"] = "correlation"


class Sync(BaseModel):
    reference_track: str
    voice_track: str
    aligned_tracks: list[Alignment]


def _samples(source: Path, start: float, seconds: float) -> np.ndarray:
    result = ffmpeg("-ss", f"{max(0, start):.8f}", "-i", source, "-t", f"{seconds:.8f}",
                    "-map", "0:a:0", "-ac", 1, "-ar", RATE, "-f", "f32le", "pipe:1")
    return np.frombuffer(result.stdout, dtype="<f4")


def correlate(query: np.ndarray, search: np.ndarray) -> tuple[int, float]:
    """Return the lag that maximizes energy-normalized, mean-centered correlation."""
    width = len(query)
    if width < RATE // 10 or len(search) < width:
        return 0, 0
    query = query.astype(np.float64)
    query -= query.mean()
    variance = float(np.dot(query, query))
    if variance < 1e-7:
        return 0, 0
    signal = search.astype(np.float64)
    n = 1 << (width + len(search) - 2).bit_length()
    cross = np.fft.irfft(np.fft.rfft(signal, n) * np.fft.rfft(query[::-1], n), n)
    sums = np.concatenate(([0.0], signal.cumsum()))
    squares = np.concatenate(([0.0], (signal * signal).cumsum()))
    local = (squares[width:] - squares[:-width]) - (sums[width:] - sums[:-width]) ** 2 / width
    valid = local > 1e-7
    scores = np.zeros(len(local))
    scores[valid] = abs(cross[width - 1:len(search)][valid]) / np.sqrt(variance * local[valid])
    position = int(np.argmax(scores))
    return position, min(1.0, float(scores[position]))


def _anchors(signal: np.ndarray) -> tuple[list[int], int]:
    frame = RATE // 100
    count = len(signal) // frame
    if count < 20:
        return [0], -1
    blocks = signal[:count * frame].reshape(count, frame)
    powers = np.mean(blocks.astype(np.float64) ** 2, axis=1)
    # Rank by broadband onset strength. Speech vowels can be louder than a clap.
    history = np.maximum(1e-9, np.convolve(powers, np.ones(10) / 10, mode="valid")[:-1])
    high_frequency = np.mean(np.diff(blocks[10:].astype(np.float64), axis=1) ** 2, axis=1)
    broadband = high_frequency / np.maximum(powers[10:], 1e-9)
    plausible = (powers[10:] > 0.008) & (powers[10:] > history * 11) & (broadband > 0.4)
    score = np.where(plausible, powers[10:] * broadband, 0)
    if np.any(score > 0):
        clap = (int(np.argmax(score)) + 10) * frame
        return [clap, len(signal) // 3, len(signal) * 2 // 3], clap
    positions = [int(np.argmax(powers[lo:hi])) * frame + lo * frame
                 for lo, hi in ((0, count // 3), (count // 3, count * 2 // 3),
                                (count * 2 // 3, count))]
    return positions, -1


def _estimate(reference: Media, other: Media, ending: bool, expected: float) -> tuple[float, float, float, bool]:
    seconds = min(60.0, reference.duration / 2)
    start = reference.duration - seconds if ending else 0.0
    signal = _samples(reference.path, start, seconds)
    options, clap = _anchors(signal)
    low = max(0.0, start + expected - 10)
    high = min(other.duration, start + seconds + expected + 10)
    if high <= low:
        return start, start, 0, False
    search = _samples(other.path, low, high - low)
    best = (start, start, 0.0, False)
    for position in dict.fromkeys(options):
        half = RATE // 5 if position == clap else RATE // 2
        length = min(len(signal), half * 2)
        first = min(max(0, position - half), len(signal) - length)
        index, score = correlate(signal[first:first + length], search)
        pair = (start + (first + length / 2) / RATE,
                low + (index + length / 2) / RATE, score, position == clap)
        if score >= 0.72 and position == clap:
            return pair
        if score > best[2]:
            best = pair
    return best


def manual_points(values: list[str]) -> dict[str, tuple[float, float, float, float]]:
    result = {}
    for value in values:
        try:
            name, raw = value.split("=", 1)
            points = tuple(map(float, raw.split(",")))
            if (len(points) != 4 or name not in {"screen", "facecam", "external_audio"}
                    or not all(isfinite(point) and point >= 0 for point in points)
                    or points[2] <= points[0] or points[3] <= points[1]):
                raise ValueError()
            result[name] = points
        except ValueError as exc:
            raise ProjectError("박수 입력은 TRACK=기준시작,트랙시작,기준끝,트랙끝 형식입니다.") from exc
    return result


def align(reference: Media, other: Media, points: tuple | None = None) -> Alignment:
    if points:
        r1, s1, r2, s2 = points
        if r2 > reference.duration or s2 > other.duration:
            raise ProjectError("수동 박수 시각이 원본 길이를 벗어났습니다.")
        first = last = None
        clap = True
    elif reference.audio and other.audio:
        r1, s1, first, c1 = _estimate(reference, other, False, 0.0)
        r2, s2, last, c2 = _estimate(reference, other, True, other.duration - reference.duration)
        clap = c1 or c2
    else:
        r1, s1, r2, s2, first, last, clap = 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, False
    scale = (r2 - r1) / (s2 - s1) if s2 > s1 and r2 > r1 else 0
    return Alignment(
        track=other.role, start_offset_ms=round((r1 - s1) * 1000, 4),
        end_offset_ms=round((r2 - s2) * 1000, 4),
        drift_ratio=round(scale, 12), correlation_start=first, correlation_end=last,
        clap_detected=clap, clock_offset_ms=round((r1 - scale * s1) * 1000, 4),
        reference_anchors_sec=(r1, r2), track_anchors_sec=(s1, s2),
        method="manual" if points else "correlation",
    )


def acceptable(item: Alignment) -> bool:
    return 0.94 <= item.drift_ratio <= 1.06 and (
        item.method == "manual" or min(item.correlation_start or 0, item.correlation_end or 0)
        >= MIN_CORRELATION
    )


def lay_audio(media: Media, alignment: Alignment | None, duration: float, target: Path) -> None:
    filters = ["aresample=48000:async=1:first_pts=0"]
    if alignment:
        # Resample instead of time-stretching so the two observed anchors map to exact samples.
        rate = round(48_000 / alignment.drift_ratio)
        filters.extend([f"asetrate={rate}", "aresample=48000"])
        offset = round(alignment.clock_offset_ms * 48)
        if offset > 0:
            filters.append(f"adelay={offset}S:all=1")
        elif offset < 0:
            filters.append(f"atrim=start_sample={-offset}")
    filters.extend(["asetpts=N/SR/TB", "apad", f"atrim=duration={duration:.9f}"])
    ffmpeg("-i", media.path, "-map", "0:a:0", "-af", ",".join(filters),
           "-ac", 2, "-ar", 48_000, "-c:a", "pcm_s16le", target)


def residuals(reference: Media, alignment: Alignment,
              corrected: Path) -> tuple[float, float] | None:
    if alignment.method == "manual":
        return None
    result = []
    for anchor in alignment.reference_anchors_sec:
        start = max(0, anchor - 0.15)
        low = max(0, start - 0.08)
        a = _samples(reference.path, start, 0.30)
        b = _samples(corrected, low, 0.46)
        index, score = correlate(a, b)
        result.append(round((low + index / RATE - start) * 1000, 3)
                      if score >= MIN_CORRELATION else 999.0)
    return tuple(result)
