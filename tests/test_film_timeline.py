import io
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest
from PIL import Image

from dashboard.jobs import Jobs
from dashboard.server import create_app
from speedcut.core.state_manager import StateManager
from speedcut.film import footage, pipeline, timeline
from speedcut.media import ffmpeg, probe
from speedcut.project import Project


def test_manual_shorts_waits_before_render_and_keeps_saved_tracks(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=160x240:r=30:d=3",
           "-vf", "drawbox=x=0:y=0:w=160:h=240:color=blue:t=fill:enable='gte(t,1.5)'",
           "-threads:v", 1, source)
    sound = tmp_path / "test-bgm.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=630:duration=0.8", sound)
    plan = {"title": "테스트하는 실사 클립 제목", "hook_title": ["화면 제목", "아래 제목"],
            "logline": "원본", "styles": [], "lines": [], "keywords": []}
    monkeypatch.setattr(pipeline.writer, "write", lambda *a, **kw: plan)
    monkeypatch.setattr(pipeline.research, "collect", lambda *a, **kw: {"sources": [], "topic": "영상", "video_analysis": None})
    monkeypatch.setattr(footage, "describe_uploads", lambda _, clips, **kw: clips)
    monkeypatch.setattr(footage, "research_clips", lambda *a, **kw: [])
    monkeypatch.setattr(pipeline.notify, "film_started", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline.notify, "film_finished", lambda *a, **kw: None)
    monkeypatch.setattr(Jobs, "start", lambda _, id_, args, **kw: {"id": id_, "command": args})
    project = Project(tmp_path / "projects" / "edit-test")
    base = f"/api/projects/{project.root.name}/film/timeline"
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        token = client.post("/api/uploads?filename=source.mp4", content=source.read_bytes(),
                            headers={"Content-Type": "application/octet-stream"}).json()["token"]
        assert client.post("/api/projects", json={
            "id": project.root.name, "mode": "shorts", "shorts_workflow": "footage", "manual_edit": True,
            "rights_confirmed": True, "clips": [{"token": token, "name": "테스트 영상"}],
        }).status_code == 202
        pipeline.run(project)
        state = StateManager(project).load()
        assert (state.status, state.current_step) == ("WAITING_HUMAN_REVIEW", "film_render")
        assert not (project.output / "final.mp4").exists()
        draft = client.get(base).json()
        assert draft["edit"]["clips"][0]["end"] == 90
        strip = draft["assets"]["u1"]["strip"]
        preview = client.get(strip["url"])
        assert preview.status_code == 200
        assert Image.open(io.BytesIO(preview.content)).size == (strip["cols"] * strip["w"], strip["h"])
        upload_token = client.post("/api/uploads?filename=test.wav", content=sound.read_bytes(),
                                   headers={"Content-Type": "application/octet-stream"}).json()["token"]
        uploaded = client.post(base + "/music", json={"revision": draft["revision"], "token": upload_token,
                                                     "filename": "테스트 음악.wav"})
        assert uploaded.status_code == 200, uploaded.text
        draft = uploaded.json()
        assert client.get(draft["bed"]["url"], headers={"Range": "bytes=0-80"}).status_code == 206
        waveform = client.get(draft["bed"]["wave"]).json()
        assert waveform["durationMs"] == pytest.approx(800, abs=30)
        assert max(waveform["peaks"]) > 0.05
        edit = {"clips": [{"id": "blue", "asset": "u1", "start": 45, "end": 90},
                          {"id": "red", "asset": "u1", "start": 0, "end": 15}],
                "captions": [{"id": "c1", "start": 15, "end": 30, "text": "고친 자막"}],
                "music": {"enabled": True, "start": 12, "end": 42, "volume": 35}}
        rejected = client.put(base, json={"revision": draft["revision"], "edit": {**edit,
                              "captions": [{"id": "c1", "start": 15, "end": 95, "text": "잘못된 구간"}]}})
        assert rejected.status_code == 422
        saved = client.put(base, json={"revision": draft["revision"], "edit": edit})
        assert saved.status_code == 200, saved.text
        saved_version = saved.json()["revision"]
        assert saved_version != draft["revision"]
        assert client.post(base + "/render", json={"revision": draft["revision"]}).status_code == 422
        assert client.get(f"/projects/{project.root.name}/timeline").status_code == 200
        export = client.get(base + "/openfilm", params={"revision": saved_version})
        assert export.status_code == 200, export.text
        with ZipFile(io.BytesIO(export.content)) as bundle:
            film = bundle.read("film.html").decode()
            assert 'id="clip-blue" src="assets/u1.mp4#t=1.500000,3.000000"' in film
            assert 'volume="0.35"' in film
            assert "고친 자막" in bundle.read("captions.vtt").decode()
            assert "assets/bgm.m4a" in bundle.namelist()
        ai = client.post(base + "/suggest", json={"revision": saved_version, "agent": "codex",
                          "request": "음악 줄여 줘", "position": 13, "selected": "music"})
        assert ai.status_code == 202
        assert ai.json()["command"][4] == "codex"
        assert client.post(base + "/render", json={"revision": saved_version}).status_code == 202

    pipeline.render_timeline(project, saved_version)
    final = project.output / "final.mp4"
    assert float(probe(final)["format"]["duration"]) == pytest.approx(2, abs=.05)
    for at, color in ((.2, 2), (1.8, 0)):
        frame = ffmpeg("-ss", at, "-i", final, "-vf", "crop=2:2:540:940", "-frames:v", 1,
                       "-pix_fmt", "rgb24", "-threads:v", 1, "-f", "rawvideo", "-").stdout[:3]
        assert frame[color] > 150
    assert any(row["codec_type"] == "audio" for row in probe(final)["streams"])
    pipeline.republish(project)
    assert "00:00:00,500 --> 00:00:01,000\n고친 자막" in (project.output / "final.srt").read_text()
    assert StateManager(project).load().status == "DONE"


def test_ai_returns_validated_proposal_without_changing_the_draft(tmp_path, monkeypatch):
    class State:
        model_extra = {"film_clips": [{"id": "u1", "name": "원본", "duration": 3}]}

    draft = {"bed": None, "edit": {"clips": [{"id": "u1", "asset": "u1", "start": 0, "end": 90}]}}

    def ask(model, prompt, **kwargs):
        assert model == "claude" and "playhead_frame" in prompt and "앞 1초 잘라 줘" in prompt
        return json.dumps({"summary": "앞 1초 삭제", "edit": {"clips": [{"id": "u1", "asset": "u1",
                                                                         "start": 30, "end": 90}]}})

    monkeypatch.setattr(timeline.agents, "ask", ask)
    result = timeline.suggest(Project(tmp_path), State(), draft, "claude", "앞 1초 잘라 줘", "u1", 0)
    assert result["edit"]["clips"][0]["start"] == 30
    assert draft["edit"]["clips"][0]["start"] == 0


def test_muting_narration_keeps_music_and_caption_timing(tmp_path, monkeypatch):
    project = Project(tmp_path)
    film = project.root / "film"
    for folder in (film / "clips", film / "voice", project.output, timeline.directory(project)):
        folder.mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "color=red:s=160x240:r=30:d=1", "-threads:v", "1", film / "clips/u1.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=0.98", film / "voice/1.wav")
    bed = timeline.directory(project) / ("a" * 24 + ".m4a")
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=880:duration=1", bed)
    class State:
        model_extra = {"film_clips": [{"id": "u1", "name": "원본", "kind": "upload", "file": "u1.mp4",
                                      "start": 0, "end": 1, "duration": 1}],
                       "film_brief": {"audio_mode": "narration"}}

    voice = {"cues": [{"id": 1, "start_frame": 0, "end_frame": 30, "caption": "자막"}]}
    plan = {"title": "편집 테스트", "hook_title": ["화면 제목"], "lines": []}
    draft = {"bed": bed.name, "bed_label": "음악", "bed_generated": False,
             "edit": {"clips": [{"id": "u1", "asset": "u1", "start": 0, "end": 30}],
                      "captions": [{"id": "c1", "start": 2, "end": 25, "text": "자막"}],
                      "music": {"enabled": True, "start": 0, "end": 30, "volume": 60}}}
    assert timeline.Edit.model_validate(draft["edit"]).narration_muted is False
    mix = timeline.mix_bed
    observed = []
    def capture(*args, base_audio, **kwargs):
        observed.append(base_audio)
        return mix(*args, base_audio=base_audio, **kwargs)

    monkeypatch.setattr(timeline, "mix_bed", capture)
    before, _ = timeline.render(project, State(), draft, plan, voice, {}, log=lambda *_: None)
    draft["edit"]["narration_muted"] = True
    after, music = timeline.render(project, State(), draft, plan, voice, {}, log=lambda *_: None)
    assert observed == [True, False]
    assert before["timeline_captions"] == after["timeline_captions"]
    assert music["track"] == str(bed)
    assert any(row["codec_type"] == "audio" for row in probe(project.output / "final.mp4")["streams"])
    assert (film / "voice/1.wav").is_file()
    for name, payload in (("script", plan), ("voice", voice), ("research", {})):
        (project.work / f"film_{name}.json").write_text(json.dumps(payload))
    export = tmp_path / "native.zip"
    timeline.export_openfilm(project, State(), draft, export)
    with ZipFile(export) as bundle:
        html = bundle.read("film.html").decode()
        assert '<section title="내레이션" muted><audio id="voice-1" src="assets/voice-1.wav"' in html
        assert '<section title="BGM"><audio id="music"' in html
        assert "assets/voice-1.wav" in bundle.namelist()


def test_openfilm_stages_fresh_concat_version_with_tracks_and_preserves_edits(tmp_path):
    import json
    from types import SimpleNamespace
    from dashboard import openfilm_studio
    from speedcut.film import openfilm, openfilm_import
    from speedcut.project import Project

    project = Project(tmp_path / "projects/demo")
    root = project.work / "concat"
    saved = {"version": "a"*32}
    path = root / saved["version"]
    (path / "project/assets").mkdir(parents=True)
    (root / "current.json").write_text(json.dumps(saved))
    (path / "roles.json").write_text(json.dumps({"v": "video", "a": "narration", "c": "captions"}))
    doc = {"view": {"showing": "s"}, "sequences": {"s": {"frame": {"width": 1080, "height": 1920}}},
           "lanes": {key: {"order": key, "sequence":"s"} for key in "vac"},
           "media": {"v": {"path":"assets/001.mp4", "size":{"width":1080, "height":1920}},
                     "a": {"path":"assets/002.wav"}}, "items": {}}
    for key in "vac":
        content = {"title":{"content": "테스트 <확인>"}} if key=="c" else {"media":{"media":key}}
        doc["items"][key] = {"lane":key,"len":openfilm_import.TICKS,"start":0,"content":content}
    for row in doc["media"].values():
        (path/"project"/row["path"]).write_bytes(b"asset")
    (path / "project/project.concat").write_text(json.dumps(doc))
    state = SimpleNamespace(title_hint="Test")
    studio = SimpleNamespace(register=lambda folder:"registered")
    assert openfilm_studio._stage(studio, project, state, saved) == "registered"
    editor = openfilm.edit_folder(project)
    film = editor / "film.html"
    assert "<audio" in film.read_text() and "<video" in film.read_text()
    assert "&lt;확인&gt;" in (editor/"captions.vtt").read_text()
    film.write_text("user edit")
    openfilm_studio._stage(studio, project, state, saved)
    assert film.read_text() == "user edit"
