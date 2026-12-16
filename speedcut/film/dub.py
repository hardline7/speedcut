"""Long-form editing driven by an external recording, without synthetic speech."""
from __future__ import annotations

import json
import math
import shutil
from typing import Annotated, Literal
from uuid import uuid4
import wave

from pydantic import BaseModel, Field

from speedcut import stt
from speedcut.core.state_manager import StateManager
from speedcut.film import bgm, dub_audio, dub_plan, dub_render, illustration
from speedcut.film.dub_plan import FPS
from speedcut.media import ffmpeg, run as execute
from speedcut.project import ProjectError, atomic_text, data_hash, json_text

Upload = Annotated[str, Field(pattern=r"^upload:[0-9a-f]{32}$")]
VIDEO = {".mp4", ".m4v", ".mov", ".webm", ".mkv"}
AUDIO = {".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"}


class Source(BaseModel):
    token: Upload
    name: str = Field(min_length=1, max_length=255)


class Inputs(BaseModel):
    clips: list[Source] = Field(min_length=1, max_length=500)
    audio: Upload
    text: str = Field(min_length=1, max_length=100000)
    music: Upload | None = None
    auto_music: bool = False
    analyze: bool = True
    silence: dub_audio.Strength = "normal"
    remove_fillers: bool = True
    fade: bool = False
    volume: int = Field(default=12, ge=0, le=100)


class Caption(BaseModel):
    text: str = Field(min_length=1, max_length=100000)
    start: int = Field(ge=0)


class Cut(BaseModel):
    clip: str
    offset: int = Field(ge=0)


class Edit(BaseModel):
    revision: str
    cues: list[Caption]
    shots: list[Cut]
    volume: int = Field(ge=0, le=100)
    fade: bool
    output: Literal["preview", "final"]


def initialize(project, body, resolve):
    if (project.root / "project.json").exists():
        raise ProjectError("같은 이름의 프로젝트가 있습니다.")
    inputs = body.dub
    style = body.style if inputs.analyze else "auto"
    illustration.check_style(style)
    lines = dub_plan.sentences(inputs.text)
    if not lines or not all(line.isprintable() for line in lines):
        raise ProjectError("대본에 읽을 문장을 입력해 주세요.")
    if len({row.token for row in inputs.clips}) != len(inputs.clips):
        raise ProjectError("같은 업로드가 두 번 들어갔습니다.")
    uploads = []

    def upload(token, allowed):
        _, path = resolve(token)
        if not path or path.suffix.lower() not in allowed:
            raise ProjectError("지원하는 형식의 촬영 영상과 더빙 파일을 선택해 주세요.")
        uploads.append(path)
        return path

    videos = [upload(c.token, VIDEO) for c in inputs.clips]
    audio = upload(inputs.audio, AUDIO)
    music = upload(inputs.music, AUDIO) if inputs.music else (bgm.pick(None) if inputs.auto_music else None)
    project.mkdir(project.root / "film")
    folder = project.root / "film" / "clips"
    project.mkdir(folder)
    clips = []

    def keep(src, directory, stem):
        name = stem + src.suffix.lower()
        dest = directory / name
        try:
            dest.hardlink_to(src)
        except OSError:
            with src.open("rb") as source, dest.open("xb") as target:
                shutil.copyfileobj(source, target)
        return name

    for i, (row, path) in enumerate(zip(inputs.clips, videos), 1):
        clips.append({"id": f"u{i}", "name": row.name, "file": keep(path, folder, f"u{i}")})
    title = body.title.strip() or "촬영 영상 더빙"
    atomic_text(project.work / "dub-script.txt", inputs.text)
    StateManager(project).initialize("film", title=title, film_clips=clips,
        film_brief={"presentation": "dub", "title": title, "topic": title, "aspect": "16:9",
                    "agent": body.agent, "autopilot": body.autopilot, "style": style},
        dub={"audio": keep(audio, project.work, "original-dub"), "model": body.model, "analyze": inputs.analyze,
             "silence": inputs.silence, "remove_fillers": inputs.remove_fillers,
             "music": keep(music, project.work, "music") if music else None, "auto_music": inputs.auto_music,
             "fade": inputs.fade, "volume": inputs.volume, "output": "final" if body.autopilot else "preview"})
    return uploads


def save_edit(project, edit):
    manager = StateManager(project)
    state = manager.load()
    dub = state.model_extra.get("dub") or {}
    plan = dub.get("plan")
    if not plan or edit.revision != dub.get("revision") or state.status == "RUNNING":
        raise ProjectError("편집 내용이 바뀌었습니다. 새로고침한 뒤 다시 확인해 주세요.")
    if len(edit.cues) != len(plan["cues"]) or len(edit.shots) != len(plan["shots"]):
        raise ProjectError("자막 또는 장면 수가 달라졌습니다.")
    previous = -1
    for cue, change in zip(plan["cues"], edit.cues):
        if not previous < change.start < plan["frames"] or not change.text.strip() or not change.text.isprintable():
            raise ProjectError("자막 문구와 시작 시간을 확인해 주세요. 시간은 순서대로 입력해 주세요.")
        if change.start != cue["start"]:
            cue["estimated"] = False
        cue.update(change.model_dump())
        previous = change.start
    lengths = {c["id"]: c["frames"] for c in state.film_clips}
    for i, (shot, cut) in enumerate(zip(plan["shots"], edit.shots), 1):
        if cut.clip == "graphic":
            cut.offset = 0
        elif cut.offset + shot["length"] > lengths.get(cut.clip, 0):
            raise ProjectError(f"{i}번째 장면을 채울 수 있는 영상을 고르거나 시작 위치를 앞당겨 주세요.")
        shot.update(cut.model_dump())
    plan.update(volume=edit.volume, fade=edit.fade)
    dub.update(revision=uuid4().hex, output=edit.output)
    state.status = "READY"
    state.last_error = None
    manager.save(state)


def _measure(path, name):
    try:
        data = json.loads(execute("ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
            "-format_whitelist", "mov,matroska,webm", "-select_streams", "V:0",
            "-show_streams", "-show_format", "-of", "json", path).stdout)
        stream = data["streams"][0]
        seconds = float(stream.get("duration") or data["format"]["duration"])
        if not math.isfinite(seconds) or seconds*FPS < 2:
            raise ValueError
        return int(seconds*FPS)
    except (ProjectError, KeyError, ValueError, IndexError) as exc:
        raise ProjectError(f"촬영 영상의 길이를 읽을 수 없습니다. {name}") from exc


def run(project, manager, state):
    def log(message):
        manager.event("live_log", message=message)

    dub = state.dub
    manager.begin(state, {"dub": True})
    work = project.work
    clips = state.film_clips
    folder = project.root / "film" / "clips"
    cache = work / "dub-analysis"
    project.mkdir(cache)
    analysis = work / "film_research.json"
    script = work / "film_script.json"
    audio = work / "dub.wav"
    initial = work / "dub-plan.json"
    with manager.step(state, "film_research", data_hash([dub["analyze"], [c["file"] for c in clips]]), [analysis]) as hit:
        if not hit:
            log(f"촬영 영상 {len(clips)}개 확인 중")
            for clip in clips:
                clip["frames"] = _measure(folder / clip["file"], clip["name"])
            windows = dub_plan.inspect_clips(folder, clips, dub["analyze"], cache, log)
            atomic_text(analysis, json_text({"clips": clips, "windows": windows, "sources": []}))
    windows = json.loads(analysis.read_text(encoding="utf-8"))["windows"]
    lines = dub_plan.sentences((work / "dub-script.txt").read_text(encoding="utf-8"))
    with manager.step(state, "film_script", data_hash(lines), [script]) as hit:
        if not hit:
            log(f"원문 {len(lines)}문장 유지")
            atomic_text(script, json_text({"title": state.title_hint, "logline": lines[0][:150],
                "lines": [{"id": i, "narration": text, "caption": text, "visual": ""} for i, text in enumerate(lines, 1)]}))
    # Keep older projects and any hand-edited timelines on their original voice checkpoint.
    voice_key = [lines, dub["model"], windows]
    if "silence" in dub:
        voice_key.extend(["cleanup-v1", dub["silence"], dub["remove_fillers"]])
    with manager.step(state, "film_voice", data_hash(voice_key), [audio, initial]) as hit:
        if not hit:
            log("더빙 음성 인식 및 대본 시간 맞추기")
            ffmpeg("-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,mp3,wav,flac,aac,ogg",
                   "-i", work / dub["audio"], "-map", "0:a:0", "-ar", 48000, "-ac", 2, "-c:a", "pcm_s16le", audio)
            with wave.open(str(audio), "rb") as wav:
                frames = math.ceil(wav.getnframes()*FPS/wav.getframerate())
            if frames < len(lines) or frames < FPS:
                raise ProjectError("더빙이 너무 짧습니다. 대본과 음성 파일을 확인해 주세요.")
            warnings = []
            try:
                words = stt.Recognizer(dub["model"]).transcribe(audio).words
            except ProjectError:
                words = []
                warnings.append("음성을 인식하지 못했습니다. 글자 수로 시간을 나눴습니다. 받아쓰기 모델과 자막 시간을 확인해 주세요.")
                dub["output"] = "preview"
            if "silence" in dub:
                if words and (dub["silence"] != "off" or dub["remove_fillers"]):
                    log("더빙에서 무음과 습관어 확인 중")
                words, frames, stats = dub_audio.clean(audio, lines, words, frames, dub["silence"], dub["remove_fillers"])
                dub["cleanup"] = stats
                state.saved_seconds = stats["saved_frames"] / FPS
                log(f"무음 {stats['silence']}곳 · 습관어 {stats['filler']}곳 · {state.saved_seconds:.2f}초 단축")
            cues = dub_plan.align(lines, words, frames)
            count = sum(c["estimated"] for c in cues)
            if count:
                warnings.append(f"{count}개 문장의 시간을 추정했습니다. 미리보기에서 확인해 주세요.")
                if count * 2 >= len(cues):
                    dub["output"] = "preview"
            analyzed = sum(bool(w["description"]) for w in windows)
            if dub["analyze"] and analyzed < len(windows):
                warnings.append("Gemini가 읽지 못한 구간은 파일 이름과 촬영 순서를 사용했습니다.")
            agent = state.film_brief["agent"] if dub["analyze"] else None
            shots, fallback = dub_plan.allocate(windows, cues, frames, agent, log)
            if agent and fallback:
                warnings.append("AI가 고르지 못한 장면은 남은 영상 순서로 채웠습니다.")
            if dub["auto_music"] and not dub["music"]:
                warnings.append("배경 음악 보관함이 비어 있어 더빙만 사용했습니다.")
            plan = dict(cues=cues, shots=shots, frames=frames, music=dub["music"], volume=dub["volume"], fade=dub["fade"])
            atomic_text(initial, json_text(plan))
            dub.update(plan=plan, analyzed=analyzed, windows=len(windows), warnings=warnings, revision=uuid4().hex)
            state.film_brief["seconds"] = frames/FPS
            manager.save(state)
    plan = dub["plan"]
    preview = dub["output"] == "preview"
    output = work / "rough_cut.mp4" if preview else project.output / "final.mp4"
    render_key = [plan, preview]
    director = None
    if dub["analyze"] and any(shot["clip"] == "graphic" for shot in plan["shots"]):
        brief = state.film_brief
        agent, style = brief["agent"], brief.get("style", "auto")
        render_key.extend([illustration.VERSION, agent, style, brief["title"]])
        director = illustration.Director(cache, agent, style, brief["title"],
                                         [cue["text"] for cue in plan["cues"]], (1920, 1080), log)
    if "silence" in dub:
        render_key.append(state.steps["film_voice"].artifacts["work/dub.wav"])
    key = data_hash(render_key)
    with manager.step(state, "film_render", key, [output]) as hit:
        if not hit:
            dub_render.render(project, clips, plan, output, preview, log, director=director)
            dub["illustration_style"] = director.style if director else None
    if preview:
        manager.wait(state, "가편집 확인 후 최종 렌더를 눌러 주세요.")
        return
    srt, meta = project.output / "final.srt", project.output / "metadata.md"
    with manager.step(state, "film_publish", key, [srt, meta]) as hit:
        if not hit:
            atomic_text(srt, dub_render.subtitles(plan["cues"], plan["frames"]))
            atomic_text(meta, f"# {state.title_hint}\n\n{lines[0][:150]}\n")
    manager.finish(state)
    log("더빙 롱폼 완성")
