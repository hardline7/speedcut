import shutil

from fastapi.testclient import TestClient
import pytest

from dashboard.openfilm_studio import Studio
from dashboard.server import create_app
from speedcut.core.state_manager import StateManager
from speedcut.film import openfilm, openfilm_mcp, pipeline
from speedcut.media import ffmpeg, probe
from speedcut.project import Project, ProjectError, file_hash


API = "/api/projects/demo/film/timeline/openfilm-studio"


def finished(home, *, audio=True, mode="longform", **extra):
    item = Project(home / "projects" / "demo")
    item.mkdir(item.output)
    manager = StateManager(item)
    state = manager.initialize(mode, title="이전 <영상>", **extra)
    manager.finish(state)
    sound = ["-f", "lavfi", "-i", "sine=frequency=500:duration=4", "-c:a", "aac"] if audio else []
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", *sound, "-c:v", "libx264", item.output / "final.mp4")
    return item


def test_movie_without_checkpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(Studio, "register", lambda self, folder: "native")
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        item = finished(tmp_path, audio=False, mode="film", film_brief={"presentation": "animation", "concat_editable": True})
        response = client.post(API, json={})
        assert response.json().get("source") == "movie", response.text
        folder = openfilm.edit_folder(item)
        assert "<audio" not in (folder / "film.html").read_text()
        assert "&lt;영상&gt;" in (folder / "film.html").read_text()
        final = item.output / "final.mp4"
        final.touch()
        with pytest.raises(ProjectError, match="완성 영상이 바뀌"):
            openfilm.render(item, openfilm.revision(folder), log=print)
        response = client.post(API, json={})
        assert response.json().get("source") == "movie", response.text
        assert openfilm.edit_folder(item) != folder and folder.is_dir()


def test_finished_movie_cut_reopen_render(tmp_path, monkeypatch):
    if not shutil.which("node") or not (openfilm.CODE_ROOT / "dashboard/node_modules/openfilm").exists():
        pytest.skip("Install dashboard dependencies for the OpenFilm integration test")
    monkeypatch.setattr(Studio, "register", lambda self, folder: "native")
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        item = finished(tmp_path)
        final = item.output / "final.mp4"
        original = file_hash(final)
        srt = item.output / "final.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:01,500\n삭제\n\n2\n00:00:02,500 --> 00:00:03,000\n유지\n")
        response = client.post(API, json={})
        assert response.json().get("source") == "movie", response.text
        folder = openfilm.edit_folder(item)
        assert not openfilm.short_limit(folder)
        for name, kind in [("finished.mp4", "video"), ("mix.m4a", "audio")]:
            assert [s["codec_type"] for s in probe(folder / "assets" / name)["streams"]] == [kind]
        change = openfilm_mcp.project_tool(item, openfilm_mcp.EDIT, {
            "summary": "구간 삭제", "changes": [{"kind": "cut", "start": 1, "end": 2}]},
            expected=openfilm.revision(folder))
        assert change.get("saved"), change
        response = client.post(API, json={})
        assert response.json().get("source") == "movie", response.text
        assert openfilm.revision(folder) == change["revision"]
        assert file_hash(final) == original
        pipeline.render_openfilm(item, change["revision"])
        result = probe(final)
        assert "00:00:01,500 --> 00:00:02,000" in srt.read_text() and "삭제" not in srt.read_text()
        assert float(result["format"]["duration"]) == pytest.approx(3, abs=.1)
        assert {s["codec_type"] for s in result["streams"]} == {"video", "audio"}
        assert file_hash(next((item.output / "prev").glob("*.mp4"))) == original
        response = client.post(API, json={})
        assert response.json().get("source") == "movie", response.text
        assert openfilm.edit_folder(item) == folder
        assert openfilm.revision(folder) == change["revision"]
