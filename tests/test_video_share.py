from io import BytesIO
import shutil

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from dashboard.server import create_app
from speedcut import auth, db, notify, renderq
from speedcut.core.state_manager import StateManager
from speedcut.film import pipeline
from speedcut.media import ffmpeg
from speedcut.project import Project


def test_share_exposes_only_the_selected_snapshot_and_can_be_revoked(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "enabled", lambda: True)
    monkeypatch.setattr(notify, "enabled", lambda: False)
    monkeypatch.setattr(renderq, "enabled", lambda: False)
    monkeypatch.setattr(auth, "session_user", lambda token: "editor" if token == "editor-session" else None)
    monkeypatch.setattr(auth, "audit", lambda *_args, **_kwargs: None)
    monkeypatch.setenv("SPEEDCUT_TRUSTED_PROXIES", "testclient")

    def project(id_, content, complete=True):
        item = Project(tmp_path / "projects" / id_)
        pipeline.initialize(item, pipeline.Brief(title="표시 <테스트>", topic="영상 공유 테스트"))
        (item.output / "final.mp4").write_bytes(content)
        if complete:
            manager = StateManager(item)
            state = manager.load()
            state.status = "DONE"
            manager.save(state)
        return item

    selected = project("selected", b"selected video")
    (selected.root / "film").mkdir()
    Image.new("RGB", (180, 320), "#f0c212").save(selected.root / "film" / "poster.jpg")
    project("other", b"other video")
    project("unfinished", b"unfinished video", complete=False)
    route = "/api/projects/selected/share"
    private = {"speedcut_session": "editor-session"}

    with (
        TestClient(create_app(tmp_path), base_url="http://localhost") as public,
        TestClient(create_app(tmp_path), base_url="http://localhost", cookies=private) as editor,
    ):
        assert public.post(route, json={"enabled": True}).status_code == 401
        assert editor.get(route).json() == {"path": None}
        assert editor.post("/api/projects/unfinished/share", json={"enabled": True}).status_code == 409

        path = editor.post(route, json={"enabled": True}).json()["path"]
        assert path and editor.post(route, json={"enabled": True}).json()["path"] == path
        page = public.get(path, headers={"x-forwarded-proto": "https"})
        assert page.status_code == 200
        assert "표시 테스트" in page.text
        assert f'src="{path}/video"' in page.text
        assert f'property="og:image" content="https://localhost{path}/cover.jpg"' in page.text
        assert 'property="og:title" content="표시 테스트"' in page.text
        assert "noindex" in page.headers["x-robots-tag"]
        image = public.get(f"{path}/cover.jpg")
        assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
        assert public.head(f"{path}/cover.jpg").status_code == 200
        cover = Image.open(BytesIO(image.content))
        assert cover.size == (1200, 630) and cover.getpixel((600, 315))[0] > 200
        assert public.head(f"{path}/video").status_code == 200
        partial = public.get(f"{path}/video", headers={"range": "bytes=0-7"})
        assert partial.status_code == 206 and partial.content == b"selected"
        assert partial.headers["cache-control"] == "private, no-store"
        assert public.get("/api/projects").status_code == 401
        assert "로그인" in public.get("/projects/selected").text
        assert public.get(path.replace("/selected/", "/other/")).status_code == 404

        (selected.output / "final.mp4").write_bytes(b"new edit")
        assert public.get(f"{path}/video").content == b"selected video"
        assert editor.post(route, json={"enabled": False}).json() == {"path": None}
        replacement = editor.post(route, json={"enabled": True}).json()["path"]
        assert replacement != path
        assert public.get(f"{path}/video").status_code == 404
        assert public.get(f"{path}/cover.jpg").status_code == 404
        assert public.get(f"{replacement}/video").content == b"new edit"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is required")
def test_existing_share_builds_cover_from_its_frozen_video(tmp_path):
    from dashboard import sharing
    from speedcut.project import json_text

    item = Project(tmp_path / "projects" / "existing")
    pipeline.initialize(item, pipeline.Brief(title="기존 링크", topic="영상 공유 테스트"))
    directory = item.work / "shared-video"
    directory.mkdir()
    token = "A" * 43
    (directory / "link.json").write_text(json_text({"token": token, "title": "기존 링크"}), encoding="utf-8")
    ffmpeg("-f", "lavfi", "-i", "color=red:s=144x256:d=1", "-c:v", "libx264", "-threads:v", 1,
           directory / f"{token}.mp4")
    (item.root / "film").mkdir()
    Image.new("RGB", (144, 256), "blue").save(item.root / "film" / "poster.jpg")
    sharing.view(tmp_path, "existing", token, asset="cover")
    with Image.open(directory / f"{token}.jpg") as image:
        red, green, blue = image.getpixel((600, 315))
        assert red > 200 and green < 30 and blue < 30
