"""Reviewable user rules, audit history, and the Claude feedback handoff."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from speedcut import filelock
from speedcut.project import Project, ProjectError, Settings, atomic_text, json_text, speedcut_home
from speedcut.settings import KEYS, RULE, machine_fields


CANDIDATES = "learning_candidates.json"
STYLE = "my_style_note.md"
NOTES = "louis_notes.md"
CLASSIFICATIONS = ("ONE_OFF", "EXPLICIT_RULE", "RECURRING_PATTERN")
ID = r"^[0-9a-f]{32}$"
RULE_ID = re.compile(r"^RULE-[\w-]+$")


class Constraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    value: Any
    condition: str | None = Field(default=None, pattern=r"^[\w-]{1,48}$")
    target_gate: str | None = Field(default=None, pattern=r"^QG-\d\d$")


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feedback_id: str = Field(pattern=ID)
    classification: Literal["ONE_OFF", "EXPLICIT_RULE", "RECURRING_PATTERN"]
    category: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    proposed_rule: str | None = Field(default=None, min_length=1, max_length=300)
    machine_constraint: Constraint | None = None
    reflection: str | None = Field(default=None, max_length=500)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check_text(text: str) -> str:
    flat = " ".join(text.split())
    if not flat or "<!--" in flat or "-->" in flat:
        raise ProjectError("규칙 문구를 일반 텍스트 한 줄로 작성해 주세요.")
    return flat


def _constraint(entry: Entry) -> dict:
    from speedcut.edit import style

    if not entry.machine_constraint or not entry.proposed_rule:
        raise ProjectError("학습 분류에는 proposed_rule과 machine_constraint가 필요합니다.")
    constraint = entry.machine_constraint.model_dump(exclude_none=True)
    key = KEYS.get(constraint["key"], constraint["key"])
    permitted = {"no_period", "style", "style_pack", "subtitle_font", "thumbnail_accent",
                 "voice", "fillers", "hint", "model", "sfx_gain_db", "bgm_duck_db"}
    if key not in permitted:
        raise ProjectError("지원하는 학습 설정 키를 사용해 주세요.")
    value = constraint["value"]
    normalized = Settings.model_validate({key: value}, strict=True)
    if key in {"style_pack", "subtitle_font", "thumbnail_accent"} and value is not None:
        field = "pack_id" if key == "style_pack" else key
        style.resolve({field: value})
    rendered = json.dumps(getattr(normalized, key), ensure_ascii=False)
    if "<!--" in rendered or "-->" in rendered:
        raise ProjectError("설정 값에서 HTML 주석 문자를 제거해 주세요.")
    if key == "fillers" and len(value) > 50:
        raise ProjectError("커스텀 습관어를 50개 이하로 줄여 주세요.")
    return {**constraint, "key": key, "value": getattr(normalized, key)}


def _load(path: Path, default):
    if path.is_symlink():
        raise ProjectError(f"메모리 심볼릭 링크를 확인해 주세요. {path.name}")
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _text(path: Path) -> str:
    if path.is_symlink():
        raise ProjectError(f"메모리 심볼릭 링크를 확인해 주세요. {path.name}")
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _folder(home: Path | None) -> Path:
    folder = (home or speedcut_home()) / "user_memory"
    if folder.is_symlink():
        raise ProjectError("user_memory 디렉터리를 확인해 주세요.")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _apply(folder: Path, changes: dict[str, str]) -> None:
    for name, content in changes.items():
        target = folder / name
        _text(target)
        atomic_text(target, content)
    (folder / ".learning-pending.json").unlink(missing_ok=True)


@contextmanager
def _locked(home: Path | None = None):
    folder = _folder(home)
    path = folder / ".learning.lock"
    if path.is_symlink():
        raise ProjectError("메모리 잠금 경로를 확인해 주세요.")
    with path.open("a") as file:
        filelock.lock(file)
        pending = _load(folder / ".learning-pending.json", {})
        if pending:
            if not set(pending) <= {STYLE, NOTES, CANDIDATES, "rule_usage.json"}:
                raise ProjectError("메모리 복구 기록을 확인해 주세요.")
            _apply(folder, pending)
        yield folder


def _commit(folder: Path, changes: dict[str, str], *, snapshot: bool = False) -> None:
    if snapshot:
        history = folder / "history"
        if history.is_symlink():
            raise ProjectError("메모리 이력 경로를 확인해 주세요.")
        path = history / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S.%fZ}-{uuid4().hex[:6]}"
        path.mkdir(parents=True)
        for name in changes:
            if (folder / name).is_file():
                atomic_text(path / name, _text(folder / name))
    atomic_text(folder / ".learning-pending.json", json_text(changes))
    _apply(folder, changes)


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in _text(path).splitlines() if line.strip()]


def _rules(note: str, *, enabled: bool = True):
    for line in note.splitlines():
        match = RULE.match(line)
        if not match or (enabled and match[2] != "enabled"):
            continue
        fields = machine_fields(line)
        key = fields.get("key")
        if key:
            yield match[1], line, {**fields, "key": KEYS.get(key, key)}


def _conflicts(note: str, constraint: dict) -> list[str]:
    return [id_ for id_, _, fields in _rules(note) if constraint["key"] == fields["key"]
            and constraint.get("condition") == fields.get("condition") and constraint["value"] != fields.get("value")]


def _state(folder: Path) -> dict:
    payload = _load(folder / CANDIDATES, {"candidates": [], "observations": {}})
    return {"candidates": payload, "observations": {}} if isinstance(payload, list) else payload


def _view(folder: Path, state: dict) -> dict:
    note = _text(folder / STYLE)
    rows = state.get("candidates", [])
    return {"style_note": note, "louis_notes": _text(folder / NOTES),
            "candidates": [{**row, "conflicts_with": _conflicts(note, row["machine_constraint"])}
                           if row["status"] == "pending" else row for row in rows],
            "decision_available": True}


def view(home: Path | None = None) -> dict:
    with _locked(home) as folder:
        return _view(folder, _state(folder))


@contextmanager
def _feedback_lock(project: Project):
    if not (project.root / "project.json").is_file():
        raise ProjectError("피드백을 기록할 프로젝트를 먼저 초기화해 주세요.")
    project.mkdir(project.work)
    path = project.asset("work/.feedback.lock")
    with path.open("a") as file:
        filelock.lock(file)
        yield


def enqueue(project: Project, fields: dict) -> dict:
    utterance = fields["utterance"].strip()
    if not utterance:
        raise ProjectError("수정 요청을 입력해 주세요.")
    with _feedback_lock(project):
        path = project.asset("work/feedback_inbox.jsonl")
        row = {**fields, "utterance": utterance, "id": uuid4().hex,
               "status": "queued", "created_at": now()}
        content = _text(path)
        atomic_text(path, content + json.dumps(row, ensure_ascii=False) + "\n")
    return row


def export(project: Project) -> Path:
    from speedcut.feedback_classifier import hint

    with _feedback_lock(project):
        inbox = _records(project.asset("work/feedback_inbox.jsonl"))
        done = {row["feedback_id"] for row in _records(project.asset("work/session_feedback.jsonl"))}
        rows = [{**row, "hint": hint(row)} for row in inbox if row["id"] not in done]
        path = project.asset("work/feedback_export.json")
        atomic_text(path, json_text({"project": project.root.name, "pending": rows}))
    return path


def log(project: Project, entry: Entry, *, home: Path | None = None) -> dict:
    with _feedback_lock(project):
        session = project.asset("work/session_feedback.jsonl")
        rows = _records(session)
        saved = next((row for row in rows if row["feedback_id"] == entry.feedback_id), None)
        if saved:
            return saved
        raw = next((row for row in _records(project.asset("work/feedback_inbox.jsonl"))
                    if row["id"] == entry.feedback_id), None)
        if raw is None:
            raise ProjectError("이 프로젝트의 피드백 inbox에 해당 ID가 없습니다.")
        record = {**entry.model_dump(exclude_none=True), "project": project.root.name,
                  "utterance": raw["utterance"], "timecode": raw.get("timecode"), "classified_at": now()}
        if entry.classification != "ONE_OFF":
            rule = _check_text(entry.proposed_rule or "")
            constraint = _constraint(entry)
            with _locked(home) as folder:
                state = _state(folder)
                observations = state.setdefault("observations", {})
                stable = json.dumps(constraint, ensure_ascii=False, sort_keys=True)
                evidence = observations.setdefault(stable, [])
                if not any(row["feedback_id"] == entry.feedback_id for row in evidence):
                    evidence.append({"project": project.root.name, "utterance": raw["utterance"],
                                     "feedback_id": entry.feedback_id, "count": 1})
                candidates = state.setdefault("candidates", [])
                candidate = next((row for row in candidates if row["machine_constraint"] == constraint), None)
                if candidate:
                    candidate["evidence"] = evidence
                elif entry.classification == "EXPLICIT_RULE" or len(evidence) >= 2:
                    candidate = {"id": f"CAND-{uuid4().hex[:10]}", "category": entry.category,
                                 "detection_type": entry.classification, "proposed_rule": rule,
                                 "machine_constraint": constraint, "evidence": evidence,
                                 "conflicts_with": None, "status": "pending", "created_at": now(),
                                 "reflection": _check_text(entry.reflection) if entry.reflection else None}
                    candidates.insert(0, candidate) if entry.classification == "EXPLICIT_RULE" else candidates.append(candidate)
                if candidate:
                    record["candidate_id"] = candidate["id"]
                _commit(folder, {CANDIDATES: json_text(state)})
        atomic_text(session, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in [*rows, record]))
    return record


def decide(id_: str, action: str, *, condition: str | None = None, home: Path | None = None) -> dict:
    if action not in {"accept", "replace", "exception", "reject"}:
        raise ProjectError("승인, 교체, 조건부 예외 또는 거절을 선택해 주세요.")
    with _locked(home) as folder:
        state = _state(folder)
        row = next((row for row in state.get("candidates", []) if row["id"] == id_), None)
        if row is None or row["status"] != "pending":
            raise ProjectError("결정 대기 중인 학습 후보를 확인해 주세요.")
        constraint = row["machine_constraint"]
        note = _text(folder / STYLE)
        conflicts = _conflicts(note, constraint)
        if action == "accept" and conflicts:
            raise ProjectError("기존 규칙과 충돌합니다. 교체, 조건부 예외 또는 거절을 선택해 주세요.")
        if action == "exception":
            if not condition or not re.fullmatch(r"[\w-]{1,48}", condition):
                raise ProjectError("조건부 예외가 적용될 프로젝트 태그가 필요합니다.")
            constraint = {**constraint, "condition": condition}
            if _conflicts(note, constraint):
                raise ProjectError("이 태그에 충돌하는 기존 규칙이 있습니다.")
        changes = {}
        if action != "reject":
            if action == "replace":
                for existing, line, _ in _rules(note):
                    if existing in conflicts:
                        note = note.replace(line, re.sub(r"\|\s*enabled\s*\]", "| disabled]", line, count=1), 1)
            rule_id = row.get("rule_id") or f"RULE-{id_.removeprefix('CAND-')}"
            if not RULE_ID.fullmatch(rule_id):
                raise ProjectError("규칙 ID를 확인해 주세요.")
            origin = row["evidence"][-1]["project"]
            params = " ".join(f"{key}={json.dumps(value, ensure_ascii=False)}" for key, value in {
                **constraint, "applied_count": 0, "source_project": origin}.items())
            prefix = note.rstrip() or "# 내 스타일 노트\n\n## 승인된 영구 규칙"
            line = f"- [{rule_id} | {row['category']} | enabled] {row['proposed_rule']} <!-- {params} -->"
            changes[STYLE] = prefix + "\n" + line + "\n"
            reflection = _text(folder / NOTES).rstrip() or "# 루이 노트"
            lesson = row.get("reflection") or row["proposed_rule"]
            changes[NOTES] = reflection + f"\n\n- {now()[:10]} · {origin} · 다음 편 사전 체크 · {lesson}\n"
            row["rule_id"] = rule_id
            row["applied_constraint"] = constraint
        row.update(status="rejected" if action == "reject" else "approved", decision=action,
                   decided_at=now(), conflicts_with=conflicts)
        changes[CANDIDATES] = json_text(state)
        _commit(folder, changes, snapshot=True)
        return _view(folder, state)


def record_use(project: Project, sources: dict) -> None:
    ids = {value.split("/", 1)[1] for value in sources.values() if value.startswith("my_style_note.md/RULE-")}
    if not ids:
        return
    with _locked() as folder:
        usage = _load(folder / "rule_usage.json", {})
        delta = set()
        for rule_id in ids:
            projects = usage.setdefault(rule_id, [])
            if project.root.name not in projects:
                projects.append(project.root.name)
                delta.add(rule_id)
        if not delta:
            return
        note = _text(folder / STYLE)
        for rule_id, line, fields in _rules(note):
            if rule_id not in delta:
                continue
            count = max(int(fields.get("applied_count", 0)) + 1, len(usage[rule_id]))
            updated = re.sub(r"\bapplied_count=\d+", f"applied_count={count}", line, count=1)
            if updated == line and "applied_count" not in fields:
                updated = line.replace("-->", f" applied_count={count} -->", 1)
            note = note.replace(line, updated, 1)
        _commit(folder, {STYLE: note, "rule_usage.json": json_text(usage)})
