"""Deterministic effects and speech-relative audio mixing for storyboard beats."""
from dataclasses import dataclass
from functools import lru_cache
from math import log10
from pathlib import Path
import wave

import numpy as np

from speedcut import audio
from speedcut.gen.assets import library_root
from speedcut.media import ffmpeg
from speedcut.project import ROOT, SFX, ProjectError, file_hash
from speedcut.qa import Measurement

DEFAULT_PACK = ROOT / "assets" / "sfx"
KINDS = {"whoosh": .19, "pop": .09, "click": .075, "hit": .24}


@dataclass(frozen=True)
class Effect:
    kind: str
    at: float
    gain_db: float
    path: Path
    sha256: str


def write_pcm(path: Path, signal: np.ndarray) -> None:
    pcm = np.clip(signal * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, audio.RATE, 0, "NONE", "not compressed"))
        output.writeframes(pcm.tobytes())


def synth(kind: str) -> np.ndarray:
    time = np.arange(round(KINDS[kind] * audio.RATE)) / audio.RATE
    end = KINDS[kind]
    noise = np.random.default_rng(151).normal(0, .25, time.size)
    if kind == "whoosh":
        wavelet = np.sin(2 * np.pi * (420 * time + 760 * time ** 2)) * .25 + noise * .45
    elif kind == "pop":
        wavelet = np.sin(2 * np.pi * (640 * time - 2000 * time ** 2)) * np.exp(-38 * time)
    elif kind == "click":
        wavelet = np.sin(2 * np.pi * 1205 * time) * np.exp(-70 * time) + noise * np.exp(-130 * time)
    else:
        wavelet = (.85 * np.sin(2 * np.pi * (105 * time - 90 * time ** 2)) + noise * .50) * np.exp(-15 * time)
    envelope = np.minimum(time / .009, 1.0) * np.minimum((end - time) / .025, 1.0)
    return np.column_stack([wavelet * envelope, wavelet * envelope]) * .66


def synth_bed(path: Path, seconds: float = 16) -> None:
    time = np.arange(round(seconds * audio.RATE), dtype=np.float64) / audio.RATE
    signal = np.zeros_like(time)
    chords = [(130.81, 155.56, 196.00), (110, 130.81, 164.81), (98, 123.47, 146.83), (116.54, 146.83, 174.61)]
    for index in range(len(chords)):
        lo, hi = index * seconds / len(chords), (index + 1) * seconds / len(chords)
        take = (time >= lo) & (time < hi)
        instant = time[take] - lo
        smooth = np.square(np.sin(np.pi * instant / (hi - lo)))
        signal[take] = smooth * sum(np.sin(2 * np.pi * pitch * instant) * .12 for pitch in chords[index])
    rhythm = np.exp(-10 * (time % .5)) * (.07 * np.sin(2 * np.pi * 72 * time))
    signal += rhythm * np.sin(np.pi * time / seconds) ** 2
    path.parent.mkdir(parents=True, exist_ok=True)
    write_pcm(path, np.column_stack([signal, signal * .96]))


def effects(spec: str | list[SFX], beats: list[dict], duration: float) -> list[Effect]:
    if spec == "off":
        return []
    lookup = {"number": "pop", "kinetic": "pop", "rank": "pop", "checklist": "click", "hook": "hit"}
    if spec == "auto":
        placements = [(lookup.get(beat["template"], "whoosh"), beat["start"], -18.0) for beat in beats]
    else:
        placements = [(item.kind, item.at, item.gain_db) for item in spec]
    library = library_root() / "sfx"
    sources = {}
    for kind, _, _ in placements:
        if kind in sources:
            continue
        local = library / f"{kind}.wav"
        path = local if local.is_file() and not local.is_symlink() and local.resolve().is_relative_to(library_root().resolve()) else DEFAULT_PACK / f"{kind}.wav"
        sources[kind] = path, file_hash(path)
    result = []
    for kind, at, gain in placements:
        if at >= duration:
            raise ProjectError(f"SFX가 영상 길이 밖에 있습니다. {kind} · {at:.3f}s")
        path, digest = sources[kind]
        result.append(Effect(kind, at, gain, path, digest))
    return result


def _decode(path: Path) -> np.ndarray:
    result = ffmpeg("-i", path, "-map", "0:a:0", "-ar", audio.RATE, "-ac", 2, "-f", "f32le", "pipe:1")
    return np.frombuffer(result.stdout, dtype="<f4").reshape((-1, 2))


def mix(base: Path, voice: Path, effects: list[Effect], scratch: Path) -> tuple[Path, Measurement]:
    vocals = _decode(voice)
    overlay = np.zeros_like(vocals)
    clips = {item.path: _decode(item.path) for item in {row.path: row for row in effects}.values()}
    for item in effects:
        start = round(item.at * audio.RATE)
        clip = clips[item.path][:len(overlay) - start]
        overlay[start:start + len(clip)] += clip * (10 ** (item.gain_db / 20))
    active = np.abs(vocals) > .004
    rms = float(np.sqrt(np.square(vocals[active]).mean())) if active.any() else 0
    peak = float(np.abs(overlay).max(initial=0))
    if rms <= 0 or peak <= 0:
        return base, Measurement(None, detail="음성 또는 효과음이 없습니다.")
    original = 20 * log10(peak / rms)
    if original > -6.1:
        overlay *= 10 ** ((-6.1 - original) / 20)
    measured = 20 * log10(float(np.abs(overlay).max()) / rms)
    output = scratch / "effects.wav"
    write_pcm(output, overlay)
    mixed = scratch / "effects-mix.wav"
    audio.mix_bgm(base, output, mixed)
    return mixed, Measurement(measured <= -6, {
        "peak_vs_voice_rms_db": round(measured, 3), "before_limiter_db": round(original, 3),
        "events": len(effects),
    }, "효과음 합산 피크를 발화 RMS 기준으로 제한했습니다.")
