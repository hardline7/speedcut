from hashlib import sha256
import json

from fastapi.testclient import TestClient

from dashboard.data import events_from
from dashboard.server import create_app
from speedcut.cli import DEMO
from speedcut.core.state_manager import StateManager, Step
from speedcut.project import Project, json_text


def studio(tmp_path):
    project = Project(tmp_path / "projects" / "demo")
    project.initialize(DEMO)
    memory = tmp_path / "user_memory"
    samples = memory / "voice-samples"
    samples.mkdir(parents=True)
    (memory / "voices.json").write_text(json_text({
        "default_voice": "Kore",
        "voices": [{"name": name, "tone": "Firm", "pitch": "Middle", "categories": ["Studio"]}
                   for name in ("Kore", "Charon")],
    }))
    (samples / "Kore.wav").write_bytes(b"RIFFaudio")
    return project, TestClient(create_app(tmp_path), base_url="http://127.0.0.1:8430")


def test_dashboard_routes_range_and_local_access(tmp_path):
    project, client = studio(tmp_path)
    movie = project.output / "final.mp4"
    movie.write_bytes(b"0123456789")
    (project.work / "feedback_inbox.jsonl").write_text("private data")
    result = client.get("/api/projects/demo/media/final", headers={"Range": "bytes=1-3"})
    assert result.status_code == 206 and result.content == b"123"
    assert result.headers["content-range"] == "bytes 1-3/10"
    assert client.get("/api/projects/demo/media/feedback_inbox.jsonl").status_code == 404
    assert client.get("/api/projects/demo/evidence", params={"path": "output/not-a-frame.png"}).status_code == 404
    assert client.get("/api/projects", headers={"Host": "example.test"}).status_code == 400
    assert client.post("/api/projects/demo/feedback", json={"utterance": "변경"},
                       headers={"Origin": "https://example.test"}).status_code == 403
    assert client.get("/").status_code == 200


def test_voice_choice_retains_storyboard_and_flags_old_tts(tmp_path):
    project, client = studio(tmp_path)
    scene = DEMO.scenes[0]
    path = project.tts_expected(scene)
    path.write_bytes(b"test audio")
    path.with_suffix(".meta.json").write_text(json_text({
        "voice": "Kore", "text_hash": sha256(scene.narration.encode()).hexdigest(),
    }))
    raw = project.original / "storyboard.json"
    document = json.loads(raw.read_text())
    document["custom"] = {"preserved": True}
    raw.write_text(json_text(document))
    assert client.get("/api/projects/demo").json()["tts"][0]["needs_regeneration"] is False
    result = client.post("/api/projects/demo/voice", json={"name": "Charon", "scene_id": "s01"})
    assert result.status_code == 200
    assert result.json()["tts"][0]["needs_regeneration"] is True
    assert result.json()["tts"][1]["voice"] == "Kore"
    assert json.loads(raw.read_text())["custom"]["preserved"]
    assert client.get("/api/voices/Kore/sample", headers={"Range": "bytes=0-3"}).content == b"RIFF"
    assert all(client.post("/api/voices/Charon/request", json={}).status_code == 202 for _ in range(2))
    requests = json.loads((tmp_path / "user_memory/voice-requests.json").read_text())["requests"]
    assert [row["name"] for row in requests] == ["Charon"]


def test_feedback_and_event_offsets_are_project_scoped(tmp_path):
    project, client = studio(tmp_path)
    result = client.post("/api/projects/demo/feedback", json={"utterance": "이 구간 확인", "timecode": 3.4})
    assert result.status_code == 202 and result.json()["status"] == "queued"
    assert json.loads((project.work / "feedback_inbox.jsonl").read_text())["timecode"] == 3.4
    manager = StateManager(project)
    manager.event("live_log", message="첫 이벤트")
    offset = manager.events.stat().st_size
    with manager.events.open("a") as log:
        log.write('{"type":"live_log","message":"아직')
    assert list(events_from(manager.events, offset)) == []
    with manager.events.open("a") as log:
        log.write(' 완료"}\n')
    assert list(events_from(manager.events, offset))[0][1]["message"] == "아직 완료"
    assert len(client.get("/api/projects/demo/replay").json()) == 2


def test_interrupted_pipeline_can_resume(tmp_path):
    project, client = studio(tmp_path)
    manager = StateManager(project)
    state = manager.load()
    manager.begin(state, {})
    detail = client.get("/api/projects/demo").json()
    assert detail["status"] == "BLOCKED" and detail["interrupted"]
    assert "재개" in detail["manifest"]["last_error"]
    with project.locked():
        assert client.get("/api/projects/demo").json()["status"] == "RUNNING"


def test_rough_approval_and_report_completion_are_distinct(tmp_path):
    project, client = studio(tmp_path)
    manager = StateManager(project)
    state = manager.initialize("longform", status="READY", current_step="07_rough_render",
                               rough_approval={"sha256": "draft"})
    url = "/api/projects/demo"
    payload = client.get(url).json()
    assert payload["approved"] and not payload["report_done"]
    state.steps["12_report"] = Step(status="RUNNING", input_hash="report")
    manager.save(state)
    assert not client.get(url).json()["report_done"]
    state.steps["12_report"].status = "DONE"
    manager.save(state)
    assert client.get(url).json()["report_done"]


def test_gen_settings_validate_and_preserve_scene_content(tmp_path):
    project, client = studio(tmp_path)
    library = tmp_path / "user_memory" / "library" / "bgm"
    library.mkdir(parents=True)
    (library / "bed.wav").write_bytes(b"wave")
    base = "/api/projects/demo/gen"
    assert client.get(f"{base}/materials").json() == [
        {"path": "library:bgm/bed.wav", "name": "bed.wav", "kind": "audio"}
    ]
    result = client.post(f"{base}/settings", json={
        "profile": "reels", "caption_style": "pop", "sfx": "auto",
        "bgm": {"path": "library:bgm/bed.wav", "gain_db": -25},
    })
    assert result.status_code == 200
    assert result.json()["gen"]["profile"] == "reels"
    assert result.json()["gen"]["scenes"][0]["narration"] == DEMO.scenes[0].narration
    storyboard = project.load_storyboard()
    assert storyboard.caption_style == "pop" and storyboard.bgm.gain_db == -25
    assert client.post(f"{base}/settings", json={"bgm": {"path": "library:bgm/../../secret.wav"}}).status_code == 422


def test_edit_recommendations_preview_and_apply_complete_pack(tmp_path):
    from PIL import Image

    from speedcut.settings import resolve_settings

    project, client = studio(tmp_path)
    manager = StateManager(project)
    manager.initialize("longform", current_step="02_transcribe")
    Image.new("RGB", (640, 360), "#153373").save(project.work / "02_style_frame.jpg")
    (project.work / "02_style_recommendations.json").write_text(json_text({
        "recommended": ["dark_tech_talk", "quiet_editorial", "glass_neon"], "sample": "추천 화면",
    }))
    picks = client.get("/api/presets/recommendations/demo").json()
    assert len(picks["presets"]) == 3
    assert all(client.get(item["preview"]).headers["content-type"] == "image/jpeg" for item in picks["presets"])
    assert client.post("/api/projects/demo/preset/glass_neon", json={}).status_code == 200
    state = manager.load()
    assert state.style_config.style_pack == "glass_neon"
    assert state.style_config.subtitle_font == "Pretendard"
    assert state.style_config.thumbnail_accent == "cyan"
    assert resolve_settings(project).settings.style == "B"
    assert client.post("/api/projects/demo/preset/scripture", json={}).status_code == 422


def test_gen_studio_mode_and_render_telemetry(tmp_path):
    project, client = studio(tmp_path)
    raw = project.original / "storyboard.json"
    storyboard = json.loads(raw.read_text())
    storyboard["profile"] = "shorts"
    raw.write_text(json_text(storyboard))
    scene = DEMO.scenes[0]
    voice = project.tts_expected(scene)
    voice.write_bytes(b"scene audio")
    voice.with_suffix(".meta.json").write_text(json_text({
        "voice": "Kore", "text_hash": sha256(scene.narration.encode()).hexdigest(),
    }))

    waiting = client.get("/api/projects/demo").json()
    assert waiting["studio_mode"] == "shorts"
    assert waiting["gen_metrics"] == {
        "scenes": 4, "beats": 0, "tts_ready": 1, "tts_total": 4,
        "duration_sec": None, "maximum_still_sec": None,
    }
    state = StateManager(project).load()
    state.render_profile = "longform"
    StateManager(project).save(state)
    (project.work / "gen_beats.json").write_text(json_text({"beats": [{"beat_id": "B01"}], "duration_sec": 4.5}))
    (project.work / "09_qa_report.json").write_text(json_text(
        {"checks": [{"id": "QG-39b", "value": {"maximum_still_sec": 0.46}}]}))
    result = client.get("/api/projects/demo").json()
    assert result["studio_mode"] == "gen"
    assert result["gen_metrics"]["beats"] == 1
    assert result["gen_metrics"]["maximum_still_sec"] == 0.46
    assert client.get("/api/projects").json()[0]["studio_mode"] == "gen"


def test_step_detail_shows_only_that_steps_files(tmp_path):
    from speedcut.core.state_manager import Step
    from speedcut.project import file_hash

    project, client = studio(tmp_path)
    manager = StateManager(project)
    state = manager.load()
    report = project.output / "metadata.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("# 제목\n설명", encoding="utf-8")
    (project.root / "secret.txt").write_text("x", encoding="utf-8")
    state.steps["gen_publish"] = Step(status="DONE", input_hash="h", elapsed_sec=1.5,
                                      artifacts={"output/metadata.md": file_hash(report)})
    manager.save(state)
    detail = client.get("/api/projects/demo/steps/gen_publish").json()
    assert detail["status"] == "DONE" and detail["files"][0]["text"].startswith("# 제목")
    assert client.get(detail["files"][0]["url"]).status_code == 200
    assert client.get("/api/projects/demo/steps/gen_publish/file", params={"name": "secret.txt"}).status_code == 404
    assert client.get("/api/projects/demo/steps/gen_publish/file", params={"name": "../../x"}).status_code == 404
    assert client.get("/api/projects/demo/steps/never_ran").status_code == 404



def test_concat_version_opens_its_own_pc_folder_and_renders_selected_source(tmp_path, monkeypatch):
    from dashboard.jobs import Jobs
    from speedcut import renderq
    from speedcut.film import concat_footage

    project, client = studio(tmp_path)
    root = concat_footage.directory(project)
    base = "/api/projects/demo/concat"
    rows = []
    for i, folder in enumerate(["a", "b", "a", "d"]):
        version = str(i) * 32
        row = {"version": version, "created": str(i), "worker": "pc", "base": folder * 64,
               "path": "C:\\Concat\\SpeedCut-demo\\타임라인-" + folder * 16}
        (root / version).mkdir(parents=True)
        (root / version / "version.json").write_text(json_text(row))
        rows.append(row)
    (root / "current.json").write_text(json_text(rows[-1]))
    machine = {"name": "pc", "layered": True, "open": True, "mode": "window", "version": "0.2.13"}
    monkeypatch.setattr(renderq, "concat_workers", lambda **kw: [machine, {**machine, "name": "other"}])
    opened = []
    monkeypatch.setattr(renderq, "open_concat", lambda *args: opened.append(args) or "job")
    assert client.post(base + "/open", json={"worker": "pc"}).status_code == 202
    old = {"worker": "pc", "version": rows[1]["version"]}
    assert client.post(base + "/open", json=old).status_code == 202
    for version in ["../bad", "f" * 32, rows[0]["version"]]:
        assert client.post(base + "/open", json={**old, "version": version}).is_error
    assert client.post(base + "/open", json={**old, "worker": "other"}).status_code == 409
    assert opened == [("demo", "pc", "타임라인-" + ch * 16) for ch in ("d", "b")]
    assert concat_footage.current(project) == rows[-1]
    monkeypatch.setattr(Jobs, "start", lambda self, id, args: {"args": args})
    assert client.post(base + "/render", json=old).status_code == 409
    result = client.post(base + "/render", json={**old, "current_version": rows[-1]["version"]})
    assert result.json()["args"][-4:] == [rows[-1]["version"], "pc", "--source-version", old["version"]]
