from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from speedcut import memory, system
from speedcut.cli import DEMO
from speedcut.core import claude_status
from speedcut.project import Project, atomic_text, json_text
from speedcut.settings import resolve_settings


def test_candidate_conflict_requires_decision_and_preserves_both_tagged_values(tmp_path, monkeypatch):
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    project = Project(tmp_path / "projects/first")
    project.initialize(DEMO)

    def candidate(utterance, value):
        raw = memory.enqueue(project, {"utterance": utterance})
        return memory.log(project, memory.Entry.model_validate({
            "feedback_id": raw["id"], "classification": "EXPLICIT_RULE",
            "category": "subtitle", "proposed_rule": utterance,
            "machine_constraint": {"key": "subtitle.strip_trailing_period", "value": value},
        }), home=tmp_path)["candidate_id"]

    first = candidate("마침표 빼기", True)
    memory.decide(first, "accept", home=tmp_path)
    newer = candidate("마침표 유지", False)
    assert memory.view(tmp_path)["candidates"][0]["conflicts_with"] == [f"RULE-{first[5:]}"]
    memory.decide(newer, "exception", condition="lecture", home=tmp_path)
    assert not resolve_settings(project, home=tmp_path).settings.no_period
    next_project = Project(tmp_path / "projects/second")
    next_project.initialize(DEMO)
    assert resolve_settings(next_project, home=tmp_path).settings.no_period
    config = next_project.root / "project.json"
    atomic_text(config, json_text({**json.loads(config.read_text()), "tags": ["lecture"]}))
    assert not resolve_settings(next_project, home=tmp_path).settings.no_period
    assert len(list((tmp_path / "user_memory/history").iterdir())) == 2


def test_claude_status_local_precedence_and_stale_fallback(tmp_path):
    project = Project(tmp_path / "projects/first")
    project.initialize(DEMO)
    claude_status.write("working", home=tmp_path)
    local = claude_status.write("idle", project)
    assert claude_status.read(project, tmp_path)["status"] == "idle"
    atomic_text(local, json_text({"status": "idle", "at": (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()}))
    assert claude_status.read(project, tmp_path)["status"] == "working"


def test_engine_update_reset_preserves_projects_and_local_env(tmp_path):
    def release(path: Path, version: str):
        for name in system.RELEASE_FILES:
            file = path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json_text({"version": version}) if name == "version.json" else version)
        return path

    base = tmp_path / "installed"
    live = release(base / "engine", "1.0.0")
    source = release(tmp_path / "release", "1.0.1")
    for item in ("engine/.env", "projects/original.txt", "user_memory/my_style_note.md"):
        path = base / item
        path.parent.mkdir(exist_ok=True)
        path.write_text("unchanged")
    system.register_baseline(base)
    assert not system.engine_change("update", source=source, home=base)["applied"]
    applied = system.engine_change("update", source=source, apply=True, home=base)
    assert applied["from_version"] == "1.0.0" and applied["to_version"] == "1.0.1"
    assert (live / "speedcut/cli.py").read_text() == "1.0.1"
    reset = system.engine_change("factory-reset", snapshot_memory=True, apply=True, home=base)
    assert (base / "backups" / reset["backup"] / "user_memory/my_style_note.md").read_text() == "unchanged"
    assert (live / "speedcut/cli.py").read_text() == "1.0.0"
    assert all((base / name).read_text() == "unchanged" for name in
               ("engine/.env", "projects/original.txt", "user_memory/my_style_note.md"))


def test_redaction_masks_sensitive_diagnostic_values():
    supplied = {
        "demo@example.test": "reach demo@example.test",
        "private_pass": '{"password":"private_pass"}',
        "credential-private-12345": "session_token=credential-private-12345",
        "123.fake.token": "Authorization: Bearer 123.fake.token",
        "path-private-string": "https://example.test/callback?code=path-private-string",
    }
    for sensitive, sample in supplied.items():
        assert sensitive not in system.redact(sample)
