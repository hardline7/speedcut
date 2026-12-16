import json
import shutil

from fastapi.testclient import TestClient
import pytest

from dashboard.jobs import Jobs
from dashboard.server import create_app
from speedcut.core.state_manager import StateManager
from speedcut.film import footage, pipeline, research, youtube_copy
from speedcut.media import ffmpeg, probe
from speedcut.project import Project


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg is required")
def test_footage_short_uses_shared_review_render_and_publish(tmp_path, monkeypatch, illustrated_scene):
    source = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x240:r=30:d=2",
           "-vf", "drawbox=x=0:y=60:w=320:h=120:color=green:t=fill",
           "-c:v", "libx264", "-threads:v", "1", source)
    monkeypatch.setattr(Jobs, "start", lambda self, id_, command, **_: {"id": id_, "project": id_, "command": command})
    monkeypatch.setattr(research, "collect", lambda topic, link, **_: {"topic": topic, "sources": [], "video_analysis": None})
    monkeypatch.setattr(footage, "describe_uploads", lambda directory, clips, **_: clips)
    stock = {"id": "c1", "kind": "commons", "name": "Green scene", "author": "Test author",
             "license": "CC BY 4.0", "page": "https://commons.wikimedia.org/wiki/File:Green_scene.webm",
             "license_url": "https://creativecommons.org/licenses/by/4.0", "duration": 2}
    monkeypatch.setattr(footage, "research_clips", lambda *_, **__: [stock, {**stock, "id": "c2", "name": "Unused"}])
    monkeypatch.setattr(footage, "_stock_file", lambda clip, folder: source)
    monkeypatch.setattr(pipeline.lemo, "check", lambda: pytest.fail("footage does not require the animation engine"))
    monkeypatch.setattr(pipeline.direct, "render", lambda *_, **__: pytest.fail("used the animation engine"))
    monkeypatch.setattr(pipeline.bgm, "pick", lambda *_, **__: None)
    monkeypatch.setattr(pipeline.bgm, "ensure_folders", lambda: None)
    monkeypatch.setattr(youtube_copy, "write", lambda *_, **__: None)
    for name in ("film_started", "film_waiting", "film_finished", "film_failed"):
        monkeypatch.setattr(pipeline.notify, name, lambda *_, **__: None)

    def draft(brief, data, styles, agent, **_):
        assert [row["id"] for row in data["clips"]] == ["u1", "c1"]
        assert styles == [] and agent == "codex"
        return {"title": "세로 쇼츠에서 실사 영상을 붙이는 방법?!", "logline": "실사 영상의 편집", "styles": [],
                "hook_title": ["영상 편집", "세로 화면은 어떻게?"], "keywords": ["편집"],
                "lines": [{"id": i + 1, "caption": "편집", "narration": "편집을 시작합니다.",
                           "clip": clip} for i, clip in enumerate(("u1", "c1", "graphic"))]}

    def synthesize(script, folder, voice, **_):
        folder.mkdir(parents=True)
        for row in script["lines"]:
            ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", folder / f"{row['id']}.wav")
        return {"voice": voice, "durations": {str(row["id"]): .4 for row in script["lines"]}, "total_sec": 1.2}

    def ask(agent, prompt, **kwargs):
        assert agent == "codex" and "paper-popup" in prompt and "벡터 애니메이션" in prompt
        return illustrated_scene
    monkeypatch.setattr(pipeline.agents, "ask", ask)
    monkeypatch.setattr(pipeline.writer, "write", draft)
    monkeypatch.setattr(pipeline.narrator, "synthesize", synthesize)
    item = Project(tmp_path / "projects" / "footage-test")
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        upload = client.post("/api/uploads?filename=clip.mp4", content=source.read_bytes(),
                             headers={"Content-Type": "application/octet-stream"}).json()
        payload = {"id": item.root.name, "mode": "shorts", "shorts_workflow": "footage", "topic": "실사 편집",
                   "agent": "codex", "style": "paper-popup", "find_clips": True, "autopilot": False,
                   "clips": [{"token": upload["token"], "name": "녹색 화면", "end": 1.5, "top": 25, "bottom": 25}]}
        assert client.post("/api/projects", json=payload).status_code == 422
        response = client.post("/api/projects", json={**payload, "rights_confirmed": True})
        assert response.status_code == 202, response.text
        assert response.json()["command"][:2] == ["film", "run"]
        clip_url = f"/api/projects/{item.root.name}/film/clips/u1"
        assert client.get(clip_url, headers={"Range": "bytes=0-64"}).status_code == 206
        pipeline.run(item)
        assert StateManager(item).load().current_step == pipeline.RESEARCH
        detail = client.get(f"/api/projects/{item.root.name}/steps/film_research").json()
        assert [row["id"] for row in detail["clips"]] == ["u1", "c1", "c2"]
        pipeline.approve(item, clip_ids=["u1", "c1"])
        assert StateManager(item).load().current_step == pipeline.SCRIPT
        pipeline.approve(item)
        assert StateManager(item).load().current_step == pipeline.VOICE
        pipeline.approve(item)
        assert StateManager(item).load().status == "DONE"
        mp4 = item.output / "final.mp4"
        streams = probe(mp4)["streams"]
        assert (streams[0]["width"], streams[0]["height"], streams[1]["codec_name"]) == (1080, 1920, "aac")
        assert abs(float(streams[0]["duration"]) - float(streams[1]["duration"])) < .05
        def pixel(y):
            return ffmpeg("-ss", "0.15", "-i", mp4, "-vf", f"crop=2:2:540:{y}", "-frames:v", 1,
                          "-pix_fmt", "rgb24", "-threads:v", 1, "-f", "rawvideo", "-").stdout[:3]
        r, g, b = pixel(940)
        assert g > r + 50 and g > b + 50
        assert max(pixel(650)) < 48  # The original red top band was removed.
        used = json.loads((item.root / "film" / "shots.json").read_text())
        assert [row["clip"] for row in used] == ["u1", "c1", None]
        assert "00:00:00,300" in (item.output / "final.srt").read_text()
        publish = client.get("/api/publish").json()["videos"]
        assert publish[0]["studio_mode"] == "shorts"
        assert "https://creativecommons.org/licenses/by/4.0" in publish[0]["meta"]["description"]
        assert "Unused" not in publish[0]["meta"]["description"]


def test_discovery_rejects_unknown_or_sharealike_licenses():
    page = {"pageid": 123, "title": "File:Example.webm", "imageinfo": [{
        "mime": "video/webm", "size": 10000, "duration": 4,
        "url": "https://upload.wikimedia.org/wikipedia/commons/0/00/Example.webm",
        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Example.webm",
        "extmetadata": {"Artist": {"value": "<b>Author</b>"}, "LicenseShortName": {"value": "CC BY 4.0"},
                        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"}},
    }]}
    assert footage._candidate(page)["author"] == "Author"
    metadata = page["imageinfo"][0]["extmetadata"]
    metadata["LicenseUrl"]["value"] = "https://creativecommons.org/licenses/by-sa/4.0/"
    assert footage._candidate(page) is None
    metadata["LicenseUrl"]["value"] = "https://creativecommons.org/licenses/by/4.0/"
    page["imageinfo"][0]["url"] = "http://127.0.0.1/example.webm"
    assert footage._candidate(page) is None
