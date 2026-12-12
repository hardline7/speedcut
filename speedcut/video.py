"""Stitch scene video, burn subtitles and inspect the final stream."""

from fractions import Fraction
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from math import ceil
from pathlib import Path
import os
import re
import shutil

from PIL import Image, ImageDraw, ImageFont

from speedcut.media import ffmpeg, probe, send_frames, VIDEO_CODEC
from speedcut.project import FONTS
from speedcut.subs import Cue
from speedcut.timeline import Span


def concat(clips: list[Path], scratch: Path, target: Path) -> None:
    manifest = scratch / "scenes.ffconcat"
    parts = []
    for index, clip in enumerate(clips):
        name = f"concat-{index}.mp4"
        link = scratch / name
        try:
            os.link(clip, link)
        except OSError:
            shutil.copyfile(clip, link)
        parts.append(f"file {name}\n")
    manifest.write_text("ffconcat version 1.0\n" + "".join(parts), encoding="ascii")
    ffmpeg("-f", "concat", "-safe", "1", "-i", manifest, "-c:v", "copy", target)


def _caption_layout(text: str, size: tuple[int, int], safe: bool = False, scale: float = 1, font_path: Path | None = None):
    width, height = size
    band = height - ceil(height * 0.85)
    canvas = Image.new("RGBA", (width, band))
    draw = ImageDraw.Draw(canvas)
    right_inset = 160 if safe else 0
    point = ((width - right_inset) / 2, band * 0.40)
    bundled = FONTS / "Pretendard-SemiBold.otf"
    fallback = Path("/System/Library/Fonts/AppleSDGothicNeo.ttc")
    path = font_path or (bundled if bundled.is_file() else fallback)
    font_size = max(12, round(min(height * 0.049, width * 0.068) * scale))
    while True:
        font = ImageFont.truetype(str(path), font_size)
        stroke = max(2, round(font_size * 0.083))
        bounds = draw.textbbox(point, text, anchor="mm", font=font, stroke_width=stroke)
        if (bounds[0] >= width * 0.055 and bounds[2] <= width * 0.945 - right_inset
                and bounds[1] >= 0 and bounds[3] <= band - ceil(height * 0.05)) or font_size <= 6:
            return canvas, draw, point, font, stroke, bounds
        font_size -= 1


def caption_fits(text: str, size: tuple[int, int], *, safe: bool = False,
                 font_path: Path | None = None) -> bool:
    *_, bounds = _caption_layout(text, size, safe, font_path=font_path)
    width, height = size
    offset = caption_offset(height, safe)
    if safe:
        return 0 <= bounds[0] < bounds[2] <= width - 160 and offset + bounds[1] >= 220 and offset + bounds[3] <= height - 420
    return (0 <= bounds[0] < bounds[2] <= width and 0 <= bounds[1]
            and offset + bounds[3] <= height - ceil(height * 0.05))


def caption_offset(height: int, safe: bool) -> int:
    return height - 420 - round(height * .095) if safe else ceil(height * .85)


def caption_frame(text: str, width: int, height: int, *, safe: bool = False,
                  highlight: int | None = None, emphasis: str = "#FFBF57", scale: float = 1,
                  font_path: Path | None = None) -> bytes:
    if text:
        image, draw, point, font, stroke, _ = _caption_layout(text, (width, height), safe, scale, font_path)
        draw.text(point, text, anchor="mm", font=font,
                  fill="white", stroke_width=stroke, stroke_fill="black")
        if highlight is not None and (word := list(re.finditer(r"\S+", text)))[highlight:highlight + 1]:
            selected = word[highlight]
            start = point[0] - font.getlength(text) / 2 + font.getlength(text[:selected.start()])
            draw.text((start, point[1]), selected[0], anchor="lm", font=font,
                      fill=emphasis, stroke_width=stroke, stroke_fill="black")
    else:
        image = Image.new("RGBA", (width, height - ceil(height * 0.85)))
    output = BytesIO()
    image.save(output, format="PNG", compress_level=1)
    return output.getvalue()


@lru_cache(maxsize=24)
def caption_font(size: int):
    return ImageFont.truetype(str(FONTS / "Pretendard-SemiBold.otf"), size)


@dataclass(frozen=True)
class GenCaptionLayout:
    size: tuple[int, int]
    portrait: bool

    @property
    def font_px(self) -> int:
        return 68 if self.portrait else 52

    @property
    def band(self) -> tuple[int, int]:
        height = self.size[1]
        return (ceil(height * .62), int(height * .72)) if self.portrait else (ceil(height * .80), int(height * .95))

    @property
    def margin(self) -> int:
        return 160 if self.portrait else ceil(self.size[0] * .055)

    def line_fits(self, line: str, *, pop: bool = False) -> bool:
        font_px = round(self.font_px * (1.18 if pop else 1))
        width = caption_font(font_px).getlength(line) + 2 * self.stroke(font_px)
        return width <= self.size[0] - 2 * self.margin

    @staticmethod
    def stroke(font_px: int) -> int:
        return max(3, round(font_px * .072))

    def placements(self, text: str, scale: float = 1):
        font_px = round(self.font_px * scale)
        font = caption_font(font_px)
        stroke = self.stroke(font_px)
        lines = text.splitlines()
        step = round(font_px * 1.13)
        middle = (self.band[1] - self.band[0]) / 2
        result = [(line, (self.size[0] / 2, middle + (index - (len(lines) - 1) / 2) * step))
                  for index, line in enumerate(lines)]
        return font, stroke, result

    def ink_boxes(self, text: str, scale: float = 1) -> list[tuple[float, ...]]:
        font, stroke, placements = self.placements(text, scale)
        boxes = []
        for line, (x, y) in placements:
            left, top, right, bottom = font.getbbox(line, anchor="mm", stroke_width=stroke)
            boxes.append((x + left, self.band[0] + y + top, x + right, self.band[0] + y + bottom))
        return boxes

    def fits(self, text: str, *, pop: bool = False) -> bool:
        top, bottom = self.band
        boxes = self.ink_boxes(text, 1.18 if pop else 1)
        return 0 < len(boxes) <= 2 and all(
            left >= self.margin and right <= self.size[0] - self.margin and low >= top and high <= bottom
            for left, low, right, high in boxes
        )

    def frame(self, text: str, highlight: tuple[int, int] | None, color: str, scale: float) -> bytes:
        top, bottom = self.band
        image = Image.new("RGBA", (self.size[0], bottom - top))
        draw = ImageDraw.Draw(image)
        font, stroke, placements = self.placements(text, scale)
        cursor = 0
        for line, (x, y) in placements:
            draw.text((x, y), line, anchor="mm", font=font, fill="white", stroke_width=stroke, stroke_fill="#0b0715")
            if highlight and cursor <= highlight[0] < highlight[1] <= cursor + len(line):
                start, end = (index - cursor for index in highlight)
                part_x = x - font.getlength(line) / 2 + font.getlength(line[:start])
                draw.text((part_x, y), line[start:end], anchor="lm", font=font,
                          fill=color, stroke_width=stroke, stroke_fill="#0b0715")
            cursor += len(line) + 1
        output = BytesIO()
        image.save(output, format="PNG", compress_level=1)
        return output.getvalue()


def burn_subtitles(source: Path, target: Path, cues: list[Cue],
                   size: tuple[int, int], fps: int, frames_total: int, *,
                   codec: tuple[str, ...] = VIDEO_CODEC, top: bool = False,
                   safe: bool = False, effects: list[dict] | None = None, emphasis: str = "#FFBF57",
                   gen_layout: GenCaptionLayout | None = None, font_path: Path | None = None) -> None:
    width, height = size

    def frames():
        index = 0
        previous = None
        for frame in range(frames_total):
            now = frame / fps
            while index < len(cues) and now >= cues[index].end:
                index += 1
            cue = cues[index] if index < len(cues) else None
            text = cue.text if cue and cue.start <= now else ""
            highlight, scale = None, 1
            if text and effects:
                effect = effects[index]
                tokens = effect["words"]
                active = next((i for i in range(len(tokens) - 1, -1, -1) if tokens[i]["start"] <= now), None)
                if active is not None and effect["style"] == "word_highlight":
                    highlight = (tuple(tokens[active]["range"]) if gen_layout else active)
                if active is not None and effect["style"] == "pop":
                    text = tokens[active]["w"].strip()
                    highlight = (0, len(text)) if gen_layout else 0
                    scale = 1 + .06 * max(0, 3 - round((now - tokens[active]["start"]) * 30))
            current = (text, highlight, scale)
            if current != previous:
                data = (gen_layout.frame(text, highlight, emphasis, scale) if gen_layout else
                        caption_frame(text, width, height, safe=safe, highlight=highlight, scale=scale,
                                      emphasis=emphasis, font_path=font_path))
                previous = current
            yield data

    offset = gen_layout.band[0] if gen_layout else round(height * 0.025) if top else caption_offset(height, safe)
    send_frames([
        "-i", source, "-f", "image2pipe", "-framerate", fps, "-c:v", "png", "-i", "pipe:0",
        "-filter_complex", f"overlay=0:{offset}:shortest=1",
        "-frames:v", frames_total, "-an", *codec, target,
    ], frames())


def stream_integrity(path: Path, size: tuple[int, int], fps: int,
                     cues: list[Cue], *,
                     expected_frames: int | None = None) -> tuple[bool, dict]:
    streams = probe(path)["streams"]
    video = next((stream for stream in streams if stream["codec_type"] == "video"), {})
    audio = next((stream for stream in streams if stream["codec_type"] == "audio"), {})
    resolution = (video.get("width"), video.get("height"))
    frame_rate = video.get("r_frame_rate", "0/1")
    video_length = float(video.get("duration", "0"))
    audio_length = float(audio.get("duration", "0"))
    length_diff = abs(video_length - audio_length)
    last_cue = max((cue.end for cue in cues), default=0)
    frames = int(video.get("nb_frames", 0))
    frame_count_matches = expected_frames is None or frames == expected_frames
    valid = (
        resolution == size and Fraction(frame_rate) == fps
        and video_length > 0 and audio_length > 0 and length_diff < 0.1
        and last_cue <= video_length + 0.0005 and frame_count_matches
    )
    return valid, {
        "resolution": list(resolution), "fps": frame_rate, "frames": frames, "audio": bool(audio),
        "video_seconds": video_length, "audio_seconds": audio_length,
        "duration_difference": round(length_diff, 6), "last_subtitle_end": last_cue,
    }


def frame_issues(path: Path, scope: Span, allowed: list[Span]) -> list[dict]:
    duration = scope.end - scope.start
    report = ffmpeg(
        "-ss", f"{scope.start:.6f}", "-i", path,
        "-an", "-vf", f"trim=duration={duration:.6f},"
        "freezedetect=n=-63dB:d=2,blackdetect=d=0.5:pix_th=0.035",
        "-f", "null", "-", log="info",
    ).stderr.decode(errors="replace")
    issues = []
    for start, end in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", report):
        issues.append({"type": "black", "timecode": scope.start + float(start),
                       "end": scope.start + float(end)})

    start = None
    for kind, value in re.findall(r"lavfi\.freezedetect\.freeze_(start|end): ([\d.]+)", report):
        instant = scope.start + float(value)
        if kind == "start":
            start = instant
        elif start is not None:
            _check_freeze(issues, Span(start, instant), allowed)
            start = None
    if start is not None:
        _check_freeze(issues, Span(start, scope.end), allowed)
    return issues


def _check_freeze(issues: list[dict], span: Span, allowed: list[Span]) -> None:
    # A detector can begin a few frames before a slow ease-out settles.
    if any(span.start >= item.start - 0.30 and span.end <= item.end + 0.09
           for item in allowed):
        return
    issues.append({"type": "freeze", "timecode": span.start, "end": span.end})
