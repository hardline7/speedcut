"""SPEEDCUT FILM: 자료 조사 → 대본 → 음성 → 애니메이션 → 결과물 저장.

각 단계는 입력 해시로 체크포인트를 남기므로 중간에 멈춰도 바뀐 단계부터 다시 시작합니다.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime, timezone
import json
import shutil
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from speedcut import agents, filelock, notify, reasoning
from speedcut.film import illustration, script_footage
from speedcut.film.options import WorkModel
from speedcut.core.state_manager import StateManager
from speedcut.film import bgm, direct, footage, lemo, music, ranking, research, script as writer, script_scenes, timeline, voice as narrator
from speedcut.film.ranking import Setup as RankingSetup
from speedcut.project import Project, ProjectError, atomic_text, data_hash, file_hash, json_text
from speedcut.subs import timecode

RESEARCH, SCRIPT, VOICE, RENDER, PUBLISH = "film_research", "film_script", "film_voice", "film_render", "film_publish"
BROLL = "film_broll"
SCRIPT_FILE = "work/film_script.json"
MAX_EDIT_LINES = 500  # 대본 전체 길이가 아니라 한 번에 추가할 수 있는 줄 수
AudioMode = Literal["source", "music", "narration"]


class Brief(WorkModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=150)
    topic: str = Field(min_length=2, max_length=500)
    link: str | None = Field(default=None, max_length=500)
    edit_reference: str | None = Field(default=None, max_length=500)
    style: str = Field(default="auto", max_length=60)
    aspect: str = Field(default="9:16", pattern=r"^(9:16|16:9)$")
    seconds: int = Field(default=60, ge=20)
    seconds_auto: bool = False   # True면 대본 AI가 자료 분량에 맞춰 길이(30~90초)를 정하고 seconds를 그 값으로 바꿉니다
    voice: str = narrator.DEFAULT_VOICE
    autopilot: bool = True   # False면 자료 조사·대본·음성마다 멈추고 사용자 확인을 받습니다.
    format: str = Field(default="explainer", pattern=r"^(explainer|news)$")   # news: 토막 뉴스
    presentation: str = Field(default="animation", pattern=r"^(animation|footage)$")
    narration_text: str = Field(default="", max_length=16000, exclude_if=lambda value: not value)
    find_clips: bool = False
    channel_label: str = Field(default="", max_length=40)
    framing: footage.Framing = Field(default="center", exclude_if=lambda value: value == "center")
    duration_mode: Literal["source", "edited"] | None = None
    audio_mode: AudioMode = "narration"
    manual_edit: bool = False
    concat_editable: bool = False
    research_links: list[str] = Field(default_factory=list, max_length=10)
    broll_refs: list[dict] = Field(default_factory=list, exclude=True)  # 구버전 프로젝트 설정 읽기용
    ranking: RankingSetup | None = Field(default=None, exclude_if=lambda value: value is None)


REVIEW = {RESEARCH: "자료 조사", SCRIPT: "대본", VOICE: "음성"}


class ScriptEditLine(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: int | None = Field(default=None, gt=0)
    narration: str = Field(min_length=1, max_length=220)
    tts: str | None = Field(default=None, max_length=300)
    caption: str = Field(min_length=1, max_length=80)
    visual: str = Field(max_length=240)
    broll_query: str | None = Field(default=None, max_length=100)
    source_ids: list[str] = Field(default_factory=list, max_length=4)


class ScriptClosingLine(ScriptEditLine):
    id: int = Field(gt=0)


class ScriptEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    title: str = Field(min_length=1, max_length=150)
    hook_title: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]] = Field(min_length=1, max_length=2)
    logline: str = Field(max_length=300)
    lines: list[ScriptEditLine]
    edit_ending: bool = False  # 구버전 편집기는 마지막 문구를 보내지 않습니다.


def check_brief(brief: Brief) -> Brief:
    if brief.narration_text:
        if brief.presentation != "footage" or brief.ranking:
            raise ProjectError("내 대본은 실사 클립 쇼츠에서 사용할 수 있습니다.")
        script_footage.author_script(brief)
    if brief.ranking and (brief.presentation != "footage" or brief.duration_mode != "source" or not brief.manual_edit):
        raise ProjectError("순위 쇼츠는 원본 클립과 수동 편집 타임라인으로 만듭니다.")
    if brief.link:
        brief.link = research.check_link(brief.link)
    if brief.edit_reference:
        if brief.presentation != "footage":
            raise ProjectError("편집 참고 영상은 실사 클립 쇼츠에서 사용합니다.")
        brief.edit_reference = footage.youtube_url(brief.edit_reference)
    if brief.presentation == "footage":
        illustration.check_style(brief.style)
    elif brief.style != "auto" and brief.style not in lemo.style_slugs():
        raise ProjectError("lemo-opuscar 스타일 목록에 없는 스타일입니다.")
    if brief.audio_mode == "narration" and not narrator.known(brief.voice):
        raise ProjectError("목소리를 다시 골라 주세요.")
    if brief.presentation == "footage" and (brief.aspect != "9:16" or brief.seconds > 180):
        raise ProjectError("실사 클립 쇼츠는 세로 9:16, 최대 180초입니다.")
    return brief


def initialize(project: Project, brief: Brief, clips=()) -> None:
    brief = check_brief(brief)
    clips = list(clips)
    if brief.ranking and (not ranking.MIN_ITEMS <= len(clips) <= ranking.MAX_ITEMS
                          or any(not row.get("credit") for _, row in clips)):
        raise ProjectError(f"순위 쇼츠는 출처를 적은 영상 파일 {ranking.MIN_ITEMS}~{ranking.MAX_ITEMS}개가 필요합니다.")
    if brief.duration_mode == "source":
        footage.source_timeline([row for _, row in clips], trim_to_speech=bool(brief.narration_text))
    if brief.manual_edit and brief.duration_mode != "source":
        raise ProjectError("수동 편집은 원본 구간을 기준으로 하는 실사 클립 쇼츠에서 사용할 수 있습니다.")
    if brief.audio_mode != "narration" and brief.duration_mode != "source":
        raise ProjectError("원본 소리나 배경 음악만 사용하려면 길이 기준으로 사용할 원본 영상을 추가해 주세요.")
    if (project.root / "project.json").exists():
        raise ProjectError("같은 이름의 프로젝트가 이미 있습니다.")
    for folder in (project.root, project.work, project.output):
        project.mkdir(folder)
    if brief.presentation == "footage":
        project.mkdir(project.root / "film")
        directory = project.root / "film" / "clips"
        project.mkdir(directory)
        for path, clip in clips:
            shutil.copyfile(path, directory / clip["file"])
    size = (1080, 1920) if brief.aspect == "9:16" else (1920, 1080)
    manager = StateManager(project)
    manager.initialize("film", title=brief.title, aspect_ratio=brief.aspect, resolution=size,
                       ai_generated_assets_used=True, film_brief=brief.model_dump(), film_web_research=brief.presentation == "animation",
                       **({"film_clips": [clip for _, clip in clips]} if brief.presentation == "footage" else {}))
    kind = "실사 클립 쇼츠" if brief.presentation == "footage" else "애니메이션"
    manager.event("live_log", message=f"{kind} 프로젝트를 만들었습니다 · {brief.topic}")


def _log(manager: StateManager):
    def log(message: str) -> None:
        print(message, flush=True)
        manager.event("live_log", message=message[:300])
    return log


def _read(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _captions(script: dict, durations: dict, gap: float = .15) -> str:
    rows, at = [], .3
    for row in script["lines"]:
        length = float(durations.get(str(row["id"]), durations.get(row["id"], 2.0)))
        rows.append({"start": at, "end": at + length, "text": row["caption"]})
        at += length + gap
    return _srt(rows)


def _srt(rows: list[dict]) -> str:
    return "\n".join(f"{index}\n{timecode(item['start'], ',')} --> {timecode(item['end'], ',')}\n{item['text']}\n"
                     for index, item in enumerate(rows, 1))


def _extra(state, name: str, default):
    value = state.model_extra.get(name) if state.model_extra else None
    return value if value is not None else default


def _gate(manager: StateManager, state, brief: Brief, step: str) -> bool:
    """단계별 확인 모드에서 확인 안 된 단계면 멈춥니다(True). 단계 결과는 DONE으로 그대로 둡니다."""
    if brief.autopilot:
        return False
    if _extra(state, "film_approved", {}).get(step) == state.steps[step].input_hash:
        return False
    state.status = "WAITING_HUMAN_REVIEW"
    state.current_step = step
    manager.save(state)
    manager.event("step_progress", status="WAITING_HUMAN_REVIEW", step=step,
                  message=f"{REVIEW[step]} 확인 대기 · 결과를 보고 '확인하고 다음 단계' 또는 '다시 만들기'를 눌러 주세요.")
    print(f"{REVIEW[step]} 확인 대기", flush=True)
    return True


def _key(parts: list, request: str | None) -> str:
    """사용자 요청이 있을 때만 기준값에 넣어, 예전 프로젝트의 체크포인트가 그대로 유효하게 합니다."""
    return data_hash(parts + [request] if request else parts)


def _voice_key(revision: str, brief: Brief, timeline_frames: int | None) -> str:
    parts = [revision, brief.voice, "tone-2"] + ([narrator.SPEED] if narrator.SPEED != 1 else [])
    if timeline_frames is not None:
        parts.extend([timeline_frames, brief.audio_mode])
    return data_hash(parts)


def run(project: Project, *, force_render: bool = False, script_refresh: dict | None = None) -> None:
    with (project.locked() if script_refresh is None else nullcontext()), ExitStack() as scope:
        manager = StateManager(project)
        state = manager.load()
        if state.mode != "film":
            raise ProjectError("애니메이션(FILM) 프로젝트가 아닙니다.")
        try:
            if state.model_extra.get("dub"):
                from speedcut.film import dub
                return dub.run(project, manager, state)
            brief = check_brief(Brief.model_validate(state.model_extra.get("film_brief") or {}))
            live_action = brief.presentation == "footage"
            web_evidence = not live_action and _extra(state, "film_web_research", _extra(state, "film_broll_enabled", False))
            agent = brief.agent
            uploads = _extra(state, "film_clips", [])
            log = _log(manager)
            scope.enter_context(reasoning.use(agent, brief.reasoning_effort))
            manager.begin(state, {"agent": agent, "reasoning_effort": brief.reasoning_effort})
            if reasoning.current(agent):
                log(f"{agents.AGENTS[agent]['label']} · 추론 모드 {brief.reasoning_effort}")
            started = time.monotonic()
            notify.film_started(project.root.name, brief.title)
            film = project.root / "film"
            requests = _extra(state, "film_requests", {})
            redo = _extra(state, "film_redo", None)
            setattr(state, "film_redo", None)   # 이번 실행에서만 다시 만들고, 확인 뒤 재실행 때는 다시 하지 않습니다.
            locked_duration = live_action and (brief.duration_mode == "source" or
                                               any(clip.get("linked_source") for clip in uploads))
            native_concat = brief.concat_editable and locked_duration
            if locked_duration and brief.audio_mode == "source":
                from speedcut.media import probe

                for index, clip in enumerate(uploads):
                    if "has_audio" in clip:
                        continue
                    if clip.get("linked_source"):
                        log("기존 프로젝트에 저장되지 않았던 원본 소리를 다시 가져옵니다.")
                        uploads[index] = footage.recover_linked_audio(film / "clips", clip, log=log)
                    else:
                        metadata = probe(film / "clips" / clip["file"])
                        uploads[index] = {**clip, "has_audio": any(row["codec_type"] == "audio" for row in metadata["streams"])}
                setattr(state, "film_clips", uploads)
                manager.save(state)
            found = project.work / "film_research.json"
            notes = project.output / "research.md"
            effort_key = ["effort", brief.reasoning_effort] if reasoning.current(agent) else []
            source_key = [brief.topic, brief.link, *effort_key]
            idea = _extra(state, "film_idea", {})
            seeds = list(dict.fromkeys([*brief.research_links, *idea.get("sources", [])]))
            article = project.work / "film_article.json" if idea.get("category") == "article" else None
            if article:
                if not article.is_file():
                    raise ProjectError("이전 프로젝트의 저장된 기사 본문을 찾을 수 없습니다.")
                source_key.extend(["primary-article", file_hash(article)])
            if web_evidence:
                source_key.extend(["web-evidence-v1", seeds])
            if brief.edit_reference:
                source_key.append(brief.edit_reference)
            if live_action:
                source_key.extend(["footage", brief.find_clips, uploads,
                                   [file_hash(film / "clips" / clip["file"]) for clip in uploads]])
            if brief.ranking:
                source_key.append(brief.ranking.model_dump())
            # 작업 모델을 바꾸면 자료와 승인 기록도 새로 만듭니다. 이전 형식의 완료 기록은 재사용합니다.
            prior = state.steps.get(RESEARCH)
            legacy = (prior and prior.status == "DONE" and redo != RESEARCH
                      and prior.input_hash == _key(source_key, requests.get(RESEARCH)))
            research_input = prior.input_hash if legacy else _key([*source_key, "agent", agent], requests.get(RESEARCH))
            with manager.step(state, RESEARCH, research_input, [found, notes], force=redo == RESEARCH) as cached:
                if not cached:
                    try:
                        options = {"analyze_reference": False} if any(clip.get("linked_source") for clip in uploads) else {}
                        if brief.ranking or (brief.narration_text and not brief.link):
                            data = {"topic": brief.topic, "link": None, "sources": [], "video_analysis": None}
                        elif article:
                            data = research.from_article(brief.topic, _read(article), log=log)
                        elif web_evidence:
                            query = " ".join(filter(None, (brief.topic, requests.get(RESEARCH))))
                            data = research.collect_animation(query, brief.link, seeds, agent=agent, log=log)
                        else:
                            data = research.collect(brief.topic, brief.link, agent=agent, log=log, **options)
                    except ProjectError as error:
                        if not live_action:
                            raise
                        log(f"참고 자료를 확보하지 못했습니다 · {str(error)[:120]}")
                        data = {"topic": brief.topic, "link": brief.link, "sources": [], "video_analysis": None}
                    if brief.ranking:
                        data["clips"] = uploads
                    elif live_action:
                        clips = footage.research_clips(brief.model_dump(), data, log=log,
                                                       request=requests.get(RESEARCH))
                        data["clips"] = [*footage.describe_uploads(film / "clips", uploads, log=log), *clips]
                        log(f"클립 후보 · 업로드 {len(uploads)}개 · 위키미디어 {len(clips)}개")
                    if brief.edit_reference:
                        data["edit_reference"] = {"url": brief.edit_reference}
                        try:
                            log("원본과 별도로 편집 참고 영상의 화면 구성과 전개를 분석합니다.")
                            analysis = research.analyze_video(brief.edit_reference, brief.topic, log=log, editing_only=True)
                            if analysis:
                                data["edit_reference"]["analysis"] = analysis
                        except Exception as error:  # 참고 영상만 실패해도 지정한 원본으로 제작합니다.
                            log(f"편집 참고 영상 분석을 건너뜁니다 · {str(error)[:140]}")
                    atomic_text(found, json_text(data))
                    atomic_text(notes, research.markdown(data))
            if script_refresh is None and _gate(manager, state, brief, RESEARCH):
                notify.film_waiting(project.root.name, brief.title, REVIEW[RESEARCH])
                return

            styles = [] if live_action else lemo.styles()
            findings = _read(found)
            clip_ids = _extra(state, "film_clip_choices", None)
            if live_action and clip_ids is not None:
                findings["clips"] = [clip for clip in findings.get("clips", []) if clip["id"] in clip_ids]
            sources = footage.source_timeline(findings["clips"], trim_to_speech=bool(brief.narration_text)
                                              and brief.audio_mode == "narration") if locked_duration else []
            timeline_frames = sum(frames for _, frames in sources)
            plan_brief = brief.model_dump()
            if live_action:
                plan_brief["style"] = "auto"  # Only the cutaway director needs the illustration style.
            if locked_duration:
                plan_brief.update(source_seconds=timeline_frames / footage.FPS,
                                  seconds=max(1, round(timeline_frames / footage.FPS)), seconds_auto=False)
            plan = project.work / "film_script.json"
            script_key = [file_hash(found), brief.style, brief.aspect, "auto" if brief.seconds_auto else brief.seconds]
            if brief.narration_text:
                script_key.append(data_hash(brief.narration_text))
            script_options = (["news"] if brief.format == "news" else []) + effort_key
            if live_action:
                script_options.append(clip_ids)
            if locked_duration:
                script_options.extend(["source-timeline", timeline_frames, brief.audio_mode])

            def script_fingerprint(model):
                return _key([*script_key, model, *script_options], requests.get(SCRIPT))

            script_input = state.steps[SCRIPT].input_hash if script_refresh else script_fingerprint(agent)
            # 예전 애니메이션은 서버 기본 작가로 대본을 저장했습니다. 모델만 다르면 확인한 대본을 유지합니다.
            if legacy and cached and not live_action and SCRIPT in state.steps and redo != SCRIPT:
                old_input = state.steps[SCRIPT].input_hash
                if any(script_fingerprint(model) == old_input for model in agents.AGENTS):
                    script_input = old_input
            # Preserve the latest saved manuscript across research retries and clip selection changes.
            manuscript = None
            if live_action and not brief.ranking and brief.audio_mode == "narration":
                if plan.is_file() and SCRIPT in state.steps and state.steps[SCRIPT].artifacts.get(SCRIPT_FILE) == file_hash(plan):
                    saved_plan = _read(plan)
                    if saved_plan.get("timing") == "narration":
                        manuscript = saved_plan
                if manuscript is None and brief.narration_text:
                    manuscript = script_footage.author_script(brief)
            with manager.step(state, SCRIPT, script_input, [plan], force=redo == SCRIPT and not script_refresh) as cached:
                if not cached:
                    previous = _read(plan) if plan.is_file() and requests.get(SCRIPT) else None
                    result = manuscript or (ranking.propose(brief, findings["clips"], log=log, request=requests.get(SCRIPT))
                              if brief.ranking else writer.write(plan_brief, findings, styles, agent, log=log,
                                                                 request=requests.get(SCRIPT), previous=previous))
                    atomic_text(plan, json_text(result))
            if script_refresh is None and _gate(manager, state, brief, SCRIPT):
                notify.film_waiting(project.root.name, brief.title, REVIEW[SCRIPT])
                return
            script = _read(plan)
            narrated = live_action and not brief.ranking and brief.audio_mode == "narration"
            scripted = narrated and script.get("timing") == "narration"
            if not locked_duration and brief.seconds_auto and isinstance(script.get("seconds"), int) and script["seconds"] != brief.seconds:
                brief.seconds = script["seconds"]   # AI가 정한 길이를 뒤 단계(렌더·화면 표시)에서 씁니다
                setattr(state, "film_brief", brief.model_dump())
                manager.save(state)
                log(f"길이: 대본 AI가 자료 분량에 맞춰 약 {brief.seconds}초로 정했습니다.")
            if script.get("title") and state.title_hint != script["title"]:
                state.title_hint = script["title"]   # 대시보드·텔레그램에도 대본 AI가 쓴 어그로 제목을 보여 줍니다
                manager.save(state)
            style = ("순위 쇼츠" if brief.ranking else "실사 클립 쇼츠") if live_action else script["styles"][0]
            from speedcut.film.style_names import NAMES

            log(f"스타일: {style}" if live_action else
                f"스타일: {NAMES.get(style, style)} · 추천 {', '.join(NAMES.get(slug, slug) for slug in script['styles'])}")

            spoken = film / "voice"
            take = project.work / "film_voice.json"
            voice_key = _voice_key(file_hash(plan), brief, timeline_frames if locked_duration else None)
            with manager.step(state, VOICE, voice_key, [take], force=redo == VOICE) as cached:
                if not cached:
                    if redo == VOICE:
                        (spoken / "reuse.json").unlink(missing_ok=True)
                    if brief.ranking and brief.audio_mode == "narration":
                        _, voice = ranking.make_voice(project, ranking.Plan.model_validate(script["ranking"]), brief.voice, log)
                    elif brief.audio_mode == "narration":
                        if redo != VOICE:
                            narrator.remember_worker_take(spoken, brief.voice)
                        voice = narrator.synthesize({**script, "format": brief.format}, spoken, brief.voice, log=log)
                        if scripted or (narrated and locked_duration and footage.narration_length(script, voice) > timeline_frames):
                            voice["cues"] = footage.narration_cues(script, voice, script_footage.speech_frames(script, voice))
                        elif locked_duration:
                            voice["cues"] = footage.narration_cues(script, voice, timeline_frames)
                    else:
                        log("내레이션을 만들지 않습니다.")
                        voice = {"audio_mode": brief.audio_mode, "durations": {}, "total_sec": 0, "cues": []}
                    atomic_text(take, json_text(voice))
            if script_refresh is None and brief.audio_mode == "narration" and _gate(manager, state, brief, VOICE):
                notify.film_waiting(project.root.name, brief.title, REVIEW[VOICE])
                return
            voice = _read(take)
            # An AI draft may also run past the footage once we know the real speech length.
            if narrated and not scripted:
                available = timeline_frames if locked_duration else sum(
                    round(((clip.get("end") or clip.get("duration") or 0) - clip.get("start", 0)) * footage.FPS)
                    for clip in findings.get("clips", []))
                if footage.narration_length(script, voice) > available:
                    scripted = True
                    script = {**script, "timing": "narration"}
                    voice["cues"] = footage.narration_cues(script, voice, script_footage.speech_frames(script, voice))
            if not scripted and _extra(state, "film_script_clips", None):
                setattr(state, "film_script_clips", None)
                manager.save(state)
            if scripted:
                timeline_frames = script_footage.speech_frames(script, voice)
                log(f"대본 {len(script['lines'])}줄 · 내레이션 기준 {timeline_frames / footage.FPS:.2f}초")
                layout = ((findings.get("edit_reference") or {}).get("analysis") or {}).get("layout") or {}
                shots = script_footage.compose(film / "clips", script, voice, findings.get("clips", []), layout, agent, log,
                                                style=brief.style)
                sources = footage.source_timeline(shots)
                if sum(size for _, size in sources) != timeline_frames:
                    raise ProjectError("대본과 화면 길이가 일치하지 않습니다.")
                setattr(state, "film_script_clips", shots)
                manager.save(state)
                locked_duration = True
            if locked_duration and (brief.manual_edit or native_concat):
                path = timeline.directory(project) / "draft.json"
                if not path.is_file() or timeline.read(path)["base"] != timeline.base_revision(state):
                    chosen = None
                    composed = False
                    if brief.ranking:
                        chosen = bgm.pick(script.get("mood"), "테크")
                        if chosen is None and native_concat:
                            folder = project.work / "music"
                            ask = music.plan(script, voice, "테크", video_seconds=timeline_frames / footage.FPS,
                                             instrumental_only=True)
                            chosen = music.finish(folder, music.start(folder, ask, project.root.name, log=log),
                                                  project.root.name, log=log)
                            composed = chosen is not None
                    elif brief.audio_mode != "source":
                        fallback = "뉴스" if brief.format == "news" else "테크"
                        chosen = bgm.pick(script.get("mood"), fallback)
                        if chosen is None:
                            folder = project.work / "music"
                            ask = music.plan(script, voice, fallback, video_seconds=timeline_frames / footage.FPS,
                                             instrumental_only=brief.audio_mode == "music")
                            chosen = music.finish(folder, music.start(folder, ask, project.root.name, log=log),
                                                  project.root.name, log=log)
                            composed = chosen is not None
                    timeline.prepare(project, state, track=chosen, discover_legacy_track=False, generated=composed)
                if brief.manual_edit:
                    state.status = "WAITING_HUMAN_REVIEW"
                    state.current_step = RENDER
                    manager.save(state)
                    manager.event("step_progress", status=state.status, step=RENDER, message="수동 편집 대기 · 타임라인을 확인한 뒤 렌더를 시작해 주세요.")
                    return

            if native_concat:
                _render_concat_initial(project, manager, state, timeline.prepare(project, state), force=force_render, log=log)
                manager.finish(state)
                notify.film_finished(project.root.name, script["title"], project.output / "final.mp4",
                                     minutes=round((time.monotonic() - started) / 60))
                return

            if not live_action and brief.concat_editable:
                _render_animation_concat(project, manager, state, brief, script, voice, style, notes,
                                         force=force_render, log=log, refresh=script_refresh)
                manager.finish(state)
                notify.film_finished(project.root.name, script["title"], project.output / "final.mp4",
                                     minutes=round((time.monotonic() - started) / 60))
                return

            final = project.output / "final.mp4"
            render_key = [file_hash(plan), file_hash(take), style, brief.aspect, *effort_key]
            clips = findings.get("clips", []) if live_action else []
            rendered_files = [final]
            if live_action:
                if scripted:
                    render_key.append(shots)
                elif not locked_duration:
                    render_key.extend([illustration.VERSION, brief.style, agent])
                render_key.extend([clips, brief.channel_label, [file_hash(film / "clips" / clip["file"]) for clip in uploads]])
                if locked_duration:
                    render_key.extend(["source-timeline", timeline_frames, brief.audio_mode,
                                       [file_hash(film / "clips" / clip["audio_file"]) for clip, _ in sources
                                        if clip.get("audio_file") and brief.audio_mode == "source"]])
                reference_layout = ((findings.get("edit_reference") or {}).get("analysis") or {}).get("layout")
                reference_layout = {**(reference_layout or {}), "framing": brief.framing}
                render_key.extend([footage.FRAME_VERSION, reference_layout])
                rendered_files.extend(film / name for name in ("shots.json", "CREDITS", "CREDITS_PUBLIC.md"))
            with manager.step(state, RENDER, data_hash(render_key),
                              rendered_files, force=force_render) as cached:
                if not cached:
                    fallback_mood = "뉴스" if brief.format == "news" else "테크"
                    # 맞춤 BGM: 직접 넣은 음원이 없으면 ACE-Step이 이 영상의 대본·음성 길이에 맞춰 만듭니다(렌더와 함께 대기열에).
                    composed = None
                    if brief.audio_mode != "source" and not any(bgm.tracks().values()):
                        music_options = ({"video_seconds": timeline_frames / footage.FPS,
                                          "instrumental_only": brief.audio_mode == "music"} if locked_duration else {})
                        ask = music.plan(script, voice, fallback_mood, **music_options)
                        composed = (project.work / "music", music.start(project.work / "music", ask, project.root.name, log=log))
                    if locked_duration:
                        made = footage.render_source(film, script, voice, sources, audio_mode=brief.audio_mode,
                                                     channel_label=brief.channel_label, reference_layout=reference_layout, log=log)
                    elif live_action:
                        layout_options = {"reference_layout": reference_layout} if reference_layout else {}
                        made = footage.render(film, script, voice, clips, channel_label=brief.channel_label,
                                              agent=agent, style=brief.style, log=log, **layout_options)
                    else:
                        made = direct.render(film, lead=brief.agent, brief_text=direct.brief_markdown(
                            brief.model_dump(), script, voice, style, notes.read_text(encoding="utf-8"),
                            {"cues": script_scenes.cues(script, voice)} if script["lines"] else None), log=log)
                    # film/final.mp4(목소리+효과음)는 그대로 두고, 실제 음원 BGM을 깐 완성본을 output에 씁니다(수정 때 다시 섞음).
                    track = music.finish(*composed, project.root.name, log=log) if composed else None
                    if brief.audio_mode == "source":
                        part = final.with_name("final.source.mp4")
                        shutil.copyfile(made, part)
                        part.replace(final)
                        chosen = {"mode": "source", "track": None}
                    else:
                        mix_options = {"music_only": brief.audio_mode == "music", "keep_video_length": True} if locked_duration else {}
                        chosen = bgm.apply(made, final, script.get("mood"), fallback=fallback_mood,
                                           track=str(track) if track else None, log=log, **mix_options)
                    if track and chosen.get("track"):
                        chosen.update(generated=True, name="ACE-Step 맞춤 BGM")
                    setattr(state, "film_bgm", chosen)
                    setattr(state, "film_timeline_rendered", None)
                    setattr(state, "film_timeline_captions", None)
                    setattr(state, "film_timeline_narration_muted", None)

            _publish(project, manager, state, script, voice, style, found, final)
            try:   # YouTube 설명란 문구(훅·요약·핵심 정리·해시태그). 실패해도 영상은 완성으로 둡니다.
                from speedcut.film import youtube_copy

                youtube_copy.write(project, log=log)
            except Exception as exc:
                log(f"YouTube 설명란 문구를 쓰지 못했습니다(업로드 페이지에서 다시 쓸 수 있음): {str(exc)[:120]}")
            if redo:
                setattr(state, "film_redo", None)
            manager.finish(state)
            log(f"완성: {final}")
            notify.film_finished(project.root.name, script.get("title") or brief.title, final,
                                 minutes=round((time.monotonic() - started) / 60))
        except BaseException as exc:
            manager.blocked(state, exc)
            notify.film_failed(project.root.name, state.title_hint or project.root.name, str(exc) or type(exc).__name__)
            raise


def render_timeline(project: Project, expected: str) -> None:
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        draft = timeline.prepare(project, state)
        timeline.require_revision(draft, expected)
        script = _read(project.work / "film_script.json")
        voice = _read(project.work / "film_voice.json")
        found = project.work / "film_research.json"
        layout = ((_read(found).get("edit_reference") or {}).get("analysis") or {}).get("layout")
        final = project.output / "final.mp4"
        film = project.root / "film"
        outputs = [final, *(film / name for name in ("shots.json", "CREDITS", "CREDITS_PUBLIC.md"))]
        log = _log(manager)
        started = time.monotonic()
        edit = timeline.Edit.model_validate(draft["edit"])
        render_key = ["manual-timeline", expected]
        if not edit.ranking:
            render_key.extend([footage.FRAME_VERSION, state.model_extra["film_brief"].get("framing", "center")])
        if edit.ranking:
            render_key.append(ranking.OVERLAY_VERSION)
        manager.begin(state, {"timeline": expected})
        try:
            if (state.model_extra.get("film_brief") or {}).get("concat_editable"):
                _render_concat_initial(project, manager, state, draft, force=False, log=log)
                manager.finish(state)
                return
            with manager.step(state, RENDER, data_hash(render_key), outputs) as cached:
                if not cached:
                    voice, chosen = timeline.render(project, state, draft, script, voice, layout, log=log)
                    setattr(state, "film_bgm", chosen)
            voice["timeline_captions"] = ranking.captions(edit) if edit.ranking else timeline.cues(edit)
            voice["narration_muted"] = edit.narration_muted
            _publish(project, manager, state, script, voice, "순위 쇼츠" if edit.ranking else "실사 클립 쇼츠", found, final)
            setattr(state, "film_timeline_rendered", expected)
            setattr(state, "film_timeline_captions", voice["timeline_captions"])
            setattr(state, "film_timeline_narration_muted", edit.narration_muted)
            manager.finish(state)
            log(f"타임라인 렌더 완료: {final}")
            notify.film_finished(project.root.name, script["title"], final, minutes=round((time.monotonic() - started) / 60))
        except BaseException as error:
            manager.blocked(state, error)
            raise


def _concat_key(state, draft):
    key = ["concat", timeline.revision(draft)]
    if not timeline.brief_ranking(state):
        key.extend([footage.FRAME_VERSION, state.model_extra["film_brief"].get("framing", "center")])
    return data_hash(key)


def _render_concat_initial(project, manager, state, draft, *, force, log):
    from speedcut.film import concat_footage

    key = _concat_key(state, draft)
    outputs = [project.output / "final.mp4", concat_footage.directory(project) / "current.json"]
    with manager.step(state, RENDER, key, outputs, force=force) as cached:
        if not cached:
            concat_footage.initial(project, state, draft, log=log)
    _publish_concat(project, manager, state, concat_footage.current(project))


def _has_concat_background(project, state):
    path = project.root / "film" / "concat-visual.mp4"
    return path.is_file() and file_hash(path) == _extra(state, "film_concat_visual", {}).get("sha256")


def _render_animation_concat(project, manager, state, brief, script, voice, style, notes, *, force, log, refresh=None):
    from speedcut.film import concat_footage, script_audio_patch

    film = project.root / "film"
    clean = film / "concat-visual.mp4"
    timing_path = film / script_scenes.TIMING_FILE
    # Preserve animation caches created before per-project reasoning was available.
    ignored = {"broll_refs"} if brief.reasoning_effort != "auto" else {"broll_refs", "reasoning_effort"}
    inputs = data_hash([brief.model_dump(exclude=ignored), script, voice, style, file_hash(notes)])
    reusable = _has_concat_background(project, state)
    saved = _read(timing_path) if timing_path.is_file() else {}
    manifest = saved.get("timing") if reusable and saved.get("input") == inputs and not force else None
    if manifest is None:
        manifest = {"cues": script_scenes.cues(script, voice)}
    original_timing = (refresh or {}).get("animation_timing")
    if refresh and original_timing and reusable:
        manifest = script_scenes.plan(original_timing, refresh["original"], script, voice,
                                      refresh["positions"], style=style, log=log)
    key = data_hash(["concat-animation-v2", inputs, manifest])
    outputs = [project.output / "final.mp4", concat_footage.directory(project) / "current.json", clean, timing_path]
    if refresh and original_timing and reusable and timing_path.is_file() and not force:
        if result := script_audio_patch.apply(project, refresh["original"], script, voice, log=log):
            manifest = original_timing
            key = data_hash(["concat-animation-v2", inputs, manifest])
            atomic_text(timing_path, json_text({"input": inputs, "timing": manifest}))
            with manager.step(state, RENDER, key, outputs, force=True):
                pass
            _publish_concat(project, manager, state, result)
            return
    with manager.step(state, RENDER, key, outputs, force=force) as cached:
        if not cached:
            visual = _extra(state, "film_concat_visual", {})
            reuse_layout = reusable and manifest.get("reuse_layout")
            if not (reusable and (visual.get("input_hash") == key or reuse_layout)):
                direct.render(film, lead=brief.agent, brief_text=direct.brief_markdown(
                    brief.model_dump(), script, voice, style, notes.read_text(encoding="utf-8"), manifest),
                    log=log, concat_visual=True)
                if not clean.is_file() or clean.stat().st_size < 10_000:
                    raise ProjectError("Concat 합성에 사용할 배경 영상이 없거나 너무 짧습니다.")
                setattr(state, "film_concat_visual", {"input_hash": key, "sha256": file_hash(clean)})
                manager.save(state)
            else:
                log("저장된 애니메이션 배경 영상을 사용합니다.")
                setattr(state, "film_concat_visual", {"input_hash": key, "sha256": file_hash(clean)})
            if manifest.get("scene_patch"):
                script_scenes.render(project, brief, script, voice, style, notes.read_text(encoding="utf-8"), manifest, log=log)
            fallback = "뉴스" if brief.format == "news" else "테크"
            prior_track = project.work / "music/track.wav"
            previous_mix = _extra(state, "film_bgm", {})
            generated = bool(reuse_layout and previous_mix.get("generated") and prior_track.is_file())
            keep_silent = reuse_layout and bool(concat_footage.current(project)) and not previous_mix
            track = prior_track if generated else None
            if track is None and reuse_layout and previous_mix.get("name"):
                track = next((path for library in bgm.tracks().values() for path in library
                              if path.stem == previous_mix["name"]), None)
            if track is None and not keep_silent:
                track = bgm.pick(script.get("mood"), fallback)
            if track is None and not keep_silent:
                folder = project.work / "music"
                ask = music.plan(script, voice, fallback)
                track = music.finish(folder, music.start(folder, ask, project.root.name, log=log),
                                     project.root.name, log=log)
                generated = track is not None
            if track:
                setattr(state, "film_bgm", {"track": str(track), "name": track.stem, "generated": generated})
            concat_footage.animation(project, script, voice, manifest, track, log=log)
            atomic_text(timing_path, json_text({"input": inputs, "timing": manifest}))
    _publish_concat(project, manager, state, concat_footage.current(project))


def _publish_concat(project, manager, state, result):
    draft = timeline.prepare(project, state) if timeline.eligible(state) else {}
    voice = _read(project.work / "film_voice.json")
    voice["timeline_captions"] = result["captions"]
    voice["narration_muted"] = result["narration_muted"]
    if result["has_music"]:
        previous = _extra(state, "film_bgm", {}) if not draft else {}
        music = {"track": "Concat", "name": draft.get("bed_label") or previous.get("name"),
                 "generated": draft.get("bed_generated", previous.get("generated", False))}
    else:
        music = {}
    setattr(state, "film_bgm", music)
    setattr(state, "film_timeline_rendered", result["version"])
    setattr(state, "film_timeline_captions", result["captions"])
    setattr(state, "film_timeline_narration_muted", result["narration_muted"])
    script = _read(project.work / "film_script.json")
    style = (script.get("styles") or ["실사 클립 쇼츠"])[0]
    _publish(project, manager, state, script, voice, style,
             project.work / "film_research.json", project.output / "final.mp4")


def render_concat(project: Project, expected: str, worker: str, *, source: str | None = None,
                  editor=None, local_revision=None, cached=False) -> None:
    from speedcut.film import concat_footage

    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        log = _log(manager)
        if timeline.eligible(state):
            key = _concat_key(state, timeline.prepare(project, state))
        else:
            key = state.steps[RENDER].input_hash
        outputs = [project.output / "final.mp4", concat_footage.directory(project) / "current.json"]
        if not timeline.eligible(state):
            outputs.append(project.root / "film" / "concat-visual.mp4")
        manager.begin(state, {"concat": source or expected})
        try:
            with manager.step(state, RENDER, key, outputs, force=True):
                result = concat_footage.rerender(project, expected, worker, log=log, source=source,
                                                 editor=editor, local_revision=local_revision, cached=cached)
            _publish_concat(project, manager, state, result)
            manager.finish(state)
            log(f"Concat 영상 새 버전 저장 · {result['duration']:.2f}초")
        except BaseException as error:
            manager.blocked(state, error)
            raise


def render_openfilm(project: Project, expected: str) -> None:
    from speedcut.film import openfilm

    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        from speedcut.film import concat_footage
        native = concat_footage.current(project)
        checkpoints = ("film_script.json", "film_voice.json", "film_research.json")
        if openfilm.is_movie(project) or (native and not all((project.work / name).is_file() for name in checkpoints)):
            # Finished exports can predate the film pipeline and have no script or voice checkpoints.
            openfilm.require_revision(openfilm.edit_folder(project), expected)
            log = _log(manager)
            manager.begin(state, {**(state.run_options or {}), "openfilm": expected})
            try:
                openfilm.render(project, expected, log=log)
                if dub := state.model_extra.get("dub"):
                    dub["output"] = "final"
                setattr(state, "film_timeline_rendered", expected)
                manager.finish(state)
                log("OpenFilm 최종 렌더 완료 · 이전 영상은 output/prev에 보관했습니다.")
            except BaseException as error:
                manager.blocked(state, error)
                raise
            return
        if not native and (state.model_extra.get("film_brief") or {}).get("concat_editable"):
            raise ProjectError("먼저 Concat 편집 프로젝트를 완성해 주세요.")
        openfilm.require_revision(openfilm.edit_folder(project), expected)
        script = _read(project.work / "film_script.json")
        voice = _read(project.work / "film_voice.json")
        found = project.work / "film_research.json"
        final = project.output / "final.mp4"
        film = project.root / "film"
        outputs = [final] if native else [final, *(film / name for name in ("shots.json", "CREDITS", "CREDITS_PUBLIC.md"))]
        log = _log(manager)
        started = time.monotonic()
        manager.begin(state, {"openfilm": expected})
        try:
            with manager.step(state, RENDER, data_hash(["openfilm-studio", expected]), outputs, force=True):
                result = openfilm.render(project, expected, log=log)
                if not native:
                    catalog = timeline.assets(state)
                    assets = dict.fromkeys(shot["asset"] for shot in result["shots"])
                    footage._write_credits(film, (catalog[key] for key in assets if key in catalog), result["shots"])
            voice["timeline_captions"] = result["captions"]
            voice["narration_muted"] = result["narrationMuted"]
            draft = {} if native else timeline.read(timeline.directory(project) / "draft.json")
            music_info = {"track": "OpenFilm", "name": draft.get("bed_label", ""),
                          "generated": draft.get("bed_generated", False)} if result["music"] else {}
            setattr(state, "film_bgm", music_info)
            style = (script.get("styles") or ["실사 클립 쇼츠"])[0]
            _publish(project, manager, state, script, voice, style, found, final)
            setattr(state, "film_timeline_rendered", expected)
            setattr(state, "film_timeline_captions", voice["timeline_captions"])
            setattr(state, "film_timeline_narration_muted", voice["narration_muted"])
            manager.finish(state)
            log(f"OpenFilm 최종 렌더 완료: {final}")
            notify.film_finished(project.root.name, script["title"], final,
                                 minutes=round((time.monotonic() - started) / 60))
        except BaseException as error:
            manager.blocked(state, error)
            raise


def _publish(project: Project, manager: StateManager, state, script: dict, voice: dict, style: str, found,
             final, *, force: bool = False) -> None:
    """자막, 제목·설명, 출처·라이선스를 결과물로 냅니다. 출처는 설명 끝에도 붙여 그대로 올릴 수 있게 합니다."""
    film = project.root / "film"
    captions = project.output / "final.srt"
    metadata = project.output / "metadata.md"
    credits = project.output / "credits.txt"
    made_credits = film / "CREDITS"
    audio_mode = voice.get("audio_mode", "narration")
    narration_muted = audio_mode == "narration" and bool(voice.get("narration_muted"))
    manual_captions = voice.get("timeline_captions")
    has_captions = bool(manual_captions) if manual_captions is not None else audio_mode == "narration"
    outputs = ([captions] if has_captions else []) + [metadata] + ([credits] if made_credits.is_file() else [])
    key = data_hash([file_hash(final), file_hash(project.work / "film_script.json"),
                     voice.get("cues"), manual_captions, audio_mode,
                     file_hash(made_credits) if made_credits.is_file() else None,
                     file_hash(film / "CREDITS_PUBLIC.md") if (film / "CREDITS_PUBLIC.md").is_file() else None,
                     *(["narration-muted"] if narration_muted else [])])
    with manager.step(state, PUBLISH, key, outputs, force=force) as cached:
        if cached:
            return
        made_srt = film / "final.srt"
        if not has_captions:
            captions.unlink(missing_ok=True)
        elif manual_captions is not None:
            atomic_text(captions, _srt([{"start": row["start_frame"] / footage.FPS, "end": row["end_frame"] / footage.FPS,
                                       "text": row["caption"]} for row in manual_captions]))
        elif "cues" in voice:
            atomic_text(captions, _srt([{"start": row["start_frame"] / footage.FPS, "end": row["end_frame"] / footage.FPS,
                                       "text": row["caption"]} for row in voice["cues"]]))
        elif made_srt.is_file():
            shutil.copyfile(made_srt, captions)
        else:
            atomic_text(captions, _captions(script, voice["durations"]))
        sources = "\n".join(f"- {row['title']} · {row['url']}" for row in _read(found)["sources"])
        live_action = _extra(state, "film_brief", {}).get("presentation") == "footage"
        format_label = ("순위 쇼츠" if _extra(state, "film_brief", {}).get("ranking") else "실사 클립 쇼츠") if live_action else f"{style} (lemo-opuscar)"
        disclosure = ("이 영상은 편집한 영상 클립과 AI 합성 음성을 사용했습니다." if live_action
                      else "이 영상은 AI로 만든 애니메이션과 합성 음성을 사용했습니다.")
        music_info = _extra(state, "film_bgm", {})
        if narration_muted:
            audio_label = "배경 음악만" if music_info.get("track") else "무음"
        else:
            audio_label = ({"source": "원본 소리", "music": "배경 음악만"}.get(audio_mode)
                           or narrator.label(voice["voice"]))
        if audio_mode != "narration" or narration_muted:
            disclosure = ("이 영상은 편집한 원본 영상 클립을 사용했습니다." if live_action
                          else "이 영상은 AI로 만든 애니메이션을 사용했습니다.")
        if music_info.get("generated"):
            disclosure += " 배경 음악은 AI(ACE-Step)로 만들었습니다."
        text = (f"# {script['title']}\n\n{script['logline']}\n\n"
                f"스타일: {format_label} · 오디오: {audio_label}\n\n"
                f"## 참고한 자료\n{sources}\n\n{disclosure}\n")
        public = film / "CREDITS_PUBLIC.md"   # 설명란에 그대로 올릴 시청자용 출처 표기(제작 AI가 씀)
        if public.is_file():
            shutil.copyfile(public, project.output / "credits_public.txt")
        if made_credits.is_file():
            body = made_credits.read_text(encoding="utf-8", errors="replace").strip()
            shutil.copyfile(made_credits, credits)
            text += f"\n## 출처·라이선스\n(영상 설명란에 함께 올려 주세요. CC BY 자료는 출처 표기가 필요합니다.)\n\n{body}\n"
        atomic_text(metadata, text)


def republish(project: Project) -> None:
    """영상은 그대로 두고 완성 단계(자막·설명·출처)만 다시 만듭니다."""
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        if state.mode != "film" or state.steps.get(RENDER) is None or state.steps[RENDER].status != "DONE":
            raise ProjectError("애니메이션이 끝난 FILM 프로젝트에서만 다시 만들 수 있습니다.")
        script = _read(project.work / "film_script.json")
        voice = _read(project.work / "film_voice.json")
        if state.model_extra.get("film_timeline_rendered"):
            voice["timeline_captions"] = state.model_extra["film_timeline_captions"]
            voice["narration_muted"] = state.model_extra.get("film_timeline_narration_muted", False)
        _publish(project, manager, state, script, voice, next(iter(script["styles"]), "실사 클립 쇼츠"), project.work / "film_research.json",
                 project.output / "final.mp4", force=True)
        manager.save(state)


def script_editable(state) -> bool:
    script = state.steps.get(SCRIPT)
    return (state.mode == "film" and not _extra(state, "dub", None) and script is not None and script.status == "DONE"
            and not _extra(state, "film_brief", {}).get("ranking"))


def script_needs_staging(state) -> bool:
    return state.status == "RUNNING" or RENDER in state.steps or state.status == "DONE"


def script_pending_path(project: Project):
    return project.work / "film_script_edit.json"


@contextmanager
def _script_edit_lock(project: Project):
    path = project.work / ".script-edit.lock"
    if path.is_symlink():
        raise ProjectError("대본 수정 잠금 파일을 확인해 주세요.")
    with path.open("a") as lock:
        filelock.lock(lock)
        yield


def stage_script(project: Project, edit: ScriptEdit) -> None:
    manager = StateManager(project)
    target = script_pending_path(project)
    with _script_edit_lock(project):
        state = manager.load()
        if not script_editable(state):
            raise ProjectError("대본이 완료된 뒤 편집할 수 있습니다.")
        path = project.asset(SCRIPT_FILE)
        source = file_hash(path)
        pending = _read(target) if target.is_file() else None
        if pending and source in (pending["source"], pending.get("applied")):
            if pending.get("applying"):
                raise ProjectError("바뀐 대본을 반영 중입니다. 잠시 뒤 결과를 확인해 주세요.")
            original, revision = pending["script"], pending["revision"]
        else:
            original, revision = _read(path), source
            pending = None
        if edit.revision != revision:
            raise ProjectError("대본 버전이 바뀌었습니다. 최신 대본을 다시 열어 주세요.")
        draft, positions = _edit_script_payload(project, state, original, edit)
        if draft == original:
            return
        mapped = positions if not pending else {int(old): positions[current] for old, current in pending["positions"].items()
                                                 if current in positions}
        atomic_text(target, json_text({"source": source, "revision": data_hash(draft), "script": draft,
                                       "positions": mapped}))
    manager.event("live_log", message="대본 수정안을 저장했습니다. 앞서 진행 중인 작업이 끝나면 반영합니다.")


def apply_staged_script(project: Project) -> None:
    with project.locked():
        pending = script_pending_path(project)
        with _script_edit_lock(project):
            if not pending.is_file():
                return
            manager = StateManager(project)
            state = manager.load()
            draft = _read(pending)
            path = project.asset(SCRIPT_FILE)
            revision = file_hash(path)
            if not script_editable(state) or revision not in (draft["source"], draft.get("applied")):
                raise ProjectError("제작 중 대본이 다시 만들어졌습니다. 최신 대본을 열고 변경을 다시 저장해 주세요.")
            brief = Brief.model_validate(_extra(state, "film_brief", {}))
            review_again = not brief.autopilot and RENDER not in state.steps
            original = draft.get("original", _read(path))
            _remember_script_voice(project, state, original, revision, brief)
            if brief.concat_editable and brief.presentation == "animation" and "animation_timing" not in draft:
                film = project.root / "film"
                timing = script_scenes.previous_timing(film)
                if timing is None and revision == draft["source"] and _has_concat_background(project, state) and not (film / "scene-patches").exists():
                    try:
                        timing = {"cues": script_scenes.cues(original, _read(project.work / "film_voice.json"))}
                    except (OSError, ValueError, KeyError, ProjectError):
                        pass
                draft["animation_timing"] = timing
            draft["original"] = original
            draft.pop("error", None)
            draft["applying"] = True
            atomic_text(pending, json_text(draft))
        try:
            atomic_text(path, json_text(draft["script"]))
            draft["applied"] = file_hash(path)
            atomic_text(pending, json_text(draft))
            state.steps[SCRIPT].artifacts[SCRIPT_FILE] = draft["applied"]
            state.title_hint = draft["script"]["title"]
            if review_again:
                state.current_step = SCRIPT
                state.status = "WAITING_HUMAN_REVIEW"
                approved = _extra(state, "film_approved", {})
                setattr(state, "film_approved", {key: value for key, value in approved.items()
                                                if key not in (SCRIPT, VOICE, BROLL)})
            manager.save(state)
            if review_again:
                manager.event("step_progress", step=SCRIPT, status=state.status,
                              message="수정한 대본을 저장했습니다. 확인하면 다음 단계가 시작됩니다.")
            else:
                run(project, script_refresh=draft)
        except BaseException as exc:
            draft["applying"] = False
            draft["error"] = str(exc) or type(exc).__name__
            atomic_text(pending, json_text(draft))
            raise
        pending.unlink(missing_ok=True)


def _remember_script_voice(project: Project, state, script: dict, revision: str, brief: Brief) -> None:
    checkpoint = state.steps.get(VOICE)
    take = project.work / "film_voice.json"
    folder = project.root / "film" / "voice"
    if not checkpoint or checkpoint.status != "DONE" or (folder / "reuse.json").is_file():
        return
    try:
        frames = None
        if brief.presentation == "footage" and (brief.duration_mode == "source"
                or any(row.get("linked_source") for row in _extra(state, "film_clips", []))):
            clips = _read(project.work / "film_research.json")["clips"]
            choices = _extra(state, "film_clip_choices", None)
            if choices is not None:
                clips = [clip for clip in clips if clip["id"] in choices]
            frames = sum(length for _, length in footage.source_timeline(clips, trim_to_speech=bool(brief.narration_text)))
        if checkpoint.input_hash == _voice_key(revision, brief, frames) and checkpoint.artifacts.get("work/film_voice.json") == file_hash(take):
            narrator.remember({**script, "format": brief.format}, folder, brief.voice, _read(take))
    except (OSError, KeyError, ValueError, ProjectError):
        # A legacy take without verified audio can be generated again on approval.
        return


def _edit_script_payload(project, state, original, edit, closing=None):
    script = original.copy()
    brief = Brief.model_validate(_extra(state, "film_brief", {}))
    ending = script.get("ending_line_id")
    if not ending and script["lines"]:
        last = script["lines"][-1]
        if writer.squeeze_text(last["narration"]) == writer.squeeze_text(writer.ENDING):
            ending = last["id"]
    editable_lines = edit.lines
    if brief.audio_mode == "narration" and not editable_lines:
        raise ProjectError("내레이션을 한 줄 이상 남겨 주세요.")
    if brief.audio_mode != "narration" and editable_lines:
        raise ProjectError("내레이션을 추가하려면 오디오 방식을 내레이션으로 바꿔 주세요.")
    saved_lines = {line["id"]: line for line in script["lines"]}
    positions = {row.id: index for index, row in enumerate(editable_lines, 1) if row.id is not None}
    if len(positions) != sum(row.id is not None for row in editable_lines) or positions.keys() - saved_lines.keys():
        raise ProjectError("수정할 대본 줄을 다시 확인해 주세요.")
    source_update = any(row.source_ids and row.source_ids != saved_lines.get(row.id, {}).get("source_ids") for row in editable_lines)
    research_path = project.work / "film_research.json"
    research = _read(research_path) if (source_update or closing) and research_path.is_file() else {}
    sources = {row["id"] for row in research.get("sources", []) if row.get("id")}
    lines = []
    for index, row in enumerate(editable_lines, 1):
        saved = saved_lines.get(row.id, {})
        old_narration = saved.get("narration", "")
        narration = old_narration if row.narration == old_narration.strip() else " ".join(row.narration.split())
        line = {**saved, "id": index, "narration": narration, "caption": row.caption, "visual": row.visual}
        if row.tts is not None and row.tts != saved.get("tts"):
            line["tts"] = narrator.decimal_pronunciation(row.tts or narration)
            line["tts_override"] = bool(row.tts)
        elif narration != old_narration:
            line["tts"] = narrator.decimal_pronunciation(narration)
            line.pop("tts_override", None)
        if row.source_ids and row.source_ids != saved.get("source_ids"):
            if any(key not in sources for key in row.source_ids):
                raise ProjectError(f"{index}번 줄에 선택한 출처를 확인해 주세요.")
            line["source_ids"] = list(dict.fromkeys(row.source_ids))
        lines.append(line)
    if story := script.get("story"):
        turn = positions.get(story.get("turn_line"))
        if turn != story.get("turn_line"):
            script["story"] = {**story, "turn_line": turn}
    if closing:
        if script.get("closing_line_ids") or len(lines) > 22 or [row.id for row in closing] != [len(lines) + 1, len(lines) + 2]:
            raise ProjectError("대본 끝에 새 마무리 두 줄을 붙일 수 있는지 확인해 주세요.")
        if not all(row.visual for row in closing):
            raise ProjectError("마무리의 장면 설명을 적어 주세요.")
        for row in closing:
            line = row.model_dump(exclude={"broll_query"}, exclude_none=True)
            if any(key not in sources for key in row.source_ids):
                raise ProjectError(f"{row.id}번 마무리의 출처를 확인해 주세요.")
            line["narration"] = " ".join(row.narration.split())
            line["tts"] = narrator.decimal_pronunciation(line["narration"])
            lines.append(line)
        writer.check_closing(lines)
    if brief.presentation == "footage" and not brief.ranking and brief.audio_mode == "narration":
        def spoken(rows):
            return [(r["narration"], r.get("tts") or r["narration"]) for r in rows]
        if spoken(lines) != spoken(original["lines"]):
            script["timing"] = "narration"
    script.update(title=" ".join(edit.title.split()), hook_title=edit.hook_title, logline=edit.logline, lines=lines)
    script.pop("ending_line_id", None)
    if brief.audio_mode == "narration" and not edit.edit_ending and ending not in positions and (ending or not script.get("timing")):
        if ending in saved_lines:
            positions[ending] = len(lines) + 1
            lines.append({**saved_lines[ending], "id": positions[ending]})
        else:
            script = writer.append_ending(script)
            lines = script["lines"]
    if ending in positions and positions[ending] == len(lines):
        script["ending_line_id"] = positions[ending]
    if len(lines) > len(saved_lines) + MAX_EDIT_LINES:
        raise ProjectError(f"한 번에 {MAX_EDIT_LINES}줄까지 추가할 수 있습니다.")
    if closing:
        script["closing_line_ids"] = [row.id for row in closing]
    elif closing_ids := script.get("closing_line_ids"):
        remapped = [positions.get(line_id) for line_id in closing_ids]
        body_end = len(lines) - int("ending_line_id" in script)
        if remapped == [body_end - 1, body_end]:
            script["closing_line_ids"] = remapped
        else:
            script.pop("closing_line_ids")
    return script, positions


def save_script(project: Project, edit: ScriptEdit, *, closing: tuple[ScriptClosingLine, ScriptClosingLine] | None = None) -> str:
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        if not script_editable(state) or script_needs_staging(state):
            raise ProjectError("대본·음성을 확인하는 제작 단계에서 대본을 수정할 수 있습니다.")
        path = project.asset(SCRIPT_FILE)
        revision = file_hash(path)
        step = state.steps[SCRIPT]
        if revision != edit.revision or step.artifacts.get(SCRIPT_FILE) != revision:
            raise ProjectError("대본 버전이 바뀌었습니다. 결과 창을 다시 열어 최신 대본을 확인해 주세요.")
        previous = path.read_text(encoding="utf-8")
        original = json.loads(previous)
        brief = Brief.model_validate(_extra(state, "film_brief", {}))
        script, _ = _edit_script_payload(project, state, original, edit, closing)
        if script == original:
            return revision

        _remember_script_voice(project, state, original, revision, brief)
        for stage in (VOICE, BROLL):
            state.steps.pop(stage, None)
        setattr(state, "film_approved", {key: value for key, value in _extra(state, "film_approved", {}).items()
                                        if key not in {SCRIPT, VOICE, BROLL}})
        state.title_hint = script["title"]
        state.current_step = SCRIPT
        state.status = "WAITING_HUMAN_REVIEW"
        state.last_error = None
        atomic_text(path, json_text(script))
        try:
            revision = file_hash(path)
            step.artifacts[SCRIPT_FILE] = revision
            manager.save(state)
        except OSError:
            atomic_text(path, previous)
            raise
        manager.event("step_progress", step=SCRIPT, status=state.status, message="수정한 대본을 저장했습니다. 확인하면 다음 단계가 시작됩니다.")
        return revision


def approve(project: Project, clip_ids: list[str] | None = None, *, script_revision: str | None = None) -> None:
    """단계별 확인 모드에서 지금 멈춘 단계를 확인 처리하고 다음 단계로 갑니다."""
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        step = VOICE if state.current_step == BROLL else state.current_step
        if state.status != "WAITING_HUMAN_REVIEW" or step not in REVIEW:
            raise ProjectError("확인을 기다리는 단계가 없습니다.")
        if script_revision and (step != SCRIPT or file_hash(project.asset(SCRIPT_FILE)) != script_revision):
            raise ProjectError("대본 버전이 바뀌었습니다. 최신 대본을 확인한 뒤 승인해 주세요.")
        if clip_ids is not None:
            if step != RESEARCH or _extra(state, "film_brief", {}).get("presentation") != "footage":
                raise ProjectError("자료 조사 단계에서만 클립을 고를 수 있습니다.")
            assets = _read(project.work / "film_research.json").get("clips", [])
            if set(clip_ids) - {row["id"] for row in assets}:
                raise ProjectError("자료 목록에서 클립을 다시 골라 주세요.")
            if any(row.get("linked_source") and row["id"] not in clip_ids for row in assets):
                raise ProjectError("영역을 지정한 원본 영상은 쇼츠에 포함해야 합니다.")
            if _extra(state, "film_brief", {}).get("duration_mode") == "source":
                footage.source_timeline([row for row in assets if row["id"] in clip_ids],
                                        trim_to_speech=bool(_extra(state, "film_brief", {}).get("narration_text")))
            setattr(state, "film_clip_choices", list(dict.fromkeys(clip_ids)))
        approved = dict(_extra(state, "film_approved", {}))
        approved[step] = state.steps[step].input_hash
        setattr(state, "film_approved", approved)
        state.status = "READY"
        manager.save(state)
        manager.event("live_log", message=f"{REVIEW[step]} 확인 완료 · 다음 단계로 갑니다.")
    run(project)


def redo(project: Project, step: str, request: str | None = None, voice: str | None = None, *,
         audio_mode: AudioMode | None = None, source_range: Literal["selected", "full"] | None = None) -> None:
    """한 단계를 (요청을 반영해) 다시 만듭니다. 뒤 단계는 바뀐 입력에 따라 다시 만들어집니다."""
    if step not in REVIEW:
        raise ProjectError("다시 만들 수 있는 단계는 자료 조사·대본·음성입니다.")
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        if state.mode != "film" or state.status == "RUNNING":
            raise ProjectError("지금은 다시 만들 수 없습니다.")
        brief = Brief.model_validate(_extra(state, "film_brief", {}))
        if audio_mode or source_range:
            if brief.presentation != "footage":
                raise ProjectError("원본 구간과 오디오 방식은 실사 클립 쇼츠에서 바꿀 수 있습니다.")
            clips = _extra(state, "film_clips", [])
            if source_range == "full":
                clips = [{**clip, "start": 0., "end": clip["duration"]} for clip in clips]
            if source_range or audio_mode in {"source", "music"}:
                footage.source_timeline(clips)
                brief.duration_mode = "source"
                brief.find_clips = False
                setattr(state, "film_clips", clips)
            if audio_mode:
                brief.audio_mode = audio_mode
            setattr(state, "film_brief", brief.model_dump())
        if state.status == "DONE" and brief.presentation == "footage":
            final = project.output / "final.mp4"
            if final.is_file():
                archive = project.output / "prev"
                project.mkdir(archive)
                suffix = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
                shutil.copyfile(final, archive / f"final-{suffix}.mp4")
        requests = dict(_extra(state, "film_requests", {}))
        if request and request.strip():
            requests[step] = request.strip()[:1000]
        setattr(state, "film_requests", requests)
        if voice and step == VOICE:
            if not narrator.known(voice):
                raise ProjectError("목소리를 다시 골라 주세요.")
            brief = dict(state.model_extra.get("film_brief") or {})
            brief["voice"] = voice
            setattr(state, "film_brief", brief)
        setattr(state, "film_redo", step)
        if step == RESEARCH and _extra(state, "film_brief", {}).get("presentation") == "footage":
            setattr(state, "film_clip_choices", None)
        state.status = "READY"
        manager.save(state)
        manager.event("live_log", message=f"{REVIEW[step]}를 다시 만듭니다" + (f" · 요청: {request.strip()[:120]}" if request else ""))
    run(project)


def revise(project: Project, request: str) -> None:
    """완성된 영상을 말로 수정합니다. Claude가 요청한 부분만 고쳐 다시 렌더하고, 이전 영상은 보관합니다."""
    request = (request or "").strip()
    if not request:
        raise ProjectError("수정할 내용을 적어 주세요.")
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        render = state.steps.get(RENDER)
        if state.mode != "film" or render is None or render.status != "DONE":
            raise ProjectError("완성된 애니메이션이 있어야 수정할 수 있습니다.")
        log = _log(manager)
        manager.begin(state, {"revise": request[:200]})
        revisions = list(_extra(state, "film_revisions", []))
        number = len(revisions) + 1
        final = project.output / "final.mp4"
        keep = project.output / "prev" / f"final-v{number}.mp4"
        keep.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(final, keep)
        entry = {"n": number, "request": request[:1000], "at": datetime.now(timezone.utc).isoformat(), "before": keep.name}
        title = _read(project.work / "film_script.json").get("title") or project.root.name
        started = time.monotonic()
        notify.film_started(project.root.name, title, revise=request)
        try:
            log(f"수정 {number} · {request[:120]}")
            film = project.root / "film"
            script = _read(project.work / "film_script.json")
            voice = _read(project.work / "film_voice.json")
            with manager.step(state, RENDER, data_hash([render.input_hash, number, request]), [final], force=True):
                agent = (state.model_extra.get("film_brief") or {}).get("agent") or "claude"
                request += "\n\n본편 장면과 모션 그래픽으로 구성하세요. 외부 사진·영상과 기사 캡처를 삽입하지 마세요."
                with reasoning.use(agent, state.film_brief.get("reasoning_effort")):
                    made = direct.revise(film, request, log=log, lead=agent)
                previous_bgm = _extra(state, "film_bgm", {}) or {}
                setattr(state, "film_bgm", bgm.apply(made, final, previous_bgm.get("mood"), track=previous_bgm.get("track"), log=log))
            _publish(project, manager, state, script, voice, script["styles"][0],
                     project.work / "film_research.json", final, force=True)
            revisions.append({**entry, "status": "done"})
            setattr(state, "film_revisions", revisions)
            manager.finish(state)
            log(f"수정 {number} 완료 · 이전 영상은 output/prev/{keep.name}에 보관했습니다.")
            notify.film_finished(project.root.name, title, final, minutes=round((time.monotonic() - started) / 60), revise=True)
        except BaseException as exc:
            revisions.append({**entry, "status": "failed", "error": str(exc)[:300]})
            setattr(state, "film_revisions", revisions)
            manager.blocked(state, exc)
            notify.film_failed(project.root.name, title, str(exc) or type(exc).__name__)
            raise


def project_id(title: str, index: int = 0) -> str:
    """프로젝트 ID: 제목의 영문·숫자 부분 + 날짜·시간(+순번). 한글만 있으면 film-…"""
    import re
    import unicodedata

    ascii_part = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode().lower()
    ascii_part = re.sub(r"[^a-z0-9]+", "-", ascii_part).strip("-")[:40].strip("-")
    if not re.search(r"[a-z]", ascii_part):
        ascii_part = "film"
    stamp = datetime.now().strftime("%y%m%d-%H%M%S")
    return f"{ascii_part}-{stamp}" + (f"-{index}" if index else "")


def create_batch(home, items: list[dict], settings: dict) -> list[str]:
    """고른 기획 아이템마다 애니메이션 프로젝트를 만듭니다(실행은 run_batch가 순서대로)."""
    from speedcut import renderq
    from speedcut.film import ideas

    labels = ideas.categories(home)
    if any(row["category"] not in labels and row["category"] != "competitor" for row in items):
        raise ProjectError("지원하지 않는 기획 소재입니다.")
    made = []
    for index, row in enumerate(items, 1):
        item, category = row["item"], row["category"]
        kind = ideas.format_of(category, item)
        # 길이·목소리를 "auto"로 두면 AI 판단을 따릅니다: 길이는 Grok이 고른 값, 목소리는 고른 엔진의 기본
        # (Voice Studio면 첫 프로필, ElevenLabs면 토막 뉴스는 Jisoo).
        seconds = settings.get("seconds")
        seconds = ideas.seconds_of(category, item) if seconds in (None, "auto", 0) else int(seconds)
        if seconds > 180:
            kind = "explainer"
        voice = settings.get("voice")
        engine = settings.get("engine") if settings.get("engine") in narrator.ENGINES else "voicestudio"
        if voice in (None, "", "auto"):
            voice = narrator.news_voice(engine) if kind == "news" else narrator.default_voice(engine)
        brief = Brief(title=item["title"], topic=ideas.topic_of(item),
                      link=(item.get("reference") or {}).get("url"), style=settings.get("style") or "auto",
                      aspect=settings.get("aspect") or "9:16", seconds=seconds, voice=voice, format=kind,
                      concat_editable=renderq.enabled(),
                      autopilot=settings.get("autopilot", True) is not False,
                      reasoning_effort=settings.get("reasoning_effort", "auto"),
                      agent=settings.get("agent") if settings.get("agent") in ("claude", "codex") else "claude")
        slot = index
        root = home / "projects" / project_id(item["title"], slot)
        while root.exists() or root.is_symlink():
            slot += 1
            root = home / "projects" / project_id(item["title"], slot)
        project = Project(root)
        initialize(project, brief)
        manager = StateManager(project)
        state = manager.load()
        setattr(state, "film_idea", {**item, "category": category, "category_label": labels.get(category)})
        manager.save(state)
        made.append(project.root.name)
    for category in labels.keys() & {row["category"] for row in items}:
        ideas.mark_used(category, [row["item"]["title"] for row in items if row["category"] == category], home=home)
    return made


def run_batch(projects: list[Project], *, log=print) -> None:
    """기획에서 고른 프로젝트들을 하나씩 순서대로 만듭니다. 하나가 실패하거나 확인을 기다려도 다음으로 넘어갑니다."""
    for number, project in enumerate(projects, 1):
        print(f"[{number}/{len(projects)}] {project.root.name}", flush=True)
        try:
            run(project)
        except Exception as exc:  # 한 영상의 실패가 다른 영상 제작을 막지 않게 합니다.
            print(f"[{number}/{len(projects)}] 실패: {str(exc)[:200]}", flush=True)
    print("기획 일괄 생성 끝", flush=True)


def resume(project: Project) -> None:
    run(project)
