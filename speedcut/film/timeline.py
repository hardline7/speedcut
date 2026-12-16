"""The editable timeline for source-based Shorts. Time is stored in video frames."""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import json
import re
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from zipfile import ZIP_STORED, ZipFile

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from speedcut import agents
from speedcut.film import bgm, footage, ranking
from speedcut.film.ranking import Plan as RankingPlan
from speedcut.media import ffmpeg
from speedcut.project import Project, ProjectError, atomic_text, data_hash, file_hash, json_text
from speedcut.subs import timecode

FPS = footage.FPS
LIMIT = footage.MAX_SHORT_SECONDS * FPS
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,50}$")]
Frame = Annotated[int, Field(ge=0, le=7200 * FPS, strict=True)]


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Clip(Row):
    id: Key
    asset: Key
    start: Frame
    end: Frame


class Caption(Row):
    id: Key
    start: Frame
    end: Frame
    text: str = Field(min_length=1, max_length=120)


class Bed(Row):
    enabled: bool = False
    start: Frame = 0
    end: Frame = 0
    volume: int = Field(default=25, ge=0, le=100, strict=True)


class Edit(Row):
    clips: list[Clip] = Field(min_length=1, max_length=LIMIT // 3)
    captions: list[Caption] = Field(default_factory=list, max_length=LIMIT // footage.GAP)
    music: Bed = Field(default_factory=Bed)
    narration_muted: bool = False
    ranking: RankingPlan | None = Field(default=None, exclude_if=lambda value: value is None)


def eligible(state) -> bool:
    brief = state.model_extra.get("film_brief") or {}
    return brief.get("presentation") == "footage" and (
        bool(state.model_extra.get("film_script_clips")) or brief.get("duration_mode") == "source" or
        any(row.get("linked_source") for row in state.model_extra.get("film_clips", []))
    )


def directory(project: Project) -> Path:
    return project.work / "timeline"


def duration(edit: Edit) -> int:
    return sum(row.end - row.start for row in edit.clips)


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def assets(state) -> dict:
    if clips := state.model_extra.get("film_script_clips"):
        return {row["id"]: row for row in clips}
    choices = state.model_extra.get("film_clip_choices")
    return {row["id"]: row for row in state.model_extra.get("film_clips", [])
            if choices is None or row["id"] in choices}


def checked(edit: Edit, catalog: dict, has_music: bool) -> Edit:
    if len({row.id for row in edit.clips}) != len(edit.clips) or len({row.id for row in edit.captions}) != len(edit.captions):
        raise ProjectError("타임라인 항목의 ID가 중복되었습니다.")
    for row in edit.clips:
        clip = catalog.get(row.asset)
        if not clip or row.end > round(clip["duration"] * FPS) or row.end - row.start < 3:
            raise ProjectError("클립의 시작과 끝을 원본 범위 안에서 0.1초 이상으로 지정해 주세요.")
    end = duration(edit)
    if not 9 <= end <= LIMIT:
        raise ProjectError("최종 영상은 0.3초 이상, 180초 이하여야 합니다.")
    captions = sorted(edit.captions, key=lambda row: (row.start, row.end))
    previous = 0
    for row in captions:
        if row.start < previous or row.end > end or row.end <= row.start or not row.text.strip():
            raise ProjectError("자막은 영상 범위 안에서 서로 겹치지 않게 지정해 주세요.")
        previous = row.end
    if edit.music.enabled and (not has_music or not edit.music.start < edit.music.end <= end):
        raise ProjectError("BGM 파일과 사용할 구간을 확인해 주세요.")
    if edit.ranking:
        ranking.checked(edit.ranking, edit.clips, catalog)
        if captions:
            raise ProjectError("순위 쇼츠의 자막은 클립별 선정 이유에서 만듭니다.")
    return edit.model_copy(update={"captions": captions})


def base_revision(state) -> str:
    hashes = [getattr(state.steps.get(key), "input_hash", "") for key in ("film_research", "film_script", "film_voice")]
    brief = state.model_extra.get("film_brief") or {}
    return data_hash([hashes, assets(state), brief.get("audio_mode"), brief.get("channel_label")])


def cues(edit: Edit) -> list[dict]:
    return [{"start_frame": row.start, "end_frame": row.end, "caption": row.text, "id": row.id} for row in edit.captions]


def narrator_cues(voice: dict, script: dict, frames: int) -> list[dict]:
    if "cues" in voice:
        return voice["cues"]
    if not voice.get("durations"):
        return []
    try:
        return footage.narration_cues(script, voice, frames)
    except ProjectError:
        return []


def music_asset(project: Project, path: Path) -> str:
    """Copy a probed audio asset to a fixed-format name. A draft only references this copy."""
    if path.suffix.lower() not in bgm.SUFFIXES:
        raise ProjectError("MP3, WAV, M4A, AAC, OGG 또는 FLAC 파일을 골라 주세요.")
    folder = directory(project)
    project.mkdir(folder)
    name = f"{file_hash(path)[:24]}.m4a"
    output = folder / name
    if not output.is_file():
        with TemporaryDirectory(prefix="music-", dir=folder) as tmp:
            part = Path(tmp) / "music.m4a"
            ffmpeg("-protocol_whitelist", "file,pipe", "-i", path, "-map", "0:a:0", "-t", LIMIT / FPS,
                   "-c:a", "aac", "-b:a", "192k", part)
            part.replace(output)
    return name


def bed_path(project: Project, name: str | None) -> Path | None:
    if not name or not re.fullmatch(r"[a-f0-9]{24}\.m4a", name):
        return None
    path = directory(project) / name
    return path if path.is_file() and not path.is_symlink() else None


def prepare(project: Project, state, *, track: Path | None = None, discover_legacy_track: bool = True,
            generated: bool = False) -> dict:
    """Seed once per set of input checkpoints. Call with the project lock held."""
    if not eligible(state) or not all(getattr(state.steps.get(key), "status", None) == "DONE"
                                      for key in ("film_script", "film_voice")):
        raise ProjectError("원본 클립과 대본·음성 준비가 끝난 뒤 수동 편집할 수 있습니다.")
    folder = directory(project)
    path = folder / "draft.json"
    base = base_revision(state)
    if path.is_file() and (saved := read(path))["base"] == base:
        return saved
    catalog = assets(state)
    footage.source_timeline(list(catalog.values()))
    plan = read(project.work / "film_script.json")
    voice = read(project.work / "film_voice.json")
    clips = [Clip(id=row["id"], asset=row["id"], start=round(row["start"] * FPS), end=round(row["end"] * FPS))
             for row in catalog.values()]
    rank_plan = RankingPlan.model_validate(plan["ranking"]) if brief_ranking(state) else None
    if rank_plan:
        clips = ranking.default_order(clips, rank_plan)
    frames = sum(row.end - row.start for row in clips)
    captions = [] if rank_plan else [
        Caption(id=f"s{row['id']}", start=row["start_frame"], end=row["end_frame"], text=row["caption"])
        for row in narrator_cues(voice, plan, frames) if row.get("caption", "").strip() and row["end_frame"] <= frames
    ]
    if track is None and discover_legacy_track:
        chosen = state.model_extra.get("film_bgm") or {}
        name = chosen.get("track")
        if name and Path(name).is_file():
            track = Path(name)
            generated = bool(chosen.get("generated"))
    bed = music_asset(project, track) if track else None
    edit = checked(Edit(clips=clips, captions=captions, ranking=rank_plan,
                       music=Bed(enabled=bool(bed), end=frames, volume=20 if rank_plan else 25)), catalog, bool(bed))
    draft = {"base": base, "edit": edit.model_dump(), "bed": bed, "bed_label": track.stem if track else None,
             "bed_generated": generated}
    project.mkdir(folder)
    atomic_text(path, json_text(draft))
    return draft


def revision(draft: dict) -> str:
    return data_hash(draft)


def require_revision(draft: dict, expected: str) -> None:
    if revision(draft) != expected:
        raise ProjectError("다른 곳에서 타임라인을 변경했습니다. 편집기를 다시 열어 주세요.")


def save(project: Project, state, draft: dict, edit: Edit, *, audio_upload: Path | None = None,
         audio_label: str | None = None) -> dict:
    if bool(edit.ranking) != brief_ranking(state):
        raise ProjectError("프로젝트의 제작 방식이 타임라인과 다릅니다.")
    if audio_upload:
        draft = {**draft, "bed": music_asset(project, audio_upload), "bed_label": audio_label,
                 "bed_generated": False}
        edit = edit.model_copy(update={"music": Bed(enabled=True, end=duration(edit), volume=edit.music.volume)})
    edit = checked(edit, assets(state), bool(bed_path(project, draft["bed"])))
    draft = {**draft, "edit": edit.model_dump()}
    atomic_text(directory(project) / "draft.json", json_text(draft))
    return draft


def brief_ranking(state) -> bool:
    return bool((state.model_extra.get("film_brief") or {}).get("ranking"))


def suggest(project: Project, state, draft: dict, model: Literal["claude", "codex"], request: str,
            selected: str | None, position: int) -> dict:
    edit = Edit.model_validate(draft["edit"])
    context = {"fps": FPS, "playhead_frame": position, "selected_id": selected, "request": request,
               "assets": {key: {"name": row["name"], "max_frame": round(row["duration"] * FPS)}
                          for key, row in assets(state).items()},
               "music_available": bool(bed_path(project, draft["bed"])),
               "narration_available": state.model_extra.get("film_brief", {}).get("audio_mode", "narration") == "narration",
               "timeline": edit.model_dump()}
    prompt = (
        "한국어 동영상 편집 요청을 타임라인 변경안으로 바꿉니다. 외부 파일과 명령은 쓰지 않습니다. "
        "모든 시간은 초가 아니라 30fps 정수 프레임입니다. 사용자가 지정한 항목과 재생 위치를 먼저 고려하세요. "
        "clips는 목록 순서대로 끊김 없이 재생합니다. 시작과 끝은 원본의 위치입니다. "
        "captions와 music의 시작과 끝은 완성 타임라인에서의 위치입니다. "
        "자막은 겹치지 않고 영상 밖으로 나갈 수 없습니다. music은 이미 준비된 음원이 있을 때만 켤 수 있습니다. "
        "내레이션 전체를 끄거나 켜라는 요청은 narration_available일 때 narration_muted를 각각 true, false로 반환하세요. "
        "이때 자막과 음악은 그대로 두세요. "
        "파일 추가, 새 음성 합성, 효과는 이 편집기에서 지원하지 않습니다. 적용할 수 없으면 edit를 빈 객체로 두고 이유를 쓰세요. "
        "손대지 않은 트랙은 edit에서 생략하세요. 바꾸는 트랙은 기존 행 형식 그대로 전체 값을 반환하고 유지되는 ID는 그대로 쓰세요. "
        'JSON 객체만 답하세요. 예를 들어 내레이션 음소거는 {"summary":"내레이션 음소거","edit":{"narration_muted":true}}입니다.\n\n'
        + json.dumps(context, ensure_ascii=False)
    )
    answer = agents.parse_json(agents.ask(model, prompt, timeout=80))
    patch = answer.get("edit")
    if not isinstance(patch, dict) or set(patch) - {"clips", "captions", "music", "narration_muted"}:
        raise ProjectError("AI가 편집 가능한 타임라인 변경을 돌려주지 못했습니다.")
    summary = str(answer.get("summary") or "").strip()[:300]
    try:
        revised = checked(Edit.model_validate({**edit.model_dump(), **patch}), assets(state),
                          bool(bed_path(project, draft["bed"])))
    except ValidationError as error:
        raise ProjectError("AI의 편집안에 잘못된 구간 또는 항목이 있습니다. 요청을 더 구체적으로 적어 주세요.") from error
    return {"revision": revision(draft), "summary": summary, "edit": revised.model_dump()}


def mix_bed(video: Path, track: Path, target: Path, bed: Bed, length: int, *, base_audio: bool) -> None:
    start = bed.start / FPS
    span = (bed.end - bed.start) / FPS
    fade = min(.25, span / 3)
    graph = (f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration={span:.6f},asetpts=PTS-STARTPTS,"
             f"volume={bed.volume / 100:.2f},afade=t=in:d={fade:.6f},afade=t=out:st={span-fade:.6f}:d={fade:.6f},"
             f"adelay={round(start*48000)}S:all=1,apad,atrim=duration={length / FPS:.6f}[music]")
    if base_audio:
        graph += ";[0:a][music]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.97:level=0[out]"
    ffmpeg("-i", video, "-stream_loop", "-1", "-i", track, "-filter_complex", graph, "-map", "0:v",
           "-map", "[out]" if base_audio else "[music]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", target)


def render(project: Project, state, draft: dict, plan: dict, voice: dict, layout: dict, *, log) -> tuple[dict, dict]:
    catalog = assets(state)
    bed = bed_path(project, draft["bed"])
    edit = checked(Edit.model_validate(draft["edit"]), catalog, bool(bed))
    frames = duration(edit)
    brief = state.model_extra["film_brief"]
    mode = brief.get("audio_mode", "narration")
    sounds = []
    voice_folder = None
    if mode == "narration" and not edit.narration_muted:
        if edit.ranking:
            key, voice = ranking.make_voice(project, edit.ranking, brief["voice"], log)
            voice_folder = ranking.voice_folder(project, key)
            sounds = ranking.voice_cues(edit, voice, FPS)
        else:
            source_duration = sum(frames for _, frames in footage.source_timeline(list(catalog.values())))
            sounds = [{**row, "end_frame": min(frames, row["end_frame"])}
                      for row in narrator_cues(voice, plan, source_duration) if row["start_frame"] < frames]
    sounds_voice = {**voice, "cues": sounds}
    sources = []
    for row in edit.clips:
        clip = catalog[row.asset]
        if edit.ranking:
            item = edit.ranking.items[row.asset]
            clip = {**clip, **item.crop.model_dump(), "rank": item.rank, "rank_label": item.label, "credit": item.credit}
        sources.append(({**clip, "start": row.start / FPS, "end": min(row.end / FPS, clip["duration"])},
                        row.end - row.start))
    overlays = ranking.captions(edit) if edit.ranking else cues(edit)
    rank_options = {"voice_folder": voice_folder, "frame_style": edit.ranking.frame} if edit.ranking else {}
    if edit.ranking:
        plan = {**plan, "hook_title": edit.ranking.headline}
    made = footage.render_source(project.root / "film", plan, sounds_voice, sources, audio_mode=mode,
                                 channel_label=brief.get("channel_label", ""), reference_layout={**(layout or {}), "framing": brief.get("framing", "center")},
                                 captions=overlays, log=log, **rank_options)
    with TemporaryDirectory(prefix="timeline-render-", dir=project.output) as tmp:
        final = Path(tmp) / "final.mp4"
        if edit.music.enabled and bed:
            mix_bed(made, bed, final, edit.music, frames, base_audio=mode == "source" or bool(sounds))
        else:
            shutil.copyfile(made, final)
        replace_video(project, final)
    music = {"track": str(bed), "name": draft["bed_label"], "generated": draft["bed_generated"]} if edit.music.enabled else {}
    return {**voice, "timeline_captions": overlays}, music


def replace_video(project: Project, rendered: Path) -> None:
    previous = project.output / "final.mp4"
    if previous.is_file():
        archive = project.output / "prev"
        project.mkdir(archive)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        shutil.copyfile(previous, archive / f"final-{stamp}.mp4")
    rendered.replace(previous)


def picture_box(clip: dict, width: int, height: int, window: tuple[int, int]) -> tuple[float, ...]:
    top, right, bottom, left = (float(clip.get(key, 0)) for key in ("top", "right", "bottom", "left"))
    visible_w = width * (1 - (left + right) / 100)
    visible_h = height * (1 - (top + bottom) / 100)
    y, area_h = window
    scale = min(footage.WIDTH / visible_w, area_h / visible_h)
    w, h = width * scale, height * scale
    return ((footage.WIDTH - visible_w * scale) / 2 - w * left / 100,
            y + (area_h - visible_h * scale) / 2 - h * top / 100, w, h, top, right, bottom, left)


VTT_STYLE = "STYLE\n::cue { font-size: 2.5cqh; font-weight: 600; word-break: keep-all; overflow-wrap: anywhere; text-wrap: balance; }"
VTT_POSITION = "line:81%,center position:50% size:92%"


def picture_style(box):
    x, y, w, h, top, right, bottom, left = box
    return (f"left:{x:.3f}px;top:{y:.3f}px;width:{w:.3f}px;height:{h:.3f}px;"
            f"clip-path:inset({top}% {right}% {bottom}% {left}%)")


def export_openfilm(project: Project, state, draft: dict, target: Path) -> None:
    """Write a portable OpenFilm project. The project contains media, never server URLs."""
    from speedcut.media import probe
    from speedcut.film.openfilm_import import browser_copy

    catalog = assets(state)
    bed = bed_path(project, draft["bed"])
    edit = checked(Edit.model_validate(draft["edit"]), catalog, bool(bed))
    plan = read(project.work / "film_script.json")
    voice = read(project.work / "film_voice.json")
    findings = read(project.work / "film_research.json")
    layout = ((findings.get("edit_reference") or {}).get("analysis") or {}).get("layout") or {}
    window = footage.frame_window(layout, plan["hook_title"])
    accent = footage.REFERENCE_ACCENTS.get(layout.get("accent"), footage.REFERENCE_ACCENTS["amber"])
    brief = state.model_extra["film_brief"]
    mode = brief.get("audio_mode", "narration")
    film = project.root / "film"
    frames = duration(edit)

    def seconds(frame):
        return f"{frame / FPS:.6f}"

    with ZipFile(target, "w", compression=ZIP_STORED, allowZip64=True) as bundle:
        with TemporaryDirectory(prefix="openfilm-", dir=target.parent) as tmp:
            temp = Path(tmp)
            backdrop = temp / "frame.png"
            footage._frame(plan["hook_title"], "", None, backdrop, brief.get("channel_label", ""),
                           window=window, accent=accent)
            bundle.write(backdrop, "assets/frame.png")
            position, video_tags, source_audio, packed = 0, [], [], {}
            for row in edit.clips:
                clip = catalog[row.asset]
                path = film / "clips" / clip["file"]
                if row.asset not in packed:
                    if path.suffix.lower() == ".mov":
                        path = browser_copy(path, temp / f"{row.asset}.mp4")
                    stream = next(item for item in probe(path)["streams"] if item["codec_type"] == "video")
                    uri = f"assets/{row.asset}{path.suffix}"
                    bundle.write(path, uri)
                    width, height = footage.display_size(stream)
                    crop = footage.frame_crop(clip, width, height, window, brief.get("framing", "center"))
                    packed[row.asset] = (uri, picture_style(picture_box(crop, width, height, window)))
                    if mode == "source" and clip.get("audio_file"):
                        bundle.write(film / "clips" / clip["audio_file"], f"assets/{row.asset}-audio.m4a")
                uri, place = packed[row.asset]
                at = seconds(position)
                trimmed = f"#t={seconds(row.start)},{seconds(row.end)}"
                volume = 1 if mode == "source" and not clip.get("audio_file") else 0
                video_tags.append(f'<video id="clip-{row.id}" src="{uri}{trimmed}" at="{at}" volume="{volume}" style="{place}"></video>')
                if mode == "source" and clip.get("audio_file"):
                    source_audio.append(f'<audio id="sound-{row.id}" src="assets/{row.asset}-audio.m4a{trimmed}" at="{at}"></audio>')
                position += row.end - row.start
            voice_tag = ""
            if mode == "narration":
                original_frames = sum(n for _, n in footage.source_timeline(list(catalog.values())))
                voice_clips = []
                for cue in narrator_cues(voice, plan, original_frames):
                    if cue["start_frame"] >= frames:
                        continue
                    line = int(cue["id"])
                    path = film / "voice" / f"{line}.wav"
                    end = min(cue["end_frame"], frames) - cue["start_frame"]
                    length = float(probe(path)["format"]["duration"])
                    # Studio reads trims at millisecond precision and rejects ends past the file.
                    trim = f"#t=0,{end * 1000 // FPS / 1000:.3f}" if end / FPS < length else ""
                    bundle.write(path, f"assets/voice-{line}.wav")
                    voice_clips.append(f'<audio id="voice-{line}" src="assets/voice-{line}.wav{trim}" '
                                       f'at="{seconds(cue["start_frame"])}"></audio>')
                if voice_clips:
                    muted = " muted" if edit.narration_muted else ""
                    voice_tag = f'<section title="내레이션"{muted}>{"".join(voice_clips)}</section>\n'
            music_tag = ""
            if edit.music.enabled and bed:
                span = edit.music.end - edit.music.start
                music_file = temp / "bgm.m4a"
                ffmpeg("-stream_loop", "-1", "-i", bed, "-t", seconds(span), "-vn", "-c:a", "aac", "-b:a", "192k", music_file)
                bundle.write(music_file, "assets/bgm.m4a")
                music_tag = (f'<audio id="music" src="assets/bgm.m4a#t=0,{seconds(span)}" '
                             f'at="{seconds(edit.music.start)}" volume="{edit.music.volume / 100:.2f}"></audio>')
            caption_tag = ""
            if edit.captions:
                vtt = ["WEBVTT", "", VTT_STYLE, ""]
                for row in edit.captions:
                    vtt.extend([f"{timecode(row.start / FPS, '.')} --> {timecode(row.end / FPS, '.')} {VTT_POSITION}",
                                escape(" ".join(row.text.split())), ""])
                bundle.writestr("captions.vtt", "\n".join([*vtt, ""]))
                caption_tag = '<section title="자막"><track kind="captions" srclang="ko" label="한국어" src="captions.vtt"></section>'
            original_tag = f'<section title="원본 소리">{"".join(source_audio)}</section>\n' if source_audio else ""
            html = ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=1080, height=1920">'
                    f'<title>{escape(plan["title"])}</title></head><body>\n{caption_tag}\n'
                    f'<section title="영상">{"".join(video_tags)}</section>\n'
                    f'<section title="제목과 채널"><img id="frame" src="assets/frame.png#t=0,{seconds(frames)}"></section>\n'
                    f'{original_tag}{voice_tag}'
                    f'<section title="BGM">{music_tag}</section>\n</body></html>')
            bundle.writestr("film.html", html)
