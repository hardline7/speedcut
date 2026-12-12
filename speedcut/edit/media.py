"""Single-source editing operations on ordered frame spans."""

from array import array
from dataclasses import dataclass
from math import log10
from pathlib import Path
import re
import sys
import wave

from speedcut import audio
from speedcut.edit.cuts import EditTimeline
from speedcut.media import VIDEO_CODEC, ffmpeg, probe
from speedcut.project import ProjectError
from speedcut.stt import Word
from speedcut.timeline import FrameRange, Span

FADE = 0.020
DRAFT_CODEC = ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
               "-pix_fmt", "yuv420p", "-threads:v", "4")


def source_duration(source: Path) -> float:
    payload = probe(source)
    streams = payload["streams"]
    visual = next((stream for stream in streams
                   if stream["codec_type"] == "video"
                   and not stream.get("disposition", {}).get("attached_pic")), None)
    if not visual or not any(stream["codec_type"] == "audio" for stream in streams):
        raise ProjectError("원본 영상에 영상과 음성 스트림이 모두 필요합니다.")
    durations = [visual.get("duration"), payload["format"].get("duration")]
    duration = next((float(value) for value in durations if value not in {None, "N/A", ""}), 0)
    if duration <= 0:
        raise ProjectError("원본 영상 길이를 확인할 수 없습니다.")
    return duration


@dataclass(frozen=True)
class Silence:
    reference_db: float
    threshold_db: float
    spans: list[Span]


def detect_silence(path: Path, words: list[Word], duration: float) -> Silence:
    with wave.open(str(path)) as voice:
        power = count = 0
        for word in words:
            signal, samples = audio.signal_power(voice, Span(word.start, word.end))
            power += signal
            count += samples
    reference = 10 * log10(power / count / 32768 ** 2) if power and count else -90.0
    threshold = reference - 10
    report = ffmpeg(
        "-i", path, "-af", f"silencedetect=noise={threshold:.6f}dB:d=0.07",
        "-f", "null", "-", log="info",
    ).stderr.decode(errors="replace")
    spans = []
    start = None
    for kind, raw in re.findall(r"silence_(start|end):\s*(-?[\d.]+)", report):
        instant = min(duration, max(0, float(raw)))
        if kind == "start":
            start = instant
        elif start is not None:
            spans.append(Span(start, instant))
            start = None
    if start is not None:
        spans.append(Span(start, duration))
    return Silence(reference, threshold, spans)


def refine_word_edges(words: list[Word], quiet: list[Span]) -> list[Word]:
    """Trim silence that the recognizer attached to a neighboring word."""
    result = []
    first = 0
    for word in words:
        start, end = word.start, word.end
        while first < len(quiet) and quiet[first].end < start - 0.012:
            first += 1
        index = first
        while index < len(quiet) and quiet[index].start <= word.end + 0.012:
            span = quiet[index]
            if span.duration >= 0.12:
                if span.start - 0.012 <= start < span.end - 0.04 and span.end <= end - 0.06:
                    start = span.end
                if span.start + 0.04 < end <= span.end + 0.012 and span.start >= start + 0.06:
                    end = span.start
            index += 1
        result.append(Word(word.w, start, end, word.prob))
    return result


def extract_video(source: Path, output: Path, track: EditTimeline, size: tuple[int, int],
                  *, removed: bool = False, draft: bool = False) -> None:
    width, height = size
    fps = track.fps
    selection = "+".join(
        f"between(n,{item.frames.start},{item.frames.end - 1})" for item in track.removed
    ) or "0"
    expression = f"gt({selection},0)" if removed else f"not({selection})"
    chain = (
        f"fps={fps}:start_time=0,scale={width}:{height}:force_original_aspect_ratio=decrease:"
        f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        f"setsar=1,tpad=stop_mode=clone:stop_duration={1 / fps:.9f},"
        f"trim=end_frame={track.total_frames},select='{expression}',setpts=N/({fps}*TB)"
    )
    expected = track.saved if removed else track.output_frames
    ffmpeg("-i", source, "-map", "0:V:0", "-an", "-vf", chain, "-frames:v", expected,
           *(DRAFT_CODEC if draft else VIDEO_CODEC), output)


def splice_pcm(source: Path, target: Path, frames: list[FrameRange]) -> list[int]:
    """Lay exact frame intervals with a centered, length-preserving crossfade at each join."""
    ranges = []
    position = 0
    joins = []
    for index, part in enumerate(frames):
        start = round(part.time.start * audio.RATE)
        end = round((position + part.count) * audio.RATE / part.fps)
        count = end - round(position * audio.RATE / part.fps)
        ranges.append((start, count))
        if index + 1 < len(frames):
            joins.append(end)
        position += part.count

    with wave.open(str(source)) as reader, wave.open(str(target), "wb") as writer:
        writer.setparams((audio.CHANNELS, 2, audio.RATE, 0, "NONE", "not compressed"))
        head = b""
        half = round(FADE * audio.RATE / 2)
        for index, (start, length) in enumerate(ranges):
            tail = following = b""
            if index + 1 < len(ranges):
                next_start, next_length = ranges[index + 1]
                window = min(half, length // 2, next_length // 2,
                             max(0, next_start - start - length))
                if window:
                    tail, following = _crossfade(reader, start + length, next_start, window)
            prefix, suffix = len(head) // audio.SAMPLE_BYTES, len(tail) // audio.SAMPLE_BYTES
            writer.writeframesraw(head)
            for cursor in range(prefix, length - suffix, audio.RATE):
                size = min(audio.RATE, length - suffix - cursor)
                writer.writeframesraw(_read_samples(reader, start + cursor, size))
            writer.writeframesraw(tail)
            head = following
    return joins


def _read_samples(reader: wave.Wave_read, start: int, count: int) -> bytes:
    reader.setpos(min(start, reader.getnframes()))
    return reader.readframes(count).ljust(count * audio.SAMPLE_BYTES, b"\0")


def _crossfade(reader: wave.Wave_read, outgoing_end: int, incoming_start: int,
               half: int) -> tuple[bytes, bytes]:
    count = half * 2
    outgoing = array("h", _read_samples(reader, outgoing_end - half, count))
    incoming = array("h", _read_samples(reader, incoming_start - half, count))
    if sys.byteorder != "little":
        outgoing.byteswap()
        incoming.byteswap()
    for frame in range(count):
        weight = frame / (count - 1)
        for channel in range(audio.CHANNELS):
            index = frame * audio.CHANNELS + channel
            outgoing[index] = round(outgoing[index] * (1 - weight) + incoming[index] * weight)
    if sys.byteorder != "little":
        outgoing.byteswap()
    mixed = outgoing.tobytes()
    split = half * audio.SAMPLE_BYTES
    return mixed[:split], mixed[split:]


def fade_issues(path: Path, joins: list[int]) -> list[dict]:
    issues = []
    window = round(FADE * audio.RATE / 2)
    with wave.open(str(path)) as edited:
        for join in joins:
            start = max(0, join - window)
            edited.setpos(start)
            samples = array("h", edited.readframes(2 * window))
            if sys.byteorder != "little":
                samples.byteswap()
            local = join - start - 1
            steps = []
            for index in range(len(samples) // audio.CHANNELS - 1):
                first = index * audio.CHANNELS
                steps.append(max(abs(samples[first + channel] - samples[first + audio.CHANNELS + channel])
                                 for channel in range(audio.CHANNELS)))
            if not 0 <= local < len(steps):
                issues.append({"timecode": join / audio.RATE, "reason": "접합 샘플 누락"})
                continue
            reference = max(steps[:local] + steps[local + 1:], default=0)
            if steps[local] > reference * 1.75 + 256:
                issues.append({"timecode": join / audio.RATE, "step": steps[local]})
    return issues


def mux(video: Path, sound: Path, output: Path) -> None:
    ffmpeg("-i", video, "-i", sound, "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart", output)
