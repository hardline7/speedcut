"""GEN render orchestration."""

from dataclasses import asdict, dataclass
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from speedcut import audio, quality, subs, video
from speedcut.core.state_manager import InputAsset, ProjectState, StateManager
from speedcut.gen import beats, captions as gen_captions, profiles, sound
from speedcut.gen.assets import resolve_asset
from speedcut.motion import beats as scenes
from speedcut.motion import renderer as graphics
from speedcut.media import ffmpeg, run
from speedcut.project import (
    DELIVERABLES, Project, ProjectError, Scene, Storyboard, atomic_text, data_hash, file_hash,
    json_text,
)
from speedcut.qa import Blocked, Check, Gate, Measurement, Verdict, issues
from speedcut.settings import PREFERENCES, Resolved, capture_preferences, resolve_settings
from speedcut.stt import Recognizer, Transcript, timestamp_errors
from speedcut.timeline import FrameRange, Span


@dataclass(frozen=True)
class SceneInput:
    scene: Scene
    pcm: audio.PCM
    audio_hash: str
    frames: FrameRange
    lead: float = audio.LEAD

    @property
    def speech(self) -> Span:
        start = self.frames.time.start + self.lead
        return Span(start, start + self.pcm.duration)


@dataclass(frozen=True)
class Motion:
    body: str
    css: str
    authored: bool


def render(project: Project, *, flags: dict | None = None, target: str | None = None,
           fake_tts: bool = False, resume: bool = False) -> None:
    if not (project.root / "project.json").is_file():
        raise ProjectError(f"프로젝트를 찾을 수 없습니다. {project.root}")
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        if state.mode != "gen":
            raise ProjectError("GEN 프로젝트가 필요합니다.")
        options = dict(state.run_options) if resume else {
            "flags": {key: value for key, value in (flags or {}).items() if value is not None},
            "target": target, "fake_tts": fake_tts, "target_pending": bool(target),
        }
        state.current_step = "gen_prepare"
        manager.begin(state, options)
        gate = None
        try:
            original = project.snapshot_original()
            storyboard = project.load_storyboard()
            target = options.get("target")
            if target and target not in {scene.id for scene in storyboard.scenes}:
                raise ProjectError(f"스토리보드에 없는 씬입니다. {target}")
            flags = dict(options.get("flags") or {})
            profile = flags.pop("profile", None) or storyboard.profile
            if profile:
                portrait = profile in {"shorts", "reels"}
                flags.update(vertical=portrait, width=1080 if portrait else 1920,
                             height=1920 if portrait else 1080)
            capture_preferences(project)
            resolved = resolve_settings(project, storyboard_style=storyboard.style, flags=flags)
            from speedcut.memory import record_use

            sources = dict(resolved.sources)
            if storyboard.voice or storyboard.voice_profile or all(scene.voice or scene.voice_profile for scene in storyboard.scenes):
                sources.pop("voice", None)
            record_use(project, sources)
            state.render_profile = profile or "longform"
            state.resolution = resolved.settings.size
            state.aspect_ratio = "9:16" if state.resolution[1] > state.resolution[0] else "16:9"
            gate = Gate(project.output, resolved.preflight)
            state.title_hint = storyboard.topic
            state.ai_generated_assets_used = storyboard.ai_disclosure_required
            state.style_config.style_note_hash = file_hash(project.asset(PREFERENCES))
            manager.register_raw(state, original)
            for line in resolved.warnings:
                print(f"설정 확인 · {line}")
            with TemporaryDirectory(prefix="gen-", dir=project.work) as directory:
                _render(manager, state, storyboard, resolved, original, Path(directory), gate, profile)
            if not quality.unchanged(project, original).passed:
                raise ProjectError("QG-01 실행 중 원본이 변경되었습니다.")
            manager.finish(state)
        except BaseException as exc:
            manager.blocked(state, exc)
            if isinstance(exc, Blocked) and gate:
                gate.write()
                atomic_text(project.work / "09_qa_report.json",
                            json_text(gate.structured(manager.run_id)))
            raise
    print(f"완성 · {project.output / 'final.mp4'}")


def _render(manager: StateManager, state: ProjectState, storyboard: Storyboard,
            resolved: Resolved, original: dict, scratch: Path, gate: Gate, profile: str | None) -> None:
    project = manager.project
    settings = resolved.settings
    target = state.run_options.get("target")
    force_target = bool(state.run_options.get("target_pending"))
    persistent = project.work / "gen_cache"
    project.mkdir(persistent)
    portrait = profile in {"shorts", "reels"}
    prepared_media = _asset_records(storyboard, project)
    inputs = _prepare(manager, state, storyboard, resolved, scratch, persistent, gate, portrait)
    state.inputs = {key: value for key, value in state.inputs.items() if not key.startswith("library:")}
    state.inputs.update({name: InputAsset(path=name, sha256=item[1]) for name, item in prepared_media.items()
                         if name.startswith("library:")})
    recognizer = Recognizer(settings.model, settings.hint)
    plan, document = _choreography(manager, inputs, recognizer, settings.fps, storyboard, profile)
    manager.save(state)
    duration = inputs[-1].frames.time.end
    scope = Span(0, duration)
    if target:
        scope = next(item.frames.time for item in inputs if item.scene.id == target).padded(2, duration)
    hashes = {name: item[1] for name, item in prepared_media.items()}
    clips = _motion(manager, state, inputs, resolved, scratch, scope, target if force_target else None,
                    gate, plan, hashes, storyboard.opening_text or "", portrait)
    state.run_options["target_pending"] = False
    manager.save(state)

    max_chars = storyboard.caption_max_chars or (16 if portrait else subs.MAX_CHARS)
    caption_layout = video.GenCaptionLayout(settings.size, portrait)
    captions = persistent / "cues.json"
    draft_srt = persistent / "final.srt"
    subtitle_key = data_hash([
        4, recognizer.fingerprint, settings.no_period, max_chars, settings.size, portrait, storyboard.caption_style,
        [(item.audio_hash, item.lead, asdict(item.frames), item.scene.narration, item.scene.caption,
          item.scene.caption_style) for item in inputs],
    ])
    with manager.step(state, "gen_captions", subtitle_key,
                      [captions, draft_srt, project.work / "transcript.json"], gate=gate) as cached:
        if not cached:
            cues, audit, overlays = _subtitles(project, inputs, recognizer, settings.no_period, duration,
                                             gate, max_chars, storyboard.caption_style, caption_layout)
            atomic_text(captions, json_text({
                "display": [asdict(cue) for cue in cues], "spoken": [asdict(cue) for cue in audit],
                "overlays": overlays,
            }))
            atomic_text(draft_srt, subs.srt(cues))
    subtitle_doc = json.loads(captions.read_text(encoding="utf-8"))
    cues = [subs.Cue(**cue) for cue in subtitle_doc["display"]]
    audit = [subs.Cue(**cue) for cue in subtitle_doc["spoken"]]
    manager.event("counter_update", step="gen_captions", counters={"subs": len(cues)})

    bgm = prepared_media[storyboard.bgm.path][0] if storyboard.bgm else _bgm_source(project)
    if storyboard.bgm and storyboard.bgm.start >= duration:
        raise ProjectError("BGM 시작 시각이 영상 길이 밖에 있습니다.")
    effects = sound.effects(storyboard.sfx, document["beats"], duration)
    for item in effects:
        if item.path.is_relative_to(sound.library_root()):
            name = "library:" + item.path.relative_to(sound.library_root()).as_posix()
            state.inputs[name] = InputAsset(path=name, sha256=item.sha256)
            prepared_media[name] = item.path, item.sha256
    audio_key = data_hash([
        2, [(item.audio_hash, item.lead, asdict(item.frames)) for item in inputs],
        (file_hash(bgm), storyboard.bgm.model_dump() if storyboard.bgm else None,
         [(cue.start, cue.speech_end) for cue in audit]) if bgm else None,
        [(item.sha256, item.at, item.gain_db) for item in effects],
    ])
    master = persistent / "master.m4a"
    with manager.step(state, "gen_audio", audio_key, [master], gate=gate) as cached:
        if not cached:
            voice = scratch / "voice.wav"
            audio.assemble([(item.pcm, item.frames) for item in inputs], voice, lead_sec=inputs[0].lead)
            mix = _music(voice, scratch, audit, duration, gate, bgm,
                         storyboard.bgm.gain_db if storyboard.bgm else -24,
                         storyboard.bgm.start if storyboard.bgm else 0)
            if effects:
                mix, measurement = sound.mix(mix, voice, effects, scratch)
                gate.add(Check("31b", lambda: measurement, "≤ -6 dB", Verdict.ESCALATE))
                gate.run("mix")
            quality.master_audio(mix, scratch, gate).replace(master)

    final = persistent / "rendered.mp4"
    visual = persistent / "visual.mp4"
    compose_key = data_hash([
        4, [file_hash(clip.path) for clip in clips], file_hash(captions), file_hash(master),
        settings.size, settings.fps, portrait, settings.style,
    ])
    with manager.step(state, "gen_compose", compose_key, [final, visual]) as cached:
        if not cached:
            clean, subtitled = scratch / "clean.mp4", scratch / "subtitled.mp4"
            video.concat([clip.path for clip in clips], scratch, clean)
            video.burn_subtitles(clean, subtitled, cues, settings.size, settings.fps,
                                 inputs[-1].frames.end, effects=subtitle_doc["overlays"],
                                 emphasis=graphics.PALETTES[settings.style].accent, gen_layout=caption_layout)
            staged = scratch / "muxed.mp4"
            ffmpeg("-i", subtitled, "-i", master, "-map", "0:v:0", "-map", "1:a:0",
                   "-c", "copy", "-movflags", "+faststart", staged)
            staged.replace(final)
            clean.replace(visual)

    for name, asset in state.inputs.items():
        if name.startswith("tts:") and asset and file_hash(project.asset(asset.path)) != asset.sha256:
            raise ProjectError(f"렌더 중 TTS 파일이 바뀌었습니다. {asset.path}")
    for name, (path, sha) in prepared_media.items():
        if file_hash(path) != sha:
            raise ProjectError(f"렌더 중 소재 파일이 바뀌었습니다. {name}")
    _publish(manager, state, storyboard, resolved, original, scratch, gate, final, draft_srt,
             clips, inputs, cues, audit, recognizer, scope, target, force_target, visual, document, portrait)


def _prepare(manager: StateManager, state: ProjectState, storyboard: Storyboard,
             resolved: Resolved, scratch: Path, persistent: Path, gate: Gate, portrait: bool) -> list[SceneInput]:
    project = manager.project
    settings = resolved.settings
    fake = state.run_options.get("fake_tts", False)
    settings_path = project.work / "settings.resolved.json"
    manifest = persistent / "inputs.json"
    pcm_paths = [persistent / f"voice-{scene.id}.wav" for scene in storyboard.scenes]
    sources: list[Path | None] = []
    source_keys = []
    for scene in storyboard.scenes:
        source = None if fake else project.tts(scene)
        if source is None and not fake:
            raise ProjectError(f"{scene.id} TTS가 없습니다. speedcut gen tts-list로 확인해 주세요.")
        if source:
            key = file_hash(source)
        else:
            key = data_hash(["say", "Yuna", scene.narration])
        sources.append(source)
        voice = scene.voice_profile or storyboard.voice_profile
        source_keys.append((scene.id, key, scene.duration_target_sec, voice.speaking_rate if voice else 1.0))

    settings_json = json_text(resolved.as_json())
    if not settings_path.is_file() or settings_path.read_text(encoding="utf-8") != settings_json:
        atomic_text(settings_path, settings_json)
    fingerprint = data_hash([3, str(project.root), source_keys, portrait])
    with manager.step(state, "gen_prepare", fingerprint, [manifest, *pcm_paths], gate=gate) as cached:
        if not cached:
            gate.add(Check(2, lambda: quality.path_safety(project), "ASCII, 공백 없음"))
            gate.run("prepare")
            records = []
            for scene, path, source, (_, key, _, rate) in zip(storyboard.scenes, pcm_paths, sources, source_keys):
                if source is None:
                    source = scratch / f"{scene.id}.aiff"
                    run("say", "-v", "Yuna", "-o", source, "--", scene.narration)
                staged = scratch / path.name
                pcm = audio.decode(source, staged, tempo=rate, trim_edges=portrait)
                if not fake and file_hash(source) != key:
                    raise ProjectError(f"디코딩 중 TTS 파일이 바뀌었습니다. {source.name}")
                staged.replace(path)
                records.append({"id": scene.id, "samples": pcm.samples, "sha256": key, "decoded": file_hash(path)})
            atomic_text(manifest, json_text(records))

    data = json.loads(manifest.read_text(encoding="utf-8"))
    result = []
    start = 0
    state.inputs = {key: value for key, value in state.inputs.items() if not key.startswith("tts:")}
    for scene, path, source, item in zip(storyboard.scenes, pcm_paths, sources, data):
        pcm = audio.PCM(path, item["samples"])
        lead, tail = (.10, .13) if portrait else (audio.LEAD, audio.TAIL)
        expected = max(pcm.duration + lead + tail, scene.duration_target_sec or 0)
        frames = FrameRange.append(start, expected, settings.fps)
        result.append(SceneInput(scene, pcm, item["decoded"], frames, lead))
        if source:
            if source.is_relative_to(project.original):
                state.inputs.pop(f"raw:{source.relative_to(project.original).as_posix()}", None)
            state.inputs[f"tts:{scene.id}"] = InputAsset(
                path=source.relative_to(project.root).as_posix(),
                sha256=item["sha256"], duration_sec=pcm.duration,
            )
        start = frames.end
    return result


def _asset_records(storyboard: Storyboard, project: Project) -> dict[str, tuple[Path, str]]:
    names = {item.path for scene in storyboard.scenes
             for item in (scene.media, *(beat.media for beat in scene.beats)) if item}
    if storyboard.bgm:
        names.add(storyboard.bgm.path)
    return {name: (path, file_hash(path)) for name in sorted(names) if (path := resolve_asset(project, name))}


def _choreography(manager: StateManager, inputs: list[SceneInput], recognizer: Recognizer,
                  fps: int, storyboard: Storyboard, profile: str | None) -> tuple[list[list[beats.Slice]], dict]:
    project = manager.project
    directory = project.work / "stt"
    project.mkdir(directory)
    plans = []
    rows = []
    for item in inputs:
        try:
            transcript = _scene_transcript(directory / f"{item.scene.id}.json", item, recognizer)
            timing = transcript.words if not timestamp_errors(transcript, item.pcm.duration) else []
        except ProjectError:
            timing = []
        body = beats.plan(item.scene, [word.shifted(item.lead) for word in timing],
                          Span(item.lead, item.lead + item.pcm.duration), item.frames.count, fps)
        plans.append(body)
        for element in body:
            row = element.log(fps)
            row.update(beat_id=f"B{len(rows) + 1:02d}", scene_id=item.scene.id, visual=element.template)
            for edge in ("start", "end"):
                row[edge] = round(row[edge] + item.frames.time.start, 6)
            rows.append(row)
    duration = inputs[-1].frames.time.end
    document = {
        "shorts_id": project.root.name,
        "source_longform_id": None,
        "profile": profile or "longform",
        "target_duration_sec": 45 if profile in {"shorts", "reels"} else round(duration, 3),
        "duration_sec": round(duration, 6),
        "opening_text": storyboard.opening_text,
        "opening_text_type": storyboard.opening_text_type,
        "first_transition_sec": rows[0]["end"],
        "first_visual_change_sec": rows[0]["end"],
        "face_safe_zones": {**profiles.SAFE_ZONES, "track_face_bbox": False},
        "beats": rows,
    }
    atomic_text(project.work / "gen_beats.json", json_text(document))
    if profile in {"shorts", "reels"}:
        atomic_text(project.work / "shorts_plan.json", json_text(document))
    manager.event("live_log", step="gen_motion", message=f"씬 {len(plans)}개 · 비트 {len(rows)}개 · {duration:.2f}s")
    return plans, document


def _motions(project: Project, inputs: list[SceneInput], palette: graphics.Palette,
             plan: list[list[beats.Slice]], hashes: dict[str, str], fps: int,
             opening: str, portrait: bool) -> list[Motion]:
    result = []
    beat_offset = 0
    for item, split in zip(inputs, plan):
        scene = item.scene
        configured = scene.assets.motion
        path = project.asset(configured) if configured else project.work / "motion_scenes" / f"{scene.id}.html"
        if configured or path.is_file():
            body = project.asset(path.relative_to(project.root).as_posix()).read_text(encoding="utf-8")
            result.append(Motion(body, graphics.stylesheet(palette, authored=True), True))
        else:
            result.append(Motion(scenes.body(split, fps, project, hashes, opening, portrait_safe=portrait,
                                             beat_offset=beat_offset), graphics.stylesheet(palette, authored=True), False))
        beat_offset += len(split)
    return result


def _motion(manager: StateManager, state: ProjectState, inputs: list[SceneInput],
            resolved: Resolved, scratch: Path, scope: Span, target: str | None, gate: Gate, plan: list[list[beats.Slice]],
            hashes: dict[str, str], opening: str, portrait: bool) -> list[graphics.Clip]:
    settings = resolved.settings
    project = manager.project
    palette = graphics.PALETTES[settings.style]
    motions = _motions(project, inputs, palette, plan, hashes, settings.fps, opening, portrait)
    directory = project.work / "motion_scenes"
    project.mkdir(directory)
    paths = [directory / f"{item.scene.id}.mp4" for item in inputs]
    layout_path = project.work / "gen_layout.json"
    outputs = [layout_path, *[path.with_suffix(extension) for path in paths for extension in (".mp4", ".mov", ".json")]]
    prepared_keys = [
        graphics.scene_key(motion.body, data_hash(motion.css), item.audio_hash, settings.size,
                           settings.fps, item.frames.count)
        for motion, item in zip(motions, inputs)
    ]
    fingerprint = data_hash([prepared_keys, asdict(palette)])
    with manager.step(state, "gen_motion", fingerprint, outputs, gate=gate, force=bool(target)) as cached:
        if not cached:
            def fix_palette(_: Measurement) -> None:
                nonlocal palette, motions
                palette = graphics.PALETTES["A"]
                motions = _motions(project, inputs, palette, plan, hashes, settings.fps, opening, portrait)

            def check_visible_copy() -> Measurement:
                problems = []
                for item, motion, split in zip(inputs, motions, plan):
                    if not item.frames.time.intersects(scope):
                        continue
                    info = {"scene": item.scene.id, "timecode": item.frames.time.start}
                    if (word := graphics.placeholder(motion.body)) is not None:
                        problems.append({**info, "text": word, "type": "placeholder"})
                    visible = graphics.visible_words(motion.body)
                    written = graphics.copy_words([item.scene.caption, opening, *[part.data for part in split]])
                    spoken_only = graphics.copy_words(item.scene.narration) - written
                    if leaked := sorted(visible & spoken_only):
                        problems.append({**info, "text": leaked, "type": "narration_only"})
                return issues(problems, "견본 문구와 발음 전용 텍스트를 검사합니다.")

            gate.add(
                Check(22, lambda: _minimum(graphics.minimum_contrast(palette), 4.5), "≥ 4.5:1",
                      Verdict.ESCALATE, fix_palette),
                Check(34, check_visible_copy, "견본·발음 전용 토큰 0건"),
            )
            gate.run("design")
            _clips(inputs, paths, motions, palette, settings.size, settings.fps, scratch, target, manager)
            measured = []
            for item, path, motion in zip(inputs, paths, motions):
                metadata = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
                for row in metadata.get("layout_metrics", []):
                    measured.append({**row, "timecode": round(row["timecode"] + item.frames.time.start, 4),
                                     "entry_timecode": round(row["entry_timecode"] + item.frames.time.start, 4),
                                     "scene": item.scene.id})
                if motion.authored and portrait:
                    measured.append({"scene": item.scene.id, "timecode": item.frames.time.start,
                                     "faults": [{"type": "authored_layout_unmeasured"}]})
            layout = profiles.layout_check(measured, portrait, settings.size)
            atomic_text(layout_path, json_text({"summary": layout.value, "beats": measured}))
            templates = [row for row in measured if "words_checked" in row]
            if templates:
                split = [{"scene": row["scene"], "timecode": row["timecode"], "text": fault["text"]}
                         for row in templates for fault in row["faults"] if fault["type"] == "split_word"]
                expected = "rgb(" + ", ".join(str(int(palette.bg[i:i + 2], 16)) for i in (1, 3, 5)) + ")"
                observed = sorted({row["palette_bg"] for row in templates})
                gate.add(
                    Check("27b", lambda: Measurement(not split, {"tokens": sum(row["words_checked"] for row in templates),
                                                                 "violations": split}), "어절 내부 줄바꿈 0건"),
                    Check("20b", lambda: Measurement(observed == [expected],
                                                     {"base": palette.bg, "computed": observed}), "프리셋 bg 토큰 일치"),
                    Check("20c", lambda: profiles.key_continuity(templates), "씬 안에서 사라진 핵심 요소 0건"),
                )
            gate.add(Check(20, lambda: layout, "프로필별 글자 크기·세이프존·구도", Verdict.ESCALATE))
            gate.run("design")
    clips = []
    for path in paths:
        meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        clips.append(graphics.Clip(path, float(meta["settled"]), foreground_only=meta.get("foreground_only", False)))
    return clips


def _clips(inputs: list[SceneInput], paths: list[Path], motions: list[Motion],
           palette: graphics.Palette, size: tuple[int, int], fps: int, scratch: Path,
           target: str | None, manager: StateManager) -> None:
    planned = []
    for item, path, motion in zip(inputs, paths, motions):
        scene_id = item.scene.id
        key = graphics.scene_key(motion.body, data_hash(motion.css), item.audio_hash,
                                 size, fps, item.frames.count)
        clip = graphics.cached_clip(path, key)
        if scene_id == target:
            clip = None
        elif target and clip is None:
            raise ProjectError(f"{scene_id}의 유효한 씬 캐시가 없습니다. 전체 render를 먼저 실행해 주세요.")
        planned.append((item, path, motion, key, clip))

    for item, path, motion, key, clip in planned:
        scene_id = item.scene.id
        if clip is None:
            message = f"CAPTURE {scene_id} · {item.frames.count} 프레임"
            print(message, flush=True)
            manager.event("live_log", step="gen_motion", message=message)
            clip = graphics.capture_scene(path, motion.body, motion.css, fps, item.frames.count, key,
                                          canvas=palette.bg, size=size, temporary=scratch, authored=motion.authored)
            message = f"CAPTURED {scene_id} · 스크린샷 {clip.screenshots}장"
        else:
            message = f"CACHE HIT {scene_id} · {item.frames.count} 프레임"
        print(message, flush=True)
        manager.event("live_log", step="gen_motion", message=message)


def _publish(manager: StateManager, state: ProjectState, storyboard: Storyboard, resolved: Resolved,
             original: dict, scratch: Path, gate: Gate, final: Path, draft_srt: Path,
             clips: list[graphics.Clip], inputs: list[SceneInput], cues: list[subs.Cue],
             audit: list[subs.Cue], recognizer: Recognizer, scope: Span, target: str | None,
             force: bool, visual: Path, document: dict, portrait: bool) -> None:
    project = manager.project
    settings = resolved.settings
    report = project.work / "09_qa_report.json"
    outputs = [*(project.output / name for name in DELIVERABLES), report]
    fingerprint = data_hash([
        6, file_hash(final), file_hash(draft_srt), storyboard.topic, storyboard.ai_disclosure_required,
        document["profile"], document["opening_text"], document["opening_text_type"],
        recognizer.fingerprint, [asdict(cue) for cue in audit], original, resolved.preflight,
        asdict(scope), [(clip.settled, file_hash(clip.path.with_suffix(".mov"))) for clip in clips],
    ])
    with manager.step(state, "gen_publish", fingerprint, outputs, gate=gate, force=force) as cached:
        if cached:
            return
        metadata = scratch / "metadata.md"
        disclosure = "\n\nMade with AI (AI 음성 사용)" if storyboard.ai_disclosure_required else ""
        metadata.write_text(f"# {storyboard.topic}{disclosure}\n", encoding="utf-8")
        allowed = [
            Span(item.frames.time.start + clip.settled, item.frames.time.end)
            for item, clip in zip(inputs, clips) if clip.settled < item.frames.count / settings.fps
        ]
        gate.add(
            Check("OUTPUT", lambda: Measurement(*video.stream_integrity(
                final, settings.size, settings.fps, cues, expected_frames=inputs[-1].frames.end,
            )), "해상도·fps·프레임 수, 음성 있음, 길이 차 < 0.1s, 자막 범위 내"),
            Check(33, lambda: issues(video.frame_issues(final, scope, allowed),
                                    "의도하지 않은 화면 정지 또는 블랙 구간"),
                  "정지 ≥ 2s·블랙 ≥ 0.5s 0건"),
            Check(40, lambda: Measurement(
                "Made with AI" in metadata.read_text(encoding="utf-8"), "Made with AI",
            ) if storyboard.ai_disclosure_required else Measurement(None, detail="AI 고지 비적용"),
                  "Made with AI"),
            Check(26, lambda: quality.compare_output(recognizer, final, audit),
                  "큐별 문자 유사도 ≥ 0.60", Verdict.ESCALATE),
            Check(36, lambda: quality.backup(project), "기존 산출물 전체 백업"),
            Check(1, lambda: quality.unchanged(project, original), "원본 해시·수정시각 변경 0건"),
        )
        if target:
            print(f"영상 핀포인트 검수 · {scope.start:.3f}–{scope.end:.3f}s")
        limit = 2.0 if portrait else 6.0
        gate.add(Check("39b", lambda: profiles.motion_check(visual, document["duration_sec"],
                                                           document["beats"], limit),
                       f"≤ {limit:g}s", Verdict.ESCALATE))
        alpha_tracks = [(clip.path.with_suffix(".mov"), item.frames.start, item.frames.end)
                        for clip, item in zip(clips, inputs)] if all(clip.foreground_only for clip in clips) else []
        gate.add(Check("39c", lambda: profiles.beat_changes(alpha_tracks, document["beats"], settings.fps),
                       f"비트 경계·2초 그리드 전경 RGB 평균 절대차 ≥ {profiles.PERCEPTUAL_MINIMUM:.3f}",
                       Verdict.ESCALATE))
        if portrait:
            gate.add(Check(39, lambda: profiles.opening_check(document),
                           "EVENT · 0.5~2.0s · 15~60s", Verdict.ESCALATE))
        gate.run("verify")
        gate.run("package")
        gate.run("publish")
        gate.run("prepare")
        for source, name in ((final, "final.mp4"), (draft_srt, "final.srt"), (metadata, "metadata.md")):
            pending = scratch / f"publish-{name}"
            shutil.copyfile(source, pending)
            pending.replace(project.output / name)
        gate.write()
        atomic_text(report, json_text(gate.structured(manager.run_id)))


def _scene_transcript(path: Path, item: SceneInput, recognizer: Recognizer) -> Transcript:
    fingerprint = data_hash([1, item.audio_hash, recognizer.fingerprint])
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached["fingerprint"] == fingerprint:
            print(f"STT CACHE HIT {item.scene.id}")
            return Transcript.from_json(cached)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    result = recognizer.transcribe(item.pcm.path)
    atomic_text(path, json_text({"fingerprint": fingerprint, **result.as_json()}))
    return result


def _subtitles(project: Project, inputs: list[SceneInput], recognizer: Recognizer,
               no_period: bool, duration: float, gate: Gate, max_chars: int, caption_style: str,
               layout: video.GenCaptionLayout) -> tuple[list[subs.Cue], list[subs.Cue], list[dict]]:
    directory = project.work / "stt"
    project.mkdir(directory)
    words = []
    segments = []
    faults = []
    fallback = []
    aligned = []
    spoken = []
    for item in inputs:
        scene_id = item.scene.id
        try:
            transcript = _scene_transcript(directory / f"{scene_id}.json", item, recognizer)
        except ProjectError as exc:
            fallback.append(scene_id)
            print(f"STT 폴백 {scene_id} · {exc}", flush=True)
            transcript = Transcript([], [])
        offset = item.speech.start
        errors = timestamp_errors(transcript, item.pcm.duration)
        for error in errors:
            faults.append({**error, "scene": scene_id, "timecode": error["timecode"] + offset})
        shifted = [word.shifted(offset) for word in transcript.words] if not errors else []
        words.extend(shifted)
        segments.extend({
            **segment, "start": segment["start"] + offset, "end": segment["end"] + offset,
            "scene": scene_id,
        } for segment in transcript.segments)
        narration = subs.align_spoken(item.scene.narration, item.speech, shifted)
        spoken.append(narration)
        aligned.append(subs.align_narration(item.scene.caption, item.speech, narration)
                       if item.scene.caption else [])

    gate.add(Check(4, lambda: (
        issues(faults, "STT 단어 시각을 확인해 주세요.") if faults or words else
        Measurement(None, detail="STT 시각 없음 · 글자수 기준 폴백")
    ), "역전·누락 0건"))
    gate.run("transcribe")
    atomic_text(project.work / "transcript.json", json_text({
        **Transcript(words, segments).as_json(), "fallback_scenes": fallback,
    }))

    styles = [item.scene.caption_style or caption_style for item in inputs]
    cues, overlays = gen_captions.build(aligned, styles, max_chars, layout, no_period, duration, gate)
    audit_cues = [cue for tokens in spoken for cue in subs.split_cues(tokens, no_period=no_period)]
    return cues, audit_cues, overlays


def _bgm_source(project: Project) -> Path | None:
    sources = sorted(
        path for path in project.original.glob("bgm.*")
        if path.is_file() and path.suffix.lower() in {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
    )
    if len(sources) > 1:
        raise ProjectError("원본에 BGM 파일이 둘 이상입니다. 한 개만 남겨 주세요.")
    return sources[0] if sources else None


def _music(voice: Path, scratch: Path, cues: list[subs.Cue],
           duration: float, gate: Gate, source: Path | None, gain: float, start: float) -> Path:
    if source is None:
        gate.add(Check(31, lambda: Measurement(None, detail="BGM 없음"), "≥ 15 dB"))
        gate.run("mix")
        return voice

    bed, mix = scratch / "bed.wav", scratch / "mix.wav"
    audio.duck_bgm(voice, source, bed, duration, gain_db=gain, start=start)
    speech = [Span(cue.start, cue.speech_end) for cue in cues]

    def measure() -> Measurement:
        value, at = audio.bgm_gap(voice, bed, speech)
        return Measurement(value >= 15, round(value, 3), "발화 구간 최소 RMS 차이", at)

    def fix(measurement: Measurement) -> None:
        reduced = scratch / "bed-reduced.wav"
        audio.attenuate(bed, reduced, float(measurement.value) - 15.2)
        reduced.replace(bed)

    gate.add(Check(31, measure, "≥ 15 dB", Verdict.ESCALATE, fix))
    gate.run("mix")
    audio.mix_bgm(voice, bed, mix)
    return mix


def _minimum(value: float, minimum: float) -> Measurement:
    return Measurement(value >= minimum, round(value, 3))
