"""Cached preview images and audio peaks for the project editor."""

from array import array
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from speedcut.media import ffmpeg
from speedcut.project import data_hash

THUMB_COUNT, THUMB_W, THUMB_H = 12, 120, 68
SAMPLE_RATE = 8000
SAMPLES_PER_PEAK = SAMPLE_RATE // 40
_thumbnail_lock = Lock()


def version(path: Path) -> str:
    info = path.stat()
    return str(info.st_mtime_ns)


def strip(folder: Path, source: Path, duration: float) -> Path:
    key = data_hash([source.name, version(source), THUMB_COUNT, THUMB_W, THUMB_H, "cover"])[:24]
    target = folder / f"strip-{key}.jpg"
    if target.is_file() and not target.is_symlink():
        return target
    with _thumbnail_lock:
        if target.is_file() and not target.is_symlink():
            return target
        with TemporaryDirectory(prefix="strip-", dir=folder) as tmp:
            result = Path(tmp) / "strip.jpg"
            video_filter = (f"fps={THUMB_COUNT/duration:.9f},scale={THUMB_W}:{THUMB_H}:"
                            "force_original_aspect_ratio=increase:force_divisible_by=2,"
                            f"crop={THUMB_W}:{THUMB_H},"
                            f"tpad=stop_mode=clone:stop={THUMB_COUNT},tile={THUMB_COUNT}x1")
            ffmpeg("-protocol_whitelist", "file,pipe", "-threads", "2", "-i", source, "-filter_threads", "1",
                   "-vf", video_filter, "-frames:v", "1", "-threads:v", "1", "-q:v", "4", "-update", "1", result)
            result.replace(target)
    return target


@lru_cache(maxsize=128)
def wave(source: Path, modified_at: str) -> dict:
    pcm = ffmpeg("-protocol_whitelist", "file,pipe", "-threads", "2", "-i", source, "-map", "0:a:0",
                 "-t", "180", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-").stdout
    samples = array("h", pcm)
    peaks = [round(max(abs(value) for value in samples[i:i + SAMPLES_PER_PEAK]) / 32768, 4)
             for i in range(0, len(samples), SAMPLES_PER_PEAK)]
    return {"durationMs": len(samples) * 1000 / SAMPLE_RATE, "peaks": peaks}
