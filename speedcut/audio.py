"""PCM assembly, ducked music and two-pass loudness normalization."""

from array import array
from dataclasses import dataclass
import json
from math import isfinite, log10
from pathlib import Path
import re
import sys
import wave

from speedcut.media import ffmpeg
from speedcut.project import ProjectError
from speedcut.timeline import FrameRange, Span

RATE = 48_000
CHANNELS = 2
SAMPLE_BYTES = 2 * CHANNELS
LEAD = 0.25
TAIL = 0.45
TARGET_LUFS = -11.0
PEAK_LIMIT = -1.0


@dataclass(frozen=True)
class PCM:
    path: Path
    samples: int

    @property
    def duration(self) -> float:
        return self.samples / RATE


def decode(source: Path, target: Path, *, align_start: bool = False, tempo: float = 1.0,
           trim_edges: bool = False) -> PCM:
    filters = ["aresample=async=1:first_pts=0"] if align_start else []
    if trim_edges:
        trim = "silenceremove=start_periods=1:start_duration=0.012:start_threshold=-54dB"
        filters.extend((trim, "areverse", trim, "areverse"))
    if tempo != 1.0:
        filters.append(f"atempo={tempo:.6f}")
    args = ("-af", ",".join(filters)) if filters else ()
    ffmpeg("-i", source, "-map", "0:a:0", *args, "-ac", CHANNELS, "-ar", RATE,
           "-c:a", "pcm_s16le", target)
    with wave.open(str(target)) as stream:
        samples = stream.getnframes()
    if not samples:
        raise ProjectError(f"TTS에 오디오 샘플이 없습니다. {source.name}")
    return PCM(target, samples)


def assemble(scenes: list[tuple[PCM, FrameRange]], target: Path, *, lead_sec: float = LEAD) -> None:
    with wave.open(str(target), "wb") as output:
        output.setparams((CHANNELS, 2, RATE, 0, "NONE", "not compressed"))
        for clip, frames in scenes:
            window = frames.time
            samples = round(window.end * RATE) - round(window.start * RATE)
            lead = round(lead_sec * RATE)
            output.writeframesraw(bytes(lead * SAMPLE_BYTES))
            with wave.open(str(clip.path)) as source:
                while block := source.readframes(RATE):
                    output.writeframesraw(block)
            output.writeframesraw(bytes((samples - lead - clip.samples) * SAMPLE_BYTES))


def duck_bgm(voice: Path, music: Path, bed: Path, duration: float, *, gain_db: float = -24,
             start: float = 0) -> None:
    delay = round(start * 1000)
    ffmpeg(
        "-stream_loop", "-1", "-i", music, "-i", voice,
        "-filter_complex",
        "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
        f"volume={gain_db:.3f}dB,adelay={delay}:all=1[bg];[bg][1:a]sidechaincompress=threshold=0.018:"
        "ratio=8:attack=10:release=280[ducked]",
        "-map", "[ducked]", "-t", f"{duration:.9f}", "-c:a", "pcm_s16le", bed,
    )


def attenuate(source: Path, target: Path, db: float) -> None:
    ffmpeg("-i", source, "-af", f"volume={db:.3f}dB", "-c:a", "pcm_s16le", target)


def mix_bgm(voice: Path, bed: Path, target: Path) -> None:
    ffmpeg(
        "-i", voice, "-i", bed, "-filter_complex",
        "[0:a][1:a]amix=inputs=2:duration=first:normalize=0",
        "-c:a", "pcm_f32le", target,
    )


def signal_power(stream: wave.Wave_read, span: Span) -> tuple[int, int]:
    start = min(max(0, round(RATE * span.start)), stream.getnframes())
    size = max(0, round(RATE * span.end) - start)
    stream.setpos(start)
    total = count = 0
    while size:
        values = array("h", stream.readframes(min(RATE, size)))
        if not values:
            break
        if sys.byteorder != "little":
            values.byteswap()
        total += sum(sample * sample for sample in values)
        count += len(values)
        size -= len(values) // CHANNELS
    return total, count


def bgm_gap(voice: Path, bed: Path, speech: list[Span]) -> tuple[float, float]:
    margins = []
    with wave.open(str(voice)) as vocals, wave.open(str(bed)) as backing:
        for span in speech:
            vocal, vocal_count = signal_power(vocals, span)
            music, music_count = signal_power(backing, span)
            if vocal > 0 and music > 0:
                margins.append((10 * log10((vocal / vocal_count) / (music / music_count)), span.start))
    return min(margins, default=(99.0, 0.0))


def loudness(path: Path, target: float = TARGET_LUFS, ceiling: float = PEAK_LIMIT) -> dict:
    result = ffmpeg(
        "-i", path, "-map", "0:a:0",
        "-af", f"loudnorm=I={target}:TP={ceiling}:LRA=11:print_format=json",
        "-f", "null", "-", log="info",
    )
    logs = result.stderr.decode(errors="replace")
    match = re.search(r'\{\s*"input_i"\s*:.*?\}', logs, re.S)
    if not match:
        raise ProjectError("FFmpeg가 라우드니스 측정 결과를 반환하지 않았습니다.")
    return json.loads(match[0])


def statistics(measurement: dict) -> tuple[float | None, float | None]:
    def stat(name: str) -> float | None:
        value = float(measurement[name])
        return value if isfinite(value) else None

    return stat("input_i"), stat("input_tp")


def master(source: Path, target: Path, measured: dict,
           aim: float, ceiling: float, *, peak_guard: bool = False) -> tuple[float | None, float | None]:
    integrated, peak = statistics(measured)
    base = f"loudnorm=I={aim}:TP={ceiling}:LRA=11"
    if integrated is not None and peak is not None:
        base += (
            f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}:linear=true"
        )
    if peak_guard:
        amplitude = 10 ** (ceiling / 20)
        base += f",aresample=192000,alimiter=limit={amplitude:.6f}:attack=5:release=45:level=0:latency=1"
    ffmpeg("-i", source, "-af", base, "-c:a", "aac", "-b:a", "256k",
           "-ar", RATE, "-ac", CHANNELS, target)
    return statistics(loudness(target))
