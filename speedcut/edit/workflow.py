"""Checkpointed EDIT workflow with an approval gate between draft and final."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
import json
from math import isfinite
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from speedcut import quality, subs, video
from speedcut.core.dependency_graph import EDIT
from speedcut.core.profile import span
from speedcut.core.state_manager import InputAsset, ProjectState, StateManager
from speedcut.edit import checks, composition, cuts, final, media, style, visual as screen
from speedcut.media import probe
from speedcut.pipeline import (
    s01_sync as sync, s02_transcribe as stt, s03_take_match as takes, s04_clean_cut,
    s05_content_cut as content, s06_visual_fx as visual, s07_10_render as render_media,
)
from speedcut.project import Project, ProjectError, atomic_text, data_hash, file_hash, json_text, speedcut_home
from speedcut.qa import Blocked, Check, Gate, Measurement, Verdict, issues
from speedcut.settings import PREFERENCES, Resolved, capture_preferences, resolve_settings
from speedcut.stt import Recognizer, Word, timestamp_errors
from speedcut.timeline import Span

SYNC, TRANSCRIBE, TAKES, CLEAN, CONTENT, VISUAL, ROUGH, *_ = EDIT
CUT_PLAN = "04_05_cut_plan.json"
DECISIONS = "edit_decisions.json"
RECOVERY = "cut_review_clip.mp4"
CUT_LIST = "cut_list.md"
REPORT = "09_qa_report.json"


@dataclass
class Run:
    project: Project
    manager: StateManager
    state: ProjectState
    resolved: Resolved
    gate: Gate
    original: dict
    sources: dict[str, sync.Media]
    script: Path | None
    scratch: Path
    flags: dict
    strict_editorial: bool = False

    @property
    def reference(self) -> sync.Media:
        return next(self.sources[role] for role in ("screen", "facecam", "external_audio")
                    if role in self.sources)

    @property
    def fps(self) -> int:
        return self.resolved.settings.fps

    @property
    def full_size(self) -> tuple[int, int]:
        return self.resolved.settings.size

    @property
    def size(self) -> tuple[int, int]:
        return render_media.draft_size(self.full_size)

    @property
    def aligned(self) -> Path:
        return self.project.work / "01_aligned_voice.wav"

    def hints(self) -> list[str]:
        return stt.glossary(speedcut_home() / "user_memory" / "glossary.json",
                            self.resolved.settings.hint)

    @cached_property
    def _recognizer(self) -> Recognizer:
        return Recognizer(self.resolved.settings.model, ", ".join(self.hints()) or None)

    def recognizer(self) -> Recognizer:
        return self._recognizer

    def work(self, name: str) -> Path:
        return self.project.work / name

    def read(self, name: str) -> dict:
        return json.loads(self.work(name).read_text(encoding="utf-8"))

    def write(self, name: str, data: dict) -> None:
        atomic_text(self.work(name), json_text(data))

    def log(self, message: str) -> None:
        print(message, flush=True)
        self.manager.event("live_log", step=self.state.current_step, message=message)


def initialize(project: Project, src: Path | None = None, *, face: Path | None = None,
               audio: Path | None = None, script: Path | None = None, title: str | None = None,
               vertical: bool = False, flags: dict | None = None, run: bool = True) -> None:
    if not (src or face or audio):
        raise ProjectError("--src, --face, --audio 중 하나 이상의 입력이 필요합니다.")
    paths = {role: path.expanduser().resolve() for role, path in {
        "screen": src, "facecam": face, "external_audio": audio, "script": script,
    }.items() if path}
    sources = {}
    for role, path in paths.items():
        if not path.is_file():
            raise ProjectError(f"입력 파일이 없습니다. {path}")
        if role == "script":
            if not takes.script_lines(path):
                raise ProjectError("대본에 검토할 문장이 없습니다.")
            continue
        item = sync.inspect(role, path)
        if (role in {"screen", "facecam"} and not item.video) or (role == "external_audio" and not item.audio):
            raise ProjectError(f"{role}에 해당하는 스트림이 없습니다. {path.name}")
        sources[role] = item
    if not any(item.audio for item in sources.values()):
        raise ProjectError("받아쓸 음성 트랙이 필요합니다.")

    project.create_folders()
    with project.locked():
        manager = StateManager(project)
        old = manager.load() if manager.path.exists() else None
        if old and old.mode == "gen":
            raise ProjectError("이미 GEN 프로젝트가 있습니다.")
        registrations = {}
        with TemporaryDirectory(dir=project.work) as directory:
            for role, source in paths.items():
                suffix = source.suffix.lower()
                if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
                    raise ProjectError(f"입력 파일 확장자를 확인해 주세요. {source.name}")
                target = project.original / f"{role}{suffix}"
                digest = file_hash(source)
                prior = old.inputs.get(role) if old else None
                if prior and (prior.sha256 != digest or prior.path != target.relative_to(project.root).as_posix()):
                    raise ProjectError(f"등록된 {role} 원본을 덮어쓸 수 없습니다.")
                if target.is_symlink() or (target.exists() and file_hash(target) != digest):
                    raise ProjectError(f"다른 원본이 이미 있습니다. {target}")
                if not target.exists():
                    staged = Path(directory) / target.name
                    shutil.copy2(source, staged)
                    if file_hash(staged) != digest:
                        raise ProjectError(f"복사 중 입력이 변경되었습니다. {source.name}")
                    staged.replace(target)
                registrations[role] = InputAsset(
                    path=target.relative_to(project.root).as_posix(), sha256=digest,
                    duration_sec=sources[role].duration if role in sources else None,
                )
        state = old or manager.initialize(
            "shorts" if vertical else "longform",
            title=title or next(iter(sources.values())).path.stem,
            aspect_ratio="9:16" if vertical else "16:9",
            resolution=(1080, 1920) if vertical else (1920, 1080),
        )
        state.inputs.update(registrations)
        if flags:
            state.run_options["flags"] = {**state.run_options.get("flags", {}),
                                          **{key: value for key, value in flags.items() if value is not None}}
        manager.register_raw(state, project.snapshot_original())
        manager.save(state)
        manager.event("live_log", message="EDIT 원본 복사 및 SHA-256 등록")
    print(f"편집 프로젝트 · {project.root}", flush=True)
    if run:
        execute(project, TRANSCRIBE, flags=flags)


def execute(project: Project, through: str = ROUGH, *, flags: dict | None = None,
            change: Callable[[Run], None] | None = None, rollback_cut: bool = False,
            from_approved_edit: bool = False, strict_editorial: bool = False) -> None:
    manager = StateManager(project)
    if not manager.path.is_file():
        raise ProjectError(f"편집 프로젝트를 먼저 초기화해 주세요. {project.root}")
    with project.locked(), TemporaryDirectory(prefix="edit-", dir=project.work) as directory:
        state = manager.load()
        if state.mode == "gen":
            raise ProjectError("EDIT 프로젝트가 필요합니다.")
        active = {**state.run_options.get("flags", {}),
                  **{key: value for key, value in (flags or {}).items() if value is not None}}
        capture_preferences(project)
        resolved = resolve_settings(project, flags=active)
        for warning in resolved.warnings:
            print(f"설정 확인 · {warning}")
        original = project.snapshot_original()
        previous = state.status, state.current_step
        if from_approved_edit and state.rough_approval:
            through = final.UPLOAD
        if through not in EDIT:
            raise ProjectError("알 수 없는 편집 단계입니다.")
        state.current_step = SYNC
        state.style_config.style_note_hash = file_hash(project.asset(PREFERENCES))
        manager.begin(state, {"flags": active, "through": through})
        gate = Gate(project.output, resolved.preflight, workflow="edit")
        decision_path = project.work / DECISIONS
        prior_decisions = (decision_path.read_text(encoding="utf-8")
                           if rollback_cut and decision_path.is_file() else None)
        try:
            sources, script = _inputs(project, state, original, gate)
            context = Run(project, manager, state, resolved, gate, original, sources, script,
                          Path(directory), active, strict_editorial)
            from speedcut.memory import record_use

            record_use(project, resolved.sources)
            settings_file = context.work("settings.resolved.json")
            settings_data = json_text(resolved.as_json())
            if not settings_file.is_file() or settings_file.read_text(encoding="utf-8") != settings_data:
                atomic_text(settings_file, settings_data)
            if change:
                # Commands address the last published plan or candidate list, under the same lock.
                change(context)
            stages = {
                SYNC: _sync, TRANSCRIBE: _transcribe, TAKES: _takes, CLEAN: _clean,
                CONTENT: _content, VISUAL: _visual, ROUGH: lambda run: _rough(run, from_approved_edit),
                final.ASSEMBLE: final.assemble, final.VERIFY: final.verify, final.FINAL: final.publish,
                final.PACKAGE: final.deliverables, final.REPORT: final.report, final.UPLOAD: final.upload,
            }
            for name, stage in stages.items():
                with span("stage", name):
                    stage(context)
                if context.state.status in {"WAITING_HUMAN_REVIEW", "WAITING_CLAUDE"}:
                    return
                if name == through:
                    break
            if state.status == "RUNNING":
                if through == final.UPLOAD:
                    manager.finish(state)
                elif through != ROUGH and _keep_prior_gate(context, through, previous):
                    state.status, state.current_step = previous
                    manager.save(state)
                else:
                    manager.ready(state)
        except BaseException as exc:
            if rollback_cut and state.current_step in {SYNC, TRANSCRIBE, TAKES, CLEAN, CONTENT}:
                if prior_decisions is None:
                    decision_path.unlink(missing_ok=True)
                else:
                    atomic_text(decision_path, prior_decisions)
            manager.blocked(state, exc)
            if isinstance(exc, Blocked):
                _report(project, manager, gate)
            raise


def _keep_prior_gate(run: Run, through: str, previous: tuple) -> bool:
    if previous[0] != "WAITING_HUMAN_REVIEW" or previous[1] not in EDIT:
        return False
    if list(EDIT).index(previous[1]) <= list(EDIT).index(through):
        return False
    # Reuse the prior human-facing state only when upstream steps were cache hits this run.
    return not run.manager.completed_now


def _inputs(project: Project, state: ProjectState, original: dict, gate: Gate):
    roles = ("screen", "facecam", "external_audio", "script")
    if not any(state.inputs.get(role) for role in roles[:3]):
        legacy = getattr(state, "source", None)
        if legacy in original:
            path = project.original / legacy
            state.inputs["screen"] = InputAsset(path=path.relative_to(project.root).as_posix(),
                                                sha256=original[legacy][0])
    missing = []
    root = project.original.relative_to(project.root)
    media_paths = {}
    for role in roles:
        asset = state.inputs.get(role)
        if not asset:
            continue
        path = project.asset(asset.path)
        try:
            relative = path.relative_to(project.original).as_posix()
        except ValueError:
            relative = ""
        if not relative or original.get(relative, (None,))[0] != asset.sha256:
            missing.append({"role": role, "path": (root / relative).as_posix(), "timecode": 0})
        else:
            media_paths[role] = path
    for role, asset in state.inputs.items():
        if not role.startswith("raw:") or not asset:
            continue
        path = project.asset(asset.path)
        relative = path.relative_to(project.original).as_posix() if path.is_relative_to(project.original) else ""
        if not relative or original.get(relative, (None,))[0] != asset.sha256:
            missing.append({"role": role, "path": asset.path, "timecode": 0})
    if missing:
        gate.add(Check(1, lambda: issues(missing, "등록된 원본 SHA-256과 일치하지 않습니다."),
                       "등록 원본 해시 불변"))
        gate.run("publish")
    if not media_paths or not any(role in media_paths for role in roles[:3]):
        raise ProjectError("등록된 영상 또는 음성 원본이 없습니다.")
    return {role: sync.inspect(role, path) for role, path in media_paths.items() if role != "script"}, media_paths.get("script")


def _sync(run: Run) -> None:
    state = run.state
    document = run.work("01_sync.json")
    reference = run.reference
    override = sync.manual_points(run.flags.get("clap", []))
    fingerprint = data_hash([
        2, str(run.project.root), [(role, state.inputs[role].sha256) for role in run.sources], override,
    ])
    with run.manager.step(state, SYNC, fingerprint, [document, run.aligned], gate=run.gate) as cached:
        if cached:
            return
        run.gate.add(Check(2, lambda: quality.path_safety(run.project), "ASCII, 공백 없음"))
        run.gate.run("prepare")
        track_names = set(override) - (set(run.sources) - {reference.role})
        if track_names:
            raise ProjectError(f"보정할 보조 트랙이 아닙니다. {', '.join(sorted(track_names))}")
        alignments = [sync.align(reference, item, override.get(item.role))
                      for item in run.sources.values() if item != reference]
        voice = next((run.sources[role] for role in ("external_audio", reference.role, "facecam", "screen")
                      if role in run.sources and run.sources[role].audio), None)
        if voice is None:
            raise ProjectError("사용 가능한 음성 트랙이 없습니다.")
        failures = [item.model_dump() for item in alignments if not sync.acceptable(item)]
        if not failures:
            for item in alignments:
                source = run.sources[item.track]
                if source.audio:
                    correct = run.scratch / f"aligned-{item.track}.wav"
                    sync.lay_audio(source, item, reference.duration, correct)
                    item.residual_ms = sync.residuals(reference, item, correct)
                    if item.residual_ms is not None and max(map(abs, item.residual_ms)) > sync.MAX_RESIDUAL_MS:
                        failures.append(item.model_dump())
        run.gate.add(Check(3, lambda: (
            Measurement(False, failures, "싱크 신뢰도/잔차 기준 미달. edit sync --clap으로 앞·끝 수동 시각을 입력해 주세요.",
                        failures[0]["reference_anchors_sec"][0]) if failures else
            Measurement(True, [item.model_dump() for item in alignments], "앞·끝 위치·드리프트 보정")
        ), f"상관도 ≥ {sync.MIN_CORRELATION}, 보정 잔차 ≤ {sync.MAX_RESIDUAL_MS}ms"))
        run.gate.run("sync")
        corrected = run.scratch / f"aligned-{voice.role}.wav"
        if not corrected.is_file():
            sync.lay_audio(voice, None, reference.duration, corrected)
        corrected.replace(run.aligned)
        run.write("01_sync.json", sync.Sync(
            reference_track=reference.role, voice_track=voice.role, aligned_tracks=alignments,
        ).model_dump(mode="json"))
        run.log(f"싱크 · 기준 {reference.role}, 음성 {voice.role}, 보정 {len(alignments)}트랙")


def _transcribe(run: Run) -> None:
    recognizer = run.recognizer()
    hints = run.hints()
    key = data_hash([1, recognizer.fingerprint, file_hash(run.aligned), hints, run.reference.duration])
    paths = [run.work("02_transcript.json"), run.work("02_transcript_compact.txt")]
    with run.manager.step(run.state, TRANSCRIBE, key, paths, gate=run.gate) as cached:
        if not cached:
            try:
                result = recognizer.transcribe(run.aligned, vad=True)
            except ProjectError as exc:
                run.gate.add(Check(4, lambda: Measurement(False, detail=str(exc)),
                                   "한국어 단어 타임스탬프"))
                run.gate.run("transcribe")
                raise
            errors = timestamp_errors(result, run.reference.duration)
            if not result.words:
                errors.append({"timecode": 0, "reason": "단어 시각 누락"})
            run.gate.add(
                Check(4, lambda: issues(errors, "받아쓰기 단어 시각을 확인해 주세요."), "역전·누락 0건"),
                Check(5, lambda: issues(stt.hint_issues(result, hints), "고유명사 오인식 후보"),
                      "고유명사 일치", Verdict.ESCALATE),
            )
            run.gate.run("transcribe")
            payload = stt.contract(result, recognizer.model_name, hints)
            run.write("02_transcript.json", payload)
            atomic_text(paths[1], stt.compact(payload))
            run.log(f"받아쓰기 · {len(result.words)}개 단어")
    _style_previews(run)


def _style_previews(run: Run) -> None:
    if not run.reference.video:
        return
    document = run.read("02_transcript.json")
    sample = next((row["text"] for row in document["segments"] if row["text"]), "")
    face = run.sources.get("facecam") if run.reference.role == "screen" else None
    path = run.work("02_style_recommendations.json")
    key = data_hash([2, sample, run.state.inputs[run.reference.role].sha256,
                     run.state.inputs["facecam"].sha256 if face else None])
    if path.is_file() and run.read(path.name).get("fingerprint") == key:
        return
    keys = style.recommend(run.reference.path, face.path if face else None, sample,
                           run.project.work, run.scratch)
    run.write(path.name, {"recommended": keys, "sample": sample[:34], "fingerprint": key})
    run.manager.event("live_log", step=TRANSCRIBE, message="실영상 스타일 팩 미리보기 3종 준비",
                      style_recommendations=True)


def _data(run: Run) -> dict:
    path = run.work(DECISIONS)
    return run.read(DECISIONS) if path.is_file() else {}


def _takes(run: Run) -> None:
    path = run.work("03_take_selection.json")
    lines = takes.script_lines(run.script)
    choices = _data(run).get("takes", {})
    key = data_hash([2, file_hash(run.work("02_transcript.json")), lines, choices])
    with run.manager.step(run.state, TAKES, key, [path]) as cached:
        if not cached:
            report = takes.match(lines, stt.unpack(run.read("02_transcript.json")), choices)
            run.write(path.name, report)
            if lines:
                run.log(f"대본 {len(lines)}행의 테이크 후보 생성")
    pending = [str(row["line_no"]) for row in run.read(path.name)["script_lines"] if not row["confirmed"]]
    if pending:
        run.manager.wait(run.state, f"대본 테이크를 확인해 주세요. 대기 행 {', '.join(pending)} · {path}")


def _clean(run: Run) -> None:
    path = run.work("04_clean_cut.json")
    key = data_hash([1, file_hash(run.work("02_transcript.json")), file_hash(run.work("03_take_selection.json")),
                     run.resolved.settings.fillers, run.reference.duration, run.fps])
    with run.manager.step(run.state, CLEAN, key, [path], gate=run.gate) as cached:
        if cached:
            result = cuts.Plan.model_validate(run.read(path.name)["plan"])
        else:
            seed = cuts.Plan(cuts=[])
            if path.is_file():
                try:
                    seed = cuts.Plan.model_validate(run.read(path.name)["plan"])
                except (KeyError, ValueError):
                    pass
            result, words = s04_clean_cut.propose(
                run.aligned, stt.unpack(run.read("02_transcript.json")), run.resolved.settings.fillers,
                run.reference.duration, run.fps, seed, run.state.inputs[run.reference.role].sha256, run.gate,
            )
            run.write(path.name, {"plan": result.model_dump(), "words": [vars(word) for word in words]})
        counters = {kind: sum(cut.type == kind and cut.enabled for cut in result.cuts)
                    for kind in ("filler", "silence")}
        run.manager.event("counter_update", step=CLEAN, counters=counters)


def _transcript_edges(run: Run) -> list[Word]:
    return [Word(**row) for row in run.read("04_clean_cut.json")["words"]]


def _content(run: Run) -> None:
    plan_path, list_path = run.work(CUT_PLAN), run.work(CUT_LIST)
    edited, recovery = run.work("05_edited_voice.wav"), run.project.output / RECOVERY
    decisions = _data(run)
    material = {name: decisions.get(name, []) for name in ("content", "restored")}
    key = data_hash([3, file_hash(run.work("04_clean_cut.json")),
                     file_hash(run.work("03_take_selection.json")), material,
                     file_hash(run.aligned), run.fps, run.size, run.recognizer().fingerprint])
    with run.manager.step(run.state, CONTENT, key, [plan_path, list_path, edited, recovery],
                          gate=run.gate) as cached:
        if not cached:
            auto = cuts.Plan.model_validate(run.read("04_clean_cut.json")["plan"])
            plan = content.make_plan(auto, material, run.read("03_take_selection.json"))
            words = _transcript_edges(run)
            duration = run.reference.duration
            track = cuts.timeline(plan.cuts, duration, run.fps)

            def ratio() -> Measurement:
                return Measurement(track.cut_ratio <= cuts.MAX_CUT_RATIO,
                                   round(track.cut_ratio, 6), "원본 대비 제거 프레임 (중복 컷 합집합)")

            def cap(_: Measurement) -> None:
                nonlocal track
                track = cuts.cap_silence(plan.cuts, duration, run.fps)

            run.gate.add(Check(11, ratio, "≤ 25%", Verdict.BLOCK, cap))
            run.gate.run("plan")
            temporary, track = _checked_splice(run, plan, track, words)
            document = content.v21(plan, track, words, duration, True, material["restored"])
            protected, rows = content.review_rows(document)
            listing = ["# CUT LIST", "", f"제거 {len(track.removed)}구간 · {track.saved / run.fps:.3f}s"]
            if protected:
                listing.extend(["", "## 화면 지시어", "", *protected])
            listing.extend(["", "## 컷", "", *(rows or ["- 등록된 컷 없음."])])
            removed = render_media.recovery_clip(run.reference.path, run.reference.video, run.aligned,
                                                 plan, track, run.size, run.scratch)
            streams = probe(removed)["streams"]
            frames = next((int(s.get("nb_frames", 0)) for s in streams if s["codec_type"] == "video"), 0)
            recovery_good = frames == track.saved and (not track.saved or any(
                s["codec_type"] == "audio" for s in streams
            ))
            run.gate.add(Check(12, lambda: Measurement(
                recovery_good and bool(listing), {"frames": frames, "list": CUT_LIST},
            ), "CUT LIST 및 제거 프레임·음성 무결성"))
            run.gate.run("cut")
            run.project.backup([recovery])
            temporary.replace(edited)
            removed.replace(recovery)
            atomic_text(list_path, "\n".join(listing) + "\n")
            run.write(plan_path.name, document)
    document = run.read(plan_path.name)
    selected = cuts.timeline(content.load_plan(plan_path).cuts, run.reference.duration, run.fps)
    run.state.saved_seconds = selected.saved / run.fps
    counters = {name: sum(row["category"] == name and row["action"] == "CUT" for row in document["cuts"])
                for name in ("filler", "silence", "content", "manual")}
    run.manager.event("counter_update", step=CONTENT, counters=counters, saved_seconds=run.state.saved_seconds)
    protected, rows = content.review_rows(document)
    run.gate.review_sections.extend([("화면 지시어 확인", protected), ("CUT LIST", rows)])
    run.log(f"컷 {len(selected.removed)}구간 · 습관어 {counters['filler']} · 무음 {counters['silence']} "
            f"· {run.state.saved_seconds:.3f}s 절감")


def _checked_splice(run: Run, plan: cuts.Plan, track: cuts.EditTimeline, words: list[Word]):
    edited = run.scratch / "checked-voice.wav"
    joins = []
    recognizer = run.recognizer()

    boundary_file = run.work("05_boundary_audit.json")
    audit_id = data_hash([file_hash(run.aligned), file_hash(run.work("04_clean_cut.json")),
                          recognizer.fingerprint, run.fps])
    prior = run.read(boundary_file.name) if boundary_file.is_file() else {}
    trusted = set(prior.get("joins", ())) if prior.get("identity") == audit_id else set()

    def context_keys() -> dict[float, str]:
        result = {}
        for clock in track.joins:
            window = Span(max(0., clock - .32), min(track.duration, clock + .32))
            pieces = [(round((max(window.start, part.output.time.start) - part.output.time.start
                              + part.frames.time.start) * run.fps, 3),
                       round((min(window.end, part.output.time.end) - part.output.time.start
                              + part.frames.time.start) * run.fps, 3))
                      for part in track.retained if window.intersects(part.output.time)]
            result[clock] = data_hash(pieces)
        return result

    def splice() -> None:
        joins[:] = media.splice_pcm(run.aligned, edited, [part.frames for part in track.retained])

    def boundary() -> Measurement:
        spans = [Span(0, track.duration)]
        faults = checks.partial_words(track, words, spans)
        if faults:
            return issues(faults, "컷이 원본 단어 일부와 겹칩니다.")
        if not edited.is_file():
            splice()
        keys = context_keys()
        changed = [Span(clock, clock) for clock, key in keys.items() if key not in trusted]
        checked = checks.boundary_audio(recognizer, run.aligned, edited, run.scratch, track, words, changed)
        if checked.passed:
            return Measurement(True, {**checked.value, "reused": len(keys) - len(changed)}, checked.detail)
        return checked

    def adjust(measurement: Measurement) -> None:
        nonlocal track
        checks.preserve_speech(plan, measurement.value)
        updated = cuts.timeline(plan.cuts, run.reference.duration, run.fps)
        if updated != track:
            edited.unlink(missing_ok=True)
            track = updated

    run.gate.add(
        Check(10, boundary, "말끝 끊김 0건", Verdict.BLOCK, adjust),
        Check(32, lambda: issues(media.fade_issues(edited, joins), "오디오 접합 불연속"),
              "20ms 크로스페이드 · 불연속 0건", Verdict.BLOCK, lambda _: splice()),
    )
    run.gate.run("cut")
    run.write(boundary_file.name, {"identity": audit_id, "joins": sorted(trusted | set(context_keys().values()))})
    return edited, track


def _visual(run: Run) -> None:
    path = run.work(final.DRAFT_TIMELINE)
    canonical = run.work(final.TIMELINE)
    voice = run.work("06_draft_voice.wav")
    preset = run.work("style_preset.json")
    srt_path = run.work("06_subtitles.srt")
    analysis_path = run.work("06_source_analysis.json")
    scan_key = data_hash([1, run.state.inputs[run.reference.role].sha256, run.full_size,
                          run.reference.role == "screen" and "facecam" in run.sources, screen.ocr_identity()])
    key = data_hash([7, scan_key, file_hash(run.work(CUT_PLAN)), file_hash(run.work("04_clean_cut.json")),
                     run.fps, run.resolved.settings.no_period, run.resolved.settings.style,
                     [getattr(run.resolved.settings, name) for name in
                      ("style_pack", "subtitle_font", "thumbnail_accent", "sfx_gain_db", "bgm_duck_db")],
                     getattr(run.state, "overrides", {}).get("edit_preset")])
    with run.manager.step(run.state, VISUAL, key, [path, srt_path, voice, analysis_path, preset], gate=run.gate) as cached:
        if not cached:
            prior = run.read(path.name).get("version", 0) if path.is_file() else 0
            saved = run.read(analysis_path.name) if analysis_path.is_file() else {}
            if saved.get("key") != scan_key:
                saved = {"key": scan_key, **composition.analysis(run)}
                run.write(analysis_path.name, saved)
            plan = content.load_plan(run.work(CUT_PLAN))
            track = cuts.timeline(plan.cuts, run.reference.duration, run.fps)
            document = composition.build(run, track, _transcript_edges(run), saved, {}, prior + 1)
            run.write(path.name, document)
            run.write(preset.name, document["style"])
            run.write(canonical.name, document)
            cues = visual.read_cues(document)
            atomic_text(srt_path, subs.srt(cues))
            if any(c["role"] == "hook" for c in document["clips"]):
                composition.voice_track(run, document, voice)
            else:
                shutil.copyfile(run.work("05_edited_voice.wav"), voice)
    document = run.read(path.name)
    if not canonical.is_file():
        run.write(canonical.name, document)
    run.gate.review_sections.insert(0, ("개인정보 블러", composition.privacy_rows(document)))
    run.manager.event("counter_update", step=VISUAL, counters={
        "subs": len(document["subtitles"]), "zoom": len(document["zoom_events"]),
        "blur": len(document["blur_masks"]),
    })


def _rough(run: Run, from_approved_edit: bool = False) -> None:
    document = run.read(final.DRAFT_TIMELINE)
    draft = run.work(render_media.DRAFT)
    qa, review, structured = (run.work(name) for name in ("07_rough_qa.json", "07_rough_review.md", "07_rough_report.json"))
    pcm = run.work("06_draft_voice.wav")
    recognizer = run.recognizer()
    key = data_hash([3, file_hash(run.work(final.DRAFT_TIMELINE)), file_hash(pcm),
                     run.size, run.fps, run.resolved.preflight, recognizer.fingerprint])
    approval = run.state.rough_approval
    if approval and draft.is_file() and approval.get("sha256") == file_hash(draft):
        if from_approved_edit:
            approval["revised_draft_key"] = key
            run.manager.save(run.state)
        if approval.get("revised_draft_key") == key:
            run.log("승인된 가편집을 보존하고 변경 사항을 본편에 반영합니다.")
            return
    artifacts = [draft, qa, review, structured, *render_media.chunk_outputs(run.project, document)]
    with run.manager.step(run.state, ROUGH, key, artifacts, gate=run.gate) as cached:
        if not cached:
            cues = visual.read_cues(document)
            duration = document["total_output_duration_sec"]
            chunks = render_media.render_chunks(run.project, document, cues, run.reference.path,
                                                run.reference.video, pcm, run.size, run.fps,
                                                run.scratch, run.log)
            clean, staged = run.scratch / "draft-video.mp4", run.scratch / "draft-mux.mp4"
            video.concat(chunks, run.scratch, clean)
            master = quality.master_audio(pcm, run.scratch, run.gate)
            media.mux(clean, master, staged)
            run.gate.add(
                Check("OUTPUT", lambda: Measurement(*video.stream_integrity(
                    staged, run.size, run.fps, cues, expected_frames=round(duration * run.fps),
                )), "해상도·fps·프레임 수, 음성 있음, 길이 차 < 0.1s"),
                Check(33, lambda: issues(video.frame_issues(staged, Span(0, duration), []),
                                         "의도하지 않은 화면 정지 또는 블랙"), "정지 / 블랙 0건"),
                Check(26, lambda: quality.compare_output(recognizer, staged, cues),
                      "큐별 문자 유사도 ≥ 0.60", Verdict.ESCALATE),
                Check(36, lambda: quality.backup(run.project, [draft, qa, review]), "직전 가편집 보관"),
                Check(1, lambda: quality.unchanged(run.project, run.original), "등록 원본 해시 불변"),
            )
            run.gate.run("verify")
            run.gate.run("publish")
            run.gate.run("prepare")
            staged.replace(draft)
            _report(run.project, run.manager, run.gate, document)
            for source, destination in ((run.project.output / "qa.json", qa),
                                        (run.project.output / "review_list.md", review), (run.work(REPORT), structured)):
                shutil.copyfile(source, destination)
    approval = run.state.rough_approval
    if approval and approval.get("input_hash") == key and approval.get("sha256") == file_hash(draft):
        run.log("가편집 승인 기록이 유효합니다.")
        return
    run.state.rough_approval = None
    for source, destination in ((qa, run.project.output / "qa.json"),
                                (review, run.project.output / "review_list.md"), (structured, run.work(REPORT))):
        shutil.copyfile(source, destination)
    run.manager.wait(run.state, f"가편집을 확인해 주세요. {draft} · 검토 목록 {review}")


def _report(project: Project, manager: StateManager, gate: Gate, document: dict | None = None) -> None:
    gate.write()
    payload = gate.structured(manager.run_id)
    if document:
        payload["review_list_top"][:0] = composition.privacy_evidence(document)
    atomic_text(project.work / REPORT, json_text(payload))


def approve(project: Project, *, flags: dict | None = None) -> None:
    manager = StateManager(project)
    draft = project.work / render_media.DRAFT
    with project.locked():
        state = manager.load()
        step = state.steps.get(ROUGH)
        if not step or not manager.checkpoint_valid(step):
            raise ProjectError("유효한 가편집을 먼저 만들어 확인해 주세요.")
        shown = step.input_hash, file_hash(draft)
    # Validate against current inputs. If anything causes a new draft, require a new review.
    execute(project, flags=flags)
    with project.locked():
        manager = StateManager(project)
        state = manager.load()
        step = state.steps.get(ROUGH)
        if (state.current_step != ROUGH or not step or not manager.checkpoint_valid(step)
                or shown != (step.input_hash, file_hash(draft))):
            raise ProjectError("가편집이 갱신됐습니다. 새 영상과 검토 목록을 확인해 주세요.")
        state.rough_approval = {"input_hash": shown[0], "sha256": shown[1]}
        step.status = "DONE"
        manager.ready(state)
        manager.event("live_log", step=ROUGH, message="사용자가 가편집을 승인했습니다.")
        print("가편집 승인을 기록했습니다.", flush=True)
    execute(project, final.UPLOAD, flags=flags)


def resume(project: Project, *, strict_editorial: bool = False) -> None:
    state = StateManager(project).load()
    execute(project, final.UPLOAD if state.rough_approval else ROUGH, strict_editorial=strict_editorial)


def revise(project: Project, updates: dict) -> None:
    allowed = {"moves", "insertions", "pip_overrides", "disable_zoom_at", "disable_motion_at",
               "motion_overlays", "chapters", "audio_mix", "sfx", "bgm", "no_period", "hook"}
    if not isinstance(updates, dict) or set(updates) - allowed:
        raise ProjectError("지원하는 구성·믹스·줌·PIP·자막 수정 설정을 확인해 주세요.")
    def replace(run: Run) -> None:
        if not run.state.rough_approval:
            raise ProjectError("구성 재편집 전에 가편집을 승인해 주세요.")
        prior = final.revisions(run)
        revised = {**prior, **updates}
        if "audio_mix" in updates:
            revised["audio_mix"] = {**prior.get("audio_mix", {}), **updates["audio_mix"]}
        final.revision_inputs(run, revised)
        run.write(final.REVISIONS, revised)
    execute(project, final.UPLOAD, change=replace)


def import_asset(project: Project, source: Path, kind: str) -> str:
    source = source.expanduser().resolve()
    if not source.is_file() or kind not in {"insert", "sfx", "bgm"}:
        raise ProjectError("삽입 영상 또는 효과음·배경음 파일을 선택해 주세요.")
    suffix = source.suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        raise ProjectError("미디어 확장자를 확인해 주세요.")
    required = "video" if kind == "insert" else "audio"
    if not any(row["codec_type"] == required for row in probe(source)["streams"]):
        raise ProjectError(f"파일에 필요한 {required} 스트림이 없습니다.")
    with project.locked(), TemporaryDirectory(dir=project.work) as work:
        manager = StateManager(project)
        state = manager.load()
        if state.mode == "gen":
            raise ProjectError("EDIT 프로젝트가 필요합니다.")
        digest = file_hash(source)
        folder = project.original / "edit_assets"
        project.mkdir(folder)
        filename = f"{kind}-{digest[:24]}{suffix}"
        target = folder / filename
        if target.is_symlink() or target.exists() and file_hash(target) != digest:
            raise ProjectError("다른 에셋이 이미 등록되어 있습니다.")
        if not target.is_file():
            pending = Path(work) / filename
            shutil.copy2(source, pending)
            if file_hash(pending) != digest:
                raise ProjectError("복사 중 원본 에셋이 변경되었습니다.")
            pending.replace(target)
        manager.register_raw(state, project.snapshot_original())
        manager.save(state)
    return target.relative_to(project.root).as_posix()


def choose_take(project: Project, line: int, choice: str) -> None:
    def choose(run: Run) -> None:
        path = run.work("03_take_selection.json")
        if not path.is_file():
            raise ProjectError("먼저 speedcut edit plan으로 대본 후보를 만들어 주세요.")
        record = next((row for row in run.read(path.name)["script_lines"] if row["line_no"] == line), None)
        if not record or choice not in {"KEEP", *(item["take_id"] for item in record["candidates"])}:
            raise ProjectError("해당 대본 행에서 선택 가능한 테이크가 아닙니다.")
        data = _data(run)
        selected = next((item for item in record["candidates"] if item["take_id"] == choice), {})
        data.setdefault("takes", {})[str(line)] = {
            "text": record["script_text"], "choice": choice,
            "start": selected.get("start"), "end": selected.get("end"),
        }
        run.write(DECISIONS, data)
    execute(project, TAKES, change=choose)


def restore(project: Project, ids: list[int], *, toggle: bool = False) -> None:
    def update(run: Run) -> None:
        if not run.work(CUT_PLAN).is_file():
            raise ProjectError("먼저 speedcut edit plan으로 컷을 계획해 주세요.")
        rows = {row["cut_id"]: row for row in run.read(CUT_PLAN)["cuts"] if "decision_key" in row}
        if missing := set(ids) - rows.keys():
            raise ProjectError(f"복원할 수 없는 컷 번호입니다. {', '.join(map(str, sorted(missing)))}")
        data = _data(run)
        previous = set(data.get("restored", []))
        keys = {rows[cut_id]["decision_key"] for cut_id in ids}
        if toggle and not any(rows[cut_id]["action"] == "CUT" or rows[cut_id]["restored"]
                              for cut_id in ids):
            raise ProjectError("품질 기준으로 유지한 컷은 여기서 다시 삭제할 수 없습니다.")
        data["restored"] = sorted(previous ^ keys if toggle else previous | keys)
        run.write(DECISIONS, data)
    execute(project, change=update, rollback_cut=toggle, from_approved_edit=True)


def cut(project: Project, window: str, reason: str) -> None:
    start, end = _time_range(window)
    def update(run: Run) -> None:
        if end > run.reference.duration or start < 0 or end <= start:
            raise ProjectError("컷 범위를 원본 영상 길이 안에서 입력해 주세요.")
        candidate = cuts.Cut(id=1, start=start, end=end, type="manual", reason=reason)
        if not cuts.timeline([candidate], run.reference.duration, run.fps).saved:
            raise ProjectError("삭제할 전체 프레임이 포함된 범위를 입력해 주세요.")
        data = _data(run)
        items = data.setdefault("content", [])
        entry = candidate.model_dump(exclude={"id", "source", "enabled", "decision_key"})
        if entry not in items:
            items.append(entry)
        run.write(DECISIONS, data)
    execute(project, change=update, rollback_cut=True, from_approved_edit=True)


def _time_range(value: str) -> tuple[float, float]:
    def seconds(text: str) -> float:
        if not re.fullmatch(r"(?:\d+:){0,2}\d+(?:\.\d+)?", text.strip()):
            raise ProjectError(f"시각 형식은 MM:SS 또는 HH:MM:SS입니다. {text}")
        total = 0.0
        for index, number in enumerate(map(float, text.split(":"))):
            if not isfinite(number) or (index and number >= 60):
                raise ProjectError(f"유효한 시각을 입력해 주세요. {text}")
            total = 60 * total + number
        return total
    parts = value.split("-", 1)
    if len(parts) != 2:
        raise ProjectError("컷 범위를 시작-끝으로 입력해 주세요.")
    return seconds(parts[0]), seconds(parts[1])


def selftest(project: Project, *, flags: dict | None = None) -> None:
    from speedcut.edit.fixture import generate

    # initialize copies the three inputs into the project before the temporary files go away.
    with TemporaryDirectory() as directory:
        fixture = Path(directory)
        generate(fixture)
        initialize(project, fixture / "screen.mp4", face=fixture / "facecam.mp4",
                   audio=fixture / "external_audio.m4a", run=False)
    execute(project, flags={"model": "small", **(flags or {})})
    report = StateManager(project).load()
    if report.current_step != ROUGH or report.status != "WAITING_HUMAN_REVIEW" or report.saved_seconds <= 0:
        raise ProjectError("시험 편집에서 컷 또는 07 휴먼 체크포인트를 확인하지 못했습니다.")
