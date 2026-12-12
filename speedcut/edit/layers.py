"""Deterministic video layers on chunk-local clocks."""

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from speedcut.edit import media, style
from speedcut.media import VIDEO_CODEC, ffmpeg, probe
from speedcut.motion import renderer
from speedcut.project import Project, ProjectError, data_hash, file_hash

LAYERS = ("blur_masks", "zoom_events", "pip_events", "motion_overlays", "chapters")


def local_events(document: dict, start: float, end: float) -> dict[str, list[dict]]:
    result = defaultdict(list)
    for kind in LAYERS:
        for event in document.get(kind, []):
            begin = event["output_start"]
            finish = event.get("output_end", begin + 3)
            if not event.get("enabled", True) or begin >= end or finish <= start:
                continue
            row = {key: value for key, value in event.items() if key not in {
                "output_start", "output_end", "id", "source_start", "source_end", "evidence", "reason",
                "detected_bbox_norm", "detected_text_masked", "confirmed_by_user", "pii_type",
            }}
            row["start"], row["end"] = round(begin - start, 5), round(finish - start, 5)
            result[kind].append(row)
    for kind in ("blur_masks", "pip_events"):
        rows = result.get(kind, [])
        groups = defaultdict(list)
        for row in rows:
            key = data_hash({name: value for name, value in row.items() if name not in {"start", "end"}})
            spans = groups[key]
            if spans and row["start"] <= spans[-1]["end"] + .0001:
                spans[-1]["end"] = max(spans[-1]["end"], row["end"])
            else:
                spans.append(row)
        if rows:
            result[kind] = sorted((row for group in groups.values() for row in group), key=lambda row: row["start"])
    return dict(result)


def normalize(size: tuple[int, int]) -> str:
    width, height = size
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")


@dataclass
class Graph:
    args: list = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    input_count: int = 0
    labels: int = 0

    def input(self, path: Path, *options, stream: str = "v") -> str:
        label = f"{self.input_count}:{stream}"
        self.input_count += 1
        self.args.extend((*options, "-i", path))
        return label

    def add(self, fragment: str) -> str:
        label = f"edit{self.labels}"
        self.labels += 1
        self.filters.append(f"{fragment}[{label}]")
        return label


def source_video(graph: Graph, source: Path, spans: list[tuple[float, float, int]],
                 size: tuple[int, int], fps: int, *, clock: float = 1) -> str:
    first = spans[0][0]
    steps = [(round((a - first) * fps * clock), n) for a, _, n in spans]
    if first >= 0 and all(a + n <= b for (a, n), (b, _) in zip(steps, steps[1:])):
        selection = "+".join(f"between(n,{start},{start+n-1})" for start,n in steps)
        limit = max(end for _, end, _ in spans) - first + .5
        track = graph.input(source, "-ss", f"{first:.9f}", "-t", f"{limit:.9f}")
        return graph.add(f"[{track}]setpts=(PTS-STARTPTS)*{clock:.10f},fps={fps}:start_time=0,"
                         f"tpad=stop_mode=clone:stop_duration={2/fps:.9f},select='{selection}',"
                         f"{normalize(size)},setpts=N/({fps}*TB)")
    parts = []
    for start, end, count in spans:
        seek = max(0., start)
        delay = max(0., -start * clock)
        track = graph.input(source, "-ss", f"{seek:.9f}", "-t", f"{max(.1, end-seek+.5):.9f}")
        parts.append(graph.add(f"[{track}]setpts=(PTS-STARTPTS)*{clock:.10f},fps={fps}:start_time=0,"
                               f"tpad=start_mode=clone:start_duration={delay:.6f}:stop_mode=clone:stop_duration=2,"
                               f"trim=end_frame={count},{normalize(size)},setpts=PTS-STARTPTS"))
    if len(parts) == 1:
        return parts[0]
    joined = "".join(f"[{part}]" for part in parts)
    return graph.add(f"{joined}concat=n={len(parts)}:v=1:a=0,setpts=N/({fps}*TB)")


def face_track(graph: Graph, project: Project, document: dict, clips: list[dict],
               size: tuple[int, int], fps: int) -> str:
    alignment = document["face_alignment"]
    drift = alignment["drift_ratio"]
    offset = alignment["clock_offset_ms"] / 1000
    spans = [((clip["source_start"] - offset) / drift, (clip["source_end"] - offset) / drift,
              round((clip["output_end"] - clip["output_start"]) * fps)) for clip in clips]
    return source_video(graph, project.asset(document["facecam"]), spans, size, fps, clock=drift)


def _resize_box(box: list[float], native: tuple[int, int], target: tuple[int, int]) -> tuple[int, int, int, int]:
    width, height = target
    factor = min(width / native[0], height / native[1])
    w, h = (size * factor for size in native)
    left, top = (width - w) / 2, (height - h) / 2
    x0, y0, x1, y1 = box
    x, y = int((left + x0 * w) / 2) * 2, int((top + y0 * h) / 2) * 2
    right, bottom = min(width, round((left + x1 * w) / 2) * 2), min(height, round((top + y1 * h) / 2) * 2)
    return x, y, max(2, right - x), max(2, bottom - y)


def _enabled(event: dict, clock: str = "t") -> str:
    return f"gte({clock},{event['start']:.5f})*lt({clock},{event['end']:.5f})"


def _zoom(zoom: list[dict], size: tuple[int, int], fps: int) -> str:
    weights, centers_x, centers_y = [], [], []
    clock = f"(on/{fps})"
    for event in zoom:
        a, b, rise = event["start"], event["end"], event["ease_sec"]
        delta = f"clip(min(({clock}-({a}))/{rise},(({b})-{clock})/{rise}),0,1)"
        smooth = f"(({delta})*({delta})*(3-2*({delta})))"
        weights.append(f"({event['scale']-1:.5f}*{smooth})")
        x, y = event["focus_xy"]
        centers_x.append(f"{x-.5:.5f}*{smooth}")
        centers_y.append(f"{y-.5:.5f}*{smooth}")
    x = f"clip(iw*(0.5+{'+'.join(centers_x)})-iw/(2*zoom),0,iw-iw/zoom)"
    y = f"clip(ih*(0.5+{'+'.join(centers_y)})-ih/(2*zoom),0,ih-ih/zoom)"
    return (f"zoompan=z='1+{'+'.join(weights)}':x='{x}':y='{y}':d=1:"
            f"s={size[0]}x{size[1]}:fps={fps}")


def motion_asset(project: Project, event: dict, size: tuple[int, int], fps: int, scratch: Path, log) -> Path:
    path = project.asset(event["scene_file"])
    body = path.read_text(encoding="utf-8")
    if renderer.placeholder(body):
        raise ProjectError("모션 씬에 견본 문구가 있어 렌더를 중지했습니다.")
    directory = project.work / "motion_renders"
    project.mkdir(directory)
    count = max(1, round((event["end"] - event["start"]) * fps))
    palette = renderer.PALETTES["A"]
    css = renderer.stylesheet(palette, authored=True)
    key = renderer.scene_key(body, data_hash(css), "", size, fps, count)
    target = directory / f"{key[:30]}.mp4"
    if renderer.cached_clip(target, key) is None:
        log(f"MOTION CAPTURE {path.name} · {count}프레임")
        renderer.capture_scene(target, body, css, fps, count, key, canvas=palette.bg,
                               size=size, temporary=scratch, authored=True)
    return target.with_suffix(".mov")


def render(project: Project, source: Path, target: Path, events: dict,
           document: dict, clips: list[dict], size: tuple[int, int], fps: int, frames: int,
           scratch: Path, log, *, draft: bool, spans: list[tuple[float, float, int]],
           pcm: Path | None = None, captions: list[tuple] = ()) -> None:
    width, height = size
    job = Graph()
    graph = job.filters
    index = 0
    if pcm is None:
        base = source_video(job, source, spans, size, fps)
    else:
        start = clips[0]["output_start"]
        track = job.input(pcm, "-ss", f"{start:.9f}", stream="a")
        base = job.add(f"[{track}]aformat=channel_layouts=mono,showwaves=s={width}x{height//2}:"
                       f"r={fps}:mode=cline:colors=0xf5b82e,format=yuv420p,"
                       f"pad={width}:{height}:0:(oh-ih)/2:color=0x15110d,"
                       f"tpad=stop_mode=clone:stop_duration={1/fps:.9f}")

    def apply(filter_: str, extra: str = "") -> None:
        nonlocal index, base
        base = job.add(f"[{base}]{extra}{filter_}")
        index += 1

    if masks := events.get("blur_masks"):
        stream = next(s for s in probe(source)["streams"] if s["codec_type"] == "video")
        native = stream["width"], stream["height"]
        for event in masks:
            x, y, w, h = _resize_box(event["bbox_norm"], native, size)
            blur, untouched = f"blur{index}", f"untouched{index}"
            graph.append(f"[{base}]split[{untouched}][{blur}]")
            graph.append(f"[{blur}]crop={w}:{h}:{x}:{y},gblur=sigma={max(13, height/45):.2f}:steps=2[masked{index}]")
            base = untouched
            apply(f"overlay={x}:{y}:enable='{_enabled(event)}'", f"[masked{index}]")
    if zoom := events.get("zoom_events"):
        apply(_zoom(zoom, size, fps) + ",setsar=1")
    for event in events.get("motion_overlays", []):
        path = motion_asset(project, event, size, fps, scratch, log)
        motion = job.input(path)
        layer = job.add(f"[{motion}]setpts=PTS-STARTPTS+({event['start']})/TB")
        apply(f"drawbox=x=0:y=0:w=iw:h=ih:color=black@{event['dim_background']}:t=fill:"
              f"enable='{_enabled(event)}'")
        apply(f"overlay=0:0:repeatlast=0:enable='{_enabled(event)}'", f"[{layer}]")
    if document.get("facecam") and (pip := events.get("pip_events")):
        visible = [row for row in pip if row["visible"] and row["mode"] == "bottom_left"]
        fullscreen = [row for row in pip if row["visible"] and row["mode"] == "fullscreen_face"]
        overrides = [row for row in pip if row.get("override_by")]
        if visible or fullscreen:
            face = face_track(job, project, document, clips, size if fullscreen else (480, 360), fps)
            if fullscreen:
                graph.append(f"[{face}]split[facefull][facepip]")
                full = "+".join(_enabled(row) for row in fullscreen)
                apply(f"overlay=0:0:enable='gt({full},0)'", "[facefull]")
            small = "facepip" if fullscreen else face
            pip_width = round(width * .25 / 2) * 2
            pip_height = round(pip_width * .75 / 2) * 2
            active = "+".join(_enabled(row) for row in visible) or "0"
            suppress = "+".join(_enabled(row) for row in overrides if row["mode"] != "bottom_left") or "0"
            graph.append(f"[{small}]scale={pip_width}:{pip_height}:force_original_aspect_ratio=increase,"
                         f"crop={pip_width}:{pip_height}[inset]")
            apply(f"overlay={round(width*.025)}:{round(height*.89)-pip_height}:"
                  f"enable='gt({active},0)*not(gt({suppress},0))'", "[inset]")
    preset = document["style"]
    tokens = preset["tokens"]
    for entry in events.get("chapters", []):
        path = scratch / f"chapter-{target.stem}-{index}.png"
        x, y, panel_w, panel_h = round(width*.033), round(height*.042), round(width*.66), round(height*.078)
        panel, border, ink = (tokens[name] for name in ("bg_panel", "border_accent", "text_primary"))
        image = Image.new("RGBA", (panel_w, panel_h))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, panel_w - 1, panel_h - 1), 9, fill=panel + "e6", outline=border, width=2)
        draw.rectangle((0, 8, 4, panel_h - 8), fill=border)
        font_size = max(17, int(height * .037))
        font_path = style.font_path(preset["subtitle_font"])
        caption = entry["title"][:60]
        font = ImageFont.truetype(str(font_path), font_size)
        while font_size > 12 and draw.textlength(caption, font=font) > panel_w - 30:
            font_size -= 1
            font = ImageFont.truetype(str(font_path), font_size)
        draw.text((16, panel_h/2), caption, font=font, fill=ink, anchor="lm")
        image.save(path)
        image_input = job.input(path)
        apply(f"overlay={x}:{y}:enable='{_enabled(entry)}'", f"[{image_input}]")
    for path, x, y, start, end in captions:
        subtitle = job.input(path)
        apply(f"overlay={x}:{y}:enable='{_enabled({'start': start, 'end': end})}'", f"[{subtitle}]")
    codec = media.DRAFT_CODEC if draft else VIDEO_CODEC
    ffmpeg("-filter_complex_threads", "2", *job.args, "-filter_complex", ";".join(graph),
           "-map", f"[{base}]", "-an", "-frames:v", frames, *codec,
           "-g", str(2 * fps), "-keyint_min", str(2 * fps), "-sc_threshold", "0", target, cwd=scratch)
