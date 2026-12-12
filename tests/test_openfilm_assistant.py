import json
from shutil import which

import pytest

from dashboard.openfilm_studio import _check_ops
from speedcut.film import openfilm, openfilm_mcp
from speedcut.film.openfilm_assistant import Plan, prepare
from speedcut.project import Project, ProjectError


def context():
    rows = [
        {"id": "shot", "time": [15, 25], "at": 0, "end_at": 10, "speed": 1},
        {"id": "voice", "time": [0, 3], "at": 4, "end_at": 7, "speed": 1},
        {"id": "music", "time": [0, 10], "at": 0, "end_at": 10, "speed": 1},
    ]
    return {
        "base": "native", "revision": "expected",
        "tracks": [{"clips": [row], "muted": False} for row in rows],
        "captions": "WEBVTT\n\nC1\n00:00:04.000 --> 00:00:07.000 line:82%\n기존 자막\n",
    }


def test_cut_uses_native_clip_ops_and_preserves_captions_and_audio_sync():
    proposed = prepare(context(), Plan.model_validate({"summary": "3~5초 삭제 및 음악 줄이기", "changes": [
        {"kind": "cut", "start": 3, "end": 5}, {"kind": "clip", "id": "music", "volume": 20},
    ]}))
    assert proposed["applicable"]
    _check_ops(json.dumps(proposed).encode())
    assert proposed["ops"][0] == {"op": "props", "edits": [{"clip": "music", "prop": "volume", "value": .2}]}
    assert proposed["ops"][1] == {"op": "split", "clip": "shot",
        "left": {"start": 15, "end": 18, "at": 0}, "right": {"start": 20, "end": 25, "at": 3}}
    assert proposed["ops"][2] == {"op": "props", "edits": [
        {"clip": "voice", "prop": "start", "value": 1},
        {"clip": "voice", "prop": "end", "value": 3},
        {"clip": "voice", "prop": "at", "value": 3},
    ]}
    assert "00:00:03.000 --> 00:00:05.000 line:82%\n기존 자막" in proposed["captions"]


def test_muting_one_track_and_editing_one_caption_does_not_rewrite_the_others():
    proposed = prepare(context(), Plan.model_validate({"summary": "내레이션과 자막 조정", "changes": [
        {"kind": "track", "index": 1, "muted": True},
        {"kind": "caption", "index": 1, "text": "새로운 <문구>"},
    ]}))
    assert proposed["ops"] == [{"op": "track", "track": 1, "field": "muted", "value": True}]
    assert "C1\n00:00:04.000 --> 00:00:07.000 line:82%\n새로운 &lt;문구&gt;" in proposed["captions"]


def test_cut_of_locked_clip_is_rejected():
    locked = context()
    locked["tracks"][0]["locked"] = True
    with pytest.raises(ProjectError, match="잠긴 트랙"):
        prepare(locked, Plan.model_validate({"summary": "구간 삭제", "changes": [{"kind": "cut", "start": 3, "end": 5}]}))


def test_native_mcp_cut_trims_a_voice_clip_crossing_the_cut_end(tmp_path):
    if not which("node"):
        pytest.skip("OpenFilm requires Node.js")
    try:
        openfilm.distribution()
    except ProjectError:
        pytest.skip("OpenFilm Studio is not installed")

    folder = tmp_path / "project"
    (folder / "assets").mkdir(parents=True)
    (tmp_path / "request.json").write_text("{}")
    for name in ("shot.mp4", "voice.wav"):
        (folder / "assets" / name).touch()
    (folder / "film.html").write_text('''<!doctype html><html><head>
<meta name="viewport" content="width=1080, height=1920"><title>Cut test</title></head><body>
<section title="영상"><video id="shot" src="assets/shot.mp4#t=0,10"></video></section>
<section title="내레이션"><audio id="voice" src="assets/voice.wav#t=0,3" at="4"></audio></section>
</body></html>''')
    bridge = openfilm_mcp.Bridge(tmp_path)
    bridge.change("timeline_edit", {"summary": "구간 삭제 및 음소거", "changes": [
        {"kind": "track", "index": 1, "muted": True}, {"kind": "cut", "start": 3, "end": 5},
    ]})
    result = bridge.snapshot()
    narration = result["tracks"][1]
    assert bridge.duration(result) == 8
    assert narration["muted"]
    assert narration["clips"][0]["at"] == 3
    assert narration["clips"][0]["time"] == [1, 3]


@pytest.mark.parametrize("concurrent_edit", [False, True])
def test_mcp_publishes_edits_only_to_the_revision_it_read(tmp_path, monkeypatch, concurrent_edit):
    project = Project(tmp_path)
    source = openfilm.edit_folder(project)
    (source / "assets").mkdir(parents=True)
    film = source / "film.html"
    film.write_text("original")
    assistant = openfilm_mcp.assistant.directory(project)
    assistant.mkdir()
    token = "a" * 32
    (assistant / f"{token}.input.json").write_text(json.dumps({
        "revision": openfilm.revision(source), "agent": "codex", "request": "내레이션 음소거",
    }))

    def edit_copy(agent, request, work):
        (work / "project" / "film.html").write_text("mcp edit")
        (work / "tools.json").write_text(json.dumps(["timeline_read", "timeline_edit"]))
        if concurrent_edit:
            film.write_text("manual edit")
        return "음소거했습니다."

    monkeypatch.setattr(openfilm_mcp.agents, "ask_openfilm", edit_copy)
    if concurrent_edit:
        with pytest.raises(ProjectError, match="편집 내용이 바뀌었습니다"):
            openfilm_mcp.run(project, token)
        assert film.read_text() == "manual edit"
        assert not (assistant / f"{token}.json").exists()
    else:
        openfilm_mcp.run(project, token)
        assert film.read_text() == "mcp edit"
        result = json.loads((assistant / f"{token}.json").read_text())
        assert result["saved"] and result["revision"] == openfilm.revision(source)
        openfilm_mcp.restore(source, json.loads((assistant / f"{token}.before.json").read_text()))
        assert film.read_text() == "original"


def test_studio_refresh_after_mcp_has_isolated_library(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from dashboard import openfilm_studio
    from fastapi import FastAPI
    from speedcut.cli import DEMO

    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    project = Project(tmp_path / "projects" / "demo")
    project.initialize(DEMO)
    folder = openfilm.edit_folder(project).parent
    folder.mkdir(parents=True)
    (folder / "studio.json").write_text('{"native":"test"}')
    app = FastAPI()
    openfilm_studio.install(app, lambda _: project, tmp_path, None, None)
    client = TestClient(app)
    base = "/openfilm/demo/api/saved/"
    assert client.get(base + "shelf").json() == {"tags": [], "collections": [], "total": {"files": 0, "bytes": 0}}
    listing = client.get(base + "files?at=saved&view=all").json()
    assert listing["at"] == "saved" and listing["files"] == [] and listing["catalog"]["items"] == {}
    assert client.get(base + "files?at=../other").status_code == 404
    assert client.put(base + "shelf", json={}).status_code == 404
