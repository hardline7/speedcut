import json

import pytest

from speedcut.core.state_manager import StateManager
from speedcut.project import Project, data_hash
from speedcut.qa import Check, Gate, Measurement


def test_checkpoints_require_both_input_hash_and_artifact_integrity(tmp_path):
    project = Project(tmp_path)
    project.create_folders()
    state = StateManager(project)
    manifest = state.initialize("gen", title="체크포인트 검증")
    artifact = project.work / "output.txt"
    gate = Gate(project.output)
    gate.add(Check(2, lambda: Measurement(True), "안전한 경로"))
    fingerprint = data_hash("input A")
    state.begin(manifest, {"fake_tts": True})

    with state.step(manifest, "gen_prepare", fingerprint, [artifact], gate=gate) as reused:
        assert not reused
        artifact.write_text("first")
        gate.run("prepare")
    recorded = state.load()
    assert recorded.steps["gen_prepare"].qa_status == "PASS"
    assert len(recorded.steps["gen_prepare"].artifacts["work/output.txt"]) == 64

    recovered_gate = Gate(project.output)
    with state.step(recorded, "gen_prepare", fingerprint, [artifact], gate=recovered_gate) as reused:
        assert reused
    assert recovered_gate.report()[0]["passed"] == 1

    artifact.write_text("modified")
    with state.step(recorded, "gen_prepare", fingerprint, [artifact]) as reused:
        assert not reused
        artifact.write_text("rebuilt")
    with state.step(recorded, "gen_prepare", data_hash("input B"), [artifact]) as reused:
        assert not reused
        artifact.write_text("new input")
    state.finish(recorded)
    assert state.load().status == "DONE"

    events = [json.loads(line) for line in state.events.read_text().splitlines()]
    assert any(event["status"] == "SKIPPED" and event["elapsed_sec"] == 0 for event in events)
    assert events[-1]["status"] == "DONE"


def test_failed_stage_is_resumable_and_does_not_overwrite_good_artifacts(tmp_path):
    project = Project(tmp_path)
    project.create_folders()
    manager = StateManager(project)
    state = manager.initialize("gen")
    output = project.work / "audio.wav"
    key = data_hash("source")
    with manager.step(state, "gen_prepare", key, [output]):
        output.write_text("prior valid output")

    try:
        with manager.step(state, "gen_prepare", data_hash("changed source"), [output]):
            raise RuntimeError("test interruption")
    except RuntimeError as exc:
        manager.blocked(state, exc)
    persisted = manager.load()
    assert persisted.status == persisted.steps["gen_prepare"].status == "BLOCKED"
    assert output.read_text() == "prior valid output"
    manager.begin(persisted, {})
    with manager.step(persisted, "gen_prepare", data_hash("changed source"), [output]) as reused:
        assert not reused
        output.write_text("new valid output")


def test_step_dependency_must_be_satisfied(tmp_path):
    project = Project(tmp_path)
    project.create_folders()
    manager = StateManager(project)
    state = manager.initialize("gen")
    from speedcut.project import ProjectError

    with pytest.raises(ProjectError, match="gen_prepare"):
        with manager.step(state, "gen_motion", data_hash("source"), []):
            pytest.fail("선행 입력 없이 실행하면 안 됩니다.")
