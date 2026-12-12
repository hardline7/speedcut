"""Render 15–30 second GOP-aligned draft chunks from the virtual EDL."""

from collections import defaultdict
import json
from io import BytesIO
from pathlib import Path

from PIL import Image

from speedcut import video
from speedcut.edit import cuts, layers, media, style
from speedcut.media import ffmpeg
from speedcut.project import Project, ProjectError, atomic_text, data_hash, file_hash, json_text
from speedcut.subs import Cue, timecode
from speedcut.timeline import Span

DRAFT = "rough_cut.mp4"


def draft_size(size: tuple[int, int]) -> tuple[int, int]:
    ratio = min(1, 1280 / max(size), 720 / min(size))
    return tuple(max(2, round(side * ratio / 2) * 2) for side in size)


def group_clips(document: dict) -> dict[str, list[dict]]:
    chunks = defaultdict(list)
    for clip in document["clips"]:
        chunks[clip["chunk_id"]].append(clip)
    return dict(chunks)


def chunk_outputs(project: Project, document: dict, *, draft: bool = True) -> list[Path]:
    directory = project.work / ("chunks" if draft else "final_chunks")
    project.mkdir(directory)
    return [directory / f"{name}{suffix}" for name in group_clips(document)
            for suffix in (".mp4", ".json")]


def render_chunks(project: Project, document: dict, cues: list[Cue], source: Path,
                  has_video: bool, pcm: Path, size: tuple[int, int], fps: int,
                  scratch: Path, log, *, draft: bool = True) -> list[Path]:
    buffers = project.work / ("chunks" if draft else "final_chunks")
    project.mkdir(buffers)
    keys = {}
    if document.get("facecam"):
        keys[document["facecam"]] = file_hash(project.asset(document["facecam"]))
    composition_style = document["style"]
    font = style.font_path(composition_style["subtitle_font"])
    key_font = file_hash(font)
    result = []
    for name, clips in group_clips(document).items():
        selected = project.asset(clips[0]["source"])
        if any(clip["source"] != clips[0]["source"] for clip in clips):
            raise ProjectError("한 청크에 서로 다른 메인 소스가 있습니다.")
        visual_source = selected != source or has_video
        selected_key = keys.get(clips[0]["source"])
        if selected_key is None:
            selected_key = keys[clips[0]["source"]] = file_hash(selected)
        start, end = clips[0]["output_start"], clips[-1]["output_end"]
        frames = round((end - start) * fps)
        relative = [
            Cue(cue.text, max(0, cue.start - start), min(end, cue.end) - start,
                min(end, cue.speech_end) - start)
            for cue in cues if Span(cue.start, cue.end).intersects(Span(start, end))
        ]
        spans = [(round(row["source_start"] * fps), round(row["source_end"] * fps)) for row in clips]
        events = layers.local_events(document, start, end)
        face_key = (keys.get(document.get("facecam")), document.get("face_alignment")) if "pip_events" in events else None
        base_key = data_hash([5, selected_key, None if visual_source else file_hash(pcm), spans, size, fps,
                              draft, events, face_key, composition_style["tokens"], key_font])
        key = data_hash([3, base_key, [(cue.text, round(cue.start, 5), round(cue.end, 5)) for cue in relative]])
        path = buffers / f"{name}.mp4"
        marker = path.with_suffix(".json")
        if _matches(path, marker, key):
            log(f"CHUNK HIT {name}")
        else:
            log(f"CHUNK RENDER {name} · {frames}프레임 · 단일 인코딩")
            rendered = scratch / f"{name}-burned.mp4"
            layers.render(project, selected, rendered, events, document, clips, size, fps,
                          frames, scratch, log, draft=draft,
                          spans=[(a/fps, b/fps, b-a) for a,b in spans],
                          pcm=None if visual_source else pcm,
                          captions=_caption_stills(relative, size, font, scratch, name))
            rendered.replace(path)
            atomic_text(marker, json_text({"input_hash": key, "sha256": file_hash(path), "frames": frames,
                                           "source_spans": spans, "output_start": start, "output_end": end}))
        result.append(path)
    return result


def _caption_stills(cues: list[Cue], size: tuple[int, int], font: Path, scratch: Path, name: str) -> list[tuple]:
    width, height = size
    captions = []
    for index, cue in enumerate(cues, 1):
        data = video.caption_frame(cue.text, width, height, font_path=font)
        with Image.open(BytesIO(data)) as frame:
            box = frame.getbbox()
            if not box:
                continue
            x, y, right, bottom = box
            left, top = x // 2 * 2, y // 2 * 2
            path = scratch / f"edit-caption-{name}-{index}.png"
            frame.crop((left, top, right, bottom)).save(path)
        captions.append((path, left, video.caption_offset(height, False) + top, cue.start, cue.end))
    return captions


def _matches(path: Path, marker: Path, key: str) -> bool:
    try:
        fields = json.loads(marker.read_text(encoding="utf-8"))
        return fields["input_hash"] == key and fields["sha256"] == file_hash(path)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _waveform(pcm: Path, target: Path, start: float, end: float,
              size: tuple[int, int], fps: int, frames: int) -> None:
    width, height = size
    filters = (
        f"aformat=channel_layouts=mono,showwaves=s={width}x{height // 2}:"
        f"r={fps}:mode=cline:colors=0xf5b82e,format=yuv420p,"
        f"pad={width}:{height}:0:(oh-ih)/2:color=0x15110d,"
        f"tpad=stop_mode=clone:stop_duration={1 / fps:.8f}"
    )
    ffmpeg("-ss", f"{start:.9f}", "-i", pcm, "-filter_complex", filters,
           "-an", "-frames:v", frames, *media.DRAFT_CODEC, target)


def recovery_clip(source: Path, has_video: bool, wav: Path, plan: cuts.Plan,
                  track: cuts.EditTimeline, size: tuple[int, int], scratch: Path) -> Path:
    target = scratch / "cut_review_clip.mp4"
    if not track.removed:
        # Empty but valid container when there are no removed intervals.
        if has_video:
            ffmpeg("-i", source, "-map", "0:V:0", "-an", "-t", "0", "-c:v", "copy", target)
        else:
            ffmpeg("-i", wav, "-map", "0:a:0", "-t", "0", "-c:a", "aac", target)
        return target
    clean, marked = scratch / "removed.mp4", scratch / "removed-marked.mp4"
    sound, encoded = scratch / "removed.wav", scratch / "removed.m4a"
    media.splice_pcm(wav, sound, [part.frames for part in track.removed])
    if has_video:
        media.extract_video(source, clean, track, size, removed=True, draft=True)
    else:
        _waveform(sound, clean, 0, track.saved / track.fps, size, track.fps, track.saved)
    labels = []
    position = 0
    by_id = {item.id: item for item in plan.cuts}
    for part in track.removed:
        ids = " / ".join(f"#{cut_id:02d}" for cut_id in part.ids)
        reason = by_id[part.ids[0]].reason.splitlines()[0]
        start, end = position / track.fps, (position + part.frames.count) / track.fps
        label = f"[{ids} {timecode(part.frames.time.start, '.')[3:8]} | {reason}]"
        labels.append(Cue(label[:80], start, end, end))
        position += part.frames.count
    video.burn_subtitles(clean, marked, labels, size, track.fps, track.saved,
                         codec=media.DRAFT_CODEC, top=True)
    ffmpeg("-i", sound, "-c:a", "aac", "-b:a", "160k", encoded)
    media.mux(marked, encoded, target)
    return target
