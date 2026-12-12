"""The project manifest, resumable stage checkpoints, and UI events."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from speedcut.core.dependency_graph import DEPENDENCIES, stage_progress
from speedcut.project import Project, ProjectError, atomic_text, file_hash, json_text
from speedcut.qa import Gate, Verdict


Mode = Literal["gen", "longform", "shorts", "film"]
QAStatus = Literal["PASS", "AUTO_FIX", "ESCALATE", "BLOCK"]
ProjectStatus = Literal["READY", "RUNNING", "WAITING_HUMAN_REVIEW", "WAITING_CLAUDE", "DONE", "BLOCKED"]
StepStatus = Literal["PENDING", "RUNNING", "WAITING_REVIEW", "DONE", "BLOCKED"]


class InputAsset(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration_sec: float | None = None


class StyleConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    style_pack: str = "dark_tech_talk"
    color_scheme: str = "A_signature_amber"
    subtitle_font: str = "Pretendard"
    thumbnail_accent: str = "yellow"
    style_note_hash: str | None = None


class Step(BaseModel):
    status: StepStatus
    input_hash: str
    elapsed_sec: float = 0
    qa_status: QAStatus | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)
    checks: list[dict] = Field(default_factory=list)
    error: str | None = None


class ProjectState(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str
    title_hint: str = ""
    mode: Mode
    linked_shorts_ids: list[str] = Field(default_factory=list)
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    resolution: tuple[int, int] = (1920, 1080)
    fps: int = 30
    inputs: dict[str, InputAsset | None] = Field(default_factory=lambda: {
        "screen": None, "facecam": None, "external_audio": None, "script": None,
    })
    style_config: StyleConfig = Field(default_factory=StyleConfig)
    ai_generated_assets_used: bool = False
    status: ProjectStatus = "READY"
    current_step: str | None = None
    saved_seconds: float = 0
    steps: dict[str, Step] = Field(default_factory=dict)
    run_options: dict = Field(default_factory=dict)
    last_error: str | None = None
    rough_approval: dict | None = None


class StateManager:
    """Use under the project lock so events and checkpoints share one writer."""

    def __init__(self, project: Project):
        self.project = project
        self.path = project.root / "project.json"
        self.events = project.work / "events.jsonl"
        self.run_id = uuid4().hex
        self.completed_now: set[str] = set()

    def initialize(self, mode: Mode, *, title: str = "", **extra) -> ProjectState:
        from speedcut.settings import capture_preferences

        data = ProjectState(project_id=self.project.root.name, title_hint=title, mode=mode, **extra)
        capture_preferences(self.project)
        self.save(data)
        return data

    def load(self) -> ProjectState:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if "project_id" not in raw:
            raw["project_id"] = self.project.root.name
        if "mode" not in raw:
            raw["mode"] = "gen" if raw.get("kind", "gen") == "gen" else "longform"
        return ProjectState.model_validate(raw)

    def save(self, state: ProjectState) -> None:
        atomic_text(self.path, json_text(state.model_dump(mode="json")))

    def event(self, event_type: str, **data) -> None:
        row = {
            "type": event_type, "at": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id, "project_id": self.project.root.name, **data,
        }
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        if self.events.is_symlink():
            raise ProjectError("이벤트 로그 경로에 심볼릭 링크가 있습니다.")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self.events, flags, 0o600)
        with os.fdopen(descriptor, "ab", buffering=0) as file:
            file.write(line.encode("utf-8"))
            os.fsync(file.fileno())

    def register_raw(self, state: ProjectState, snapshot: dict[str, tuple[str, int]]) -> None:
        folder = self.project.original.relative_to(self.project.root)
        previous = {asset.path: asset for asset in state.inputs.values() if asset}
        state.inputs = {
            key: asset for key, asset in state.inputs.items()
            if not key.startswith(("raw:", "tts:")) and key != "storyboard"
        }
        reserved = {asset.path for asset in state.inputs.values() if asset}
        for name, (digest, _) in snapshot.items():
            path = (folder / name).as_posix()
            if path in reserved:
                continue
            key = "storyboard" if name == "storyboard.json" else f"raw:{name}"
            prior = previous.get(path)
            duration = prior.duration_sec if prior and prior.sha256 == digest else None
            state.inputs[key] = InputAsset(path=path, sha256=digest, duration_sec=duration)

    def begin(self, state: ProjectState, options: dict) -> None:
        state.status = "RUNNING"
        state.last_error = None
        state.run_options = options
        self.save(state)
        self.event("step_progress", status="RUNNING", step=state.current_step)

    def finish(self, state: ProjectState) -> None:
        state.status = "DONE"
        self.save(state)
        self.event("step_progress", status="DONE", step=state.current_step, progress=1.0)

    def ready(self, state: ProjectState) -> None:
        state.status = "READY"
        self.save(state)
        self.event("step_progress", status="READY", step=state.current_step,
                   rough_approved=bool(state.rough_approval))

    def wait(self, state: ProjectState, message: str) -> None:
        state.status = "WAITING_HUMAN_REVIEW"
        step = state.current_step
        if step in state.steps:
            state.steps[step].status = "WAITING_REVIEW"
        self.save(state)
        self.event("step_progress", status="WAITING_HUMAN_REVIEW", step=step,
                   message=message, progress=stage_progress(step, completed=True))
        print(message, flush=True)

    def wait_for_claude(self, state: ProjectState, name: str, fingerprint: str, message: str) -> None:
        state.status = "WAITING_CLAUDE"
        state.current_step = name
        state.steps[name] = Step(status="WAITING_REVIEW", input_hash=fingerprint)
        self.save(state)
        self.event("step_progress", status=state.status, step=name, message=message,
                   progress=stage_progress(name, completed=False))
        print(message, flush=True)

    def checkpoint_valid(self, step: Step) -> bool:
        return step.status in {"DONE", "WAITING_REVIEW"} and self._valid(step.artifacts)

    def blocked(self, state: ProjectState, error: BaseException) -> None:
        state.status = "BLOCKED"
        state.last_error = str(error) or type(error).__name__
        self.save(state)
        self.event("qa_alert", status="BLOCKED", step=state.current_step, message=state.last_error)

    def _artifacts(self, paths: list[Path]) -> dict[str, str]:
        return {path.relative_to(self.project.root).as_posix(): file_hash(path) for path in paths}

    def _valid(self, artifacts: dict[str, str]) -> bool:
        if not artifacts:
            return False
        for name, digest in artifacts.items():
            path = self.project.root / name
            try:
                path.resolve().relative_to(self.project.root)
                if not path.is_file() or file_hash(path) != digest:
                    return False
            except (OSError, ValueError):
                return False
        return True

    @contextmanager
    def step(self, state: ProjectState, name: str, fingerprint: str, outputs: list[Path],
             *, gate: Gate | None = None, force: bool = False) -> Iterator[bool]:
        parents = DEPENDENCIES.get(name, ())
        missing = [parent for parent in parents
                   if parent not in state.steps or state.steps[parent].status != "DONE"]
        if missing:
            raise ProjectError(f"{name}의 선행 체크포인트가 필요합니다. {', '.join(missing)}")
        prior = state.steps.get(name)
        state.current_step = name
        expected = {path.relative_to(self.project.root).as_posix() for path in outputs}
        if (not force and prior and prior.status in {"DONE", "WAITING_REVIEW"} and prior.input_hash == fingerprint
                and set(prior.artifacts) == expected and self._valid(prior.artifacts)):
            if gate:
                gate.restore(prior.checks)
            self.save(state)
            self.event("step_progress", step=name, status="SKIPPED", elapsed_sec=0,
                       progress=stage_progress(name, completed=True))
            print(f"CHECKPOINT HIT {name}", flush=True)
            yield True
            return

        started = monotonic()
        before = set(gate.results) if gate else set()
        step = Step(status="RUNNING", input_hash=fingerprint)
        state.steps[name] = step
        self.save(state)
        self.event("step_progress", step=name, status="RUNNING",
                   progress=stage_progress(name, completed=False))
        print(f"CHECKPOINT RUN {name}", flush=True)
        try:
            yield False
            step.artifacts = self._artifacts(outputs)
        except BaseException as exc:
            step.status = "BLOCKED"
            step.error = str(exc) or type(exc).__name__
            step.elapsed_sec = round(monotonic() - started, 3)
            if gate:
                step.checks = [row for number, row in gate.results.items() if number not in before]
                if any(row["verdict"] == Verdict.BLOCK for row in step.checks):
                    step.qa_status = "BLOCK"
            self.save(state)
            raise
        self.completed_now.add(name)
        step.status = "DONE"
        step.elapsed_sec = round(monotonic() - started, 3)
        if gate:
            step.checks = [row for number, row in gate.results.items() if number not in before]
            verdicts = {row["verdict"] for row in step.checks}
            step.qa_status = next((verdict.value for verdict in
                                   (Verdict.BLOCK, Verdict.ESCALATE, Verdict.AUTO_FIX, Verdict.PASS)
                                   if verdict in verdicts), None)
        self.save(state)
        self.event("step_progress", step=name, status="DONE", elapsed_sec=step.elapsed_sec,
                   qa_status=step.qa_status, progress=stage_progress(name, completed=True))
        for row in step.checks:
            if row["verdict"] == Verdict.ESCALATE:
                self.event("qa_alert", step=name, check_id=row["id"], status="ESCALATE",
                           message=row["detail"])
