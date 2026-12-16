import json
import shutil

from fastapi.testclient import TestClient
import pytest

from dashboard.jobs import Jobs
from dashboard.server import create_app
from speedcut.core.state_manager import StateManager
from speedcut.film import concat_footage, footage, pipeline, script_footage, timeline, youtube_copy
from speedcut.media import ffmpeg, probe
from speedcut.project import Project, ProjectError, file_hash


def test_only_spoken_edits_switch_timing(tmp_path):
    project = Project(tmp_path / "edit")
    brief = pipeline.Brief(title="테스트", topic="실사", presentation="footage")
    state = type("State", (), {"model_extra": {"film_brief": brief.model_dump()}})()
    original = dict(title="영상", hook_title=["영상"], logline="", lines=[
        dict(id=1, narration="첫 줄", caption="첫 줄", visual=""),
        dict(id=2, narration="둘째 줄", caption="둘째 줄", visual="")])
    edit = pipeline.ScriptEdit(**original, revision="a"*64, edit_ending=True)

    def update():
        return pipeline._edit_script_payload(project, state, original, edit)[0]

    edit.lines[0].caption = "자막"
    assert "timing" not in update()
    edit.lines[0].tts = "발음"
    assert update()["timing"] == "narration"
    edit.lines[0].tts = None
    edit.lines.insert(1, pipeline.ScriptEditLine(narration="추가", caption="추가", visual=""))
    assert update()["timing"] == "narration"
    edit.lines = [edit.lines[0]]
    assert update()["timing"] == "narration"
    with pytest.raises(ProjectError, match="180초"):
        script_footage.speech_frames(update(), {"durations": {"1": 180}})


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg is required")
def test_manuscript_render_and_reedit(tmp_path, monkeypatch, illustrated_scene):
    source = tmp_path / "source.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=2", "-c:v", "libx264", source)
    monkeypatch.setattr(Jobs, "start", lambda self, id_, command, **_: {"id": id_})
    monkeypatch.setattr(footage, "describe_uploads", lambda folder, rows, **kw: rows)
    monkeypatch.setattr(pipeline.writer, "write", lambda *a, **kw: pytest.fail("rewrote manuscript"))
    def ask(name, prompt, **kwargs):
        if "미술감독입니다" in prompt:
            return '{"style":"blueprint"}'
        if "벡터 애니메이션" in prompt:
            assert "blueprint" in prompt
            return illustrated_scene
        return '{"4":{"clip":"graphic"}}'
    monkeypatch.setattr(pipeline.agents, "ask", ask)
    monkeypatch.setattr(pipeline.bgm, "pick", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline.bgm, "ensure_folders", lambda: None)
    monkeypatch.setattr(pipeline.bgm, "tracks", lambda: {"test": [source]})
    monkeypatch.setattr(youtube_copy, "write", lambda *a, **kw: None)
    for name in ("film_started", "film_waiting", "film_finished", "film_failed"):
        monkeypatch.setattr(pipeline.notify, name, lambda *a, **kw: None)
    calls = []

    def tts(script, folder, voice, **kw):
        calls.append([r["narration"] for r in script["lines"]])
        for row in script["lines"]:
            ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=0.3", folder / f"{row['id']}.wav")
        return {"durations": {str(r["id"]): .3 for r in script["lines"]}}

    monkeypatch.setattr(pipeline.narrator, "_synthesize", tts)
    item = Project(tmp_path / "projects" / "seven-lines")
    lines = ["입구입니다.", "방문객 수는", "올해 들어", "24.5% 늘었어요.", "다음은", "주차장", "안내입니다."]
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        upload = client.post("/api/uploads?filename=test.mp4", content=source.read_bytes(),
                             headers={"Content-Type": "application/octet-stream"}).json()
        payload = {"id": item.root.name, "mode": "shorts", "shorts_workflow": "footage",
                   "clips": [{"token": upload["token"], "name": "입구"}], "rights_confirmed": True,
                   "narration_text": "\n".join(lines), "audio_mode": "source", "autopilot": True}
        response = client.post("/api/projects", json=payload)
        assert response.status_code == 202, response.text
        pipeline.run(item)
        assert calls == [lines]
        state = StateManager(item).load()
        assert state.status == "DONE"
        plan = item.work / "film_script.json"
        assert [r["narration"] for r in timeline.read(plan)["lines"]] == lines
        draft = timeline.prepare(item, state)
        video = item.output / "final.mp4"
        duration = float(probe(video)["streams"][0]["duration"])
        assert duration == pytest.approx((9 + 7*9 + 6*5 + 12)/30, abs=.035)
        assert "안내입니다." in (item.output / "final.srt").read_text()
        catalog = timeline.assets(state)
        assert {r["kind"] for r in catalog.values()} == {"upload", "motion"}
        assert all(r["style"] == "blueprint" for r in state.film_script_clips if r["kind"] == "motion")
        assert all(client.get(f"/api/projects/{item.root.name}/film/clips/{key}").status_code == 200 for key in catalog)
        stage = tmp_path / "package"
        stage.mkdir()
        concat_footage.prepare(item, state, draft, stage)
        comp = timeline.read(stage / "native.json")["composition"]
        assert len([r for r in comp["media"] if r["kind"] == "narration"]) == 7
        assert comp["duration"] == pytest.approx(duration, abs=.035)

        def save(texts):
            edit = pipeline.ScriptEdit(title=lines[0], hook_title=[lines[0]], logline=lines[0], edit_ending=True,
                                       revision=file_hash(plan), lines=[
                                           {"narration": text, "caption": text, "visual": ""} for text in texts])
            pipeline.stage_script(item, edit)
            pipeline.apply_staged_script(item)

        cache = item.root / "film" / "speech-segments"
        prior = {path: path.stat().st_mtime_ns for path in cache.glob("*.mp4")}
        save([*lines, "마지막 줄입니다."])
        assert any(path.exists() and path.stat().st_mtime_ns == stamp for path, stamp in prior.items())
        assert calls[-1] == ["마지막 줄입니다."]
        assert float(probe(video)["streams"][0]["duration"]) > duration
        save(lines[:1])
        assert len(calls) == 2
        assert float(probe(video)["streams"][0]["duration"]) == pytest.approx(1., abs=.035)
        assert len(timeline.read(plan)["lines"]) == 1


@pytest.mark.parametrize("edited", [True, False])
def test_reviewed_ai_draft_outgrows_source(tmp_path, monkeypatch, edited):
    item = Project(tmp_path / "draft")
    source = tmp_path / "sample.mp4"
    source.write_bytes(b"stub")
    clip = dict(id="u1", kind="upload", name="sample", file="u1.mp4", start=0, end=12, duration=12)
    brief = pipeline.Brief(title="영상", topic="영상", presentation="footage", duration_mode="source",
                           audio_mode="narration", autopilot=False)
    for name in ("film_started", "film_waiting", "film_failed"):
        monkeypatch.setattr(pipeline.notify, name, lambda *a, **kw: None)
    monkeypatch.setattr(pipeline.research, "collect", lambda *a, **kw: {"topic": "영상", "sources": []})
    monkeypatch.setattr(footage, "describe_uploads", lambda folder, clips, **kw: clips)
    monkeypatch.setattr(pipeline.writer, "write", lambda *a, **kw: dict(
        title="영상", hook_title=["영상"], logline="", lines=[
            dict(id=i, narration=f"기존 {i}", caption="자막", visual="") for i in range(1, 3 if edited else 8)]))
    monkeypatch.setattr(pipeline.narrator, "synthesize", lambda draft, *a, **kw: {
        "durations": {str(row["id"]): 3 for row in draft["lines"]}, "total_sec": len(draft["lines"])*3})
    pipeline.initialize(item, brief, [(source, clip)])
    pipeline.run(item)
    pipeline.approve(item, clip_ids=["u1"])
    path = item.work / "film_script.json"
    revision = None
    if edited:
        edit = pipeline.ScriptEdit(**timeline.read(path), revision=file_hash(path), edit_ending=True)
        edit.lines.extend(pipeline.ScriptEditLine(narration=f"추가 {i}", caption="자막", visual="") for i in range(5))
        revision = pipeline.save_script(item, edit)
    monkeypatch.setattr(pipeline.writer, "write", lambda *a, **kw: pytest.fail("rewrote edited draft"))
    pipeline.approve(item, script_revision=revision)
    cues = timeline.read(item.work / "film_voice.json")["cues"]
    assert len(cues) == 7 and cues[-1]["end_frame"] > 21 * footage.FPS
    assert StateManager(item).load().current_step == pipeline.VOICE
