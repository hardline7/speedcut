import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
import pytest

from dashboard.jobs import Jobs
from dashboard.server import create_app
from speedcut.core.state_manager import StateManager
from speedcut.film import footage, pipeline, research, youtube, youtube_copy
from speedcut.media import ffmpeg, probe
from speedcut.project import Project, ProjectError

LINK = "https://www.youtube.com/shorts/aaaaaaaaaaa"
REFERENCE = "https://www.youtube.com/watch?v=bbbbbbbbbbb"


@pytest.mark.parametrize("value", [
    "https://youtube.com.evil.test/watch?v=aaaaaaaaaaa",
    "https://evil.test/?next=youtube.com/watch?v=aaaaaaaaaaa",
    "https://youtube.com@evil.test/watch?v=aaaaaaaaaaa",
    "https://www.youtube.com/playlist?list=aaaaaaaaaaa",
])
def test_youtube_import_accepts_only_a_single_video(value):
    with pytest.raises(ProjectError):
        footage.youtube_url(value)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg is required")
@pytest.mark.parametrize("mode", ["legacy", "source_only", "separate_reference", "music"])
def test_linked_source_keeps_selected_clip_length_and_independent_audio(tmp_path, monkeypatch, mode):
    original = tmp_path / "source.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=192x320:r=30:d=4", "-f", "lavfi", "-i", "sine=frequency=250:duration=4",
           "-vf", "drawbox=x=40:y=80:w=80:h=160:color=green:t=fill:enable='lt(t,2)',"
           "drawbox=x=40:y=80:w=80:h=160:color=blue:t=fill:enable='gte(t,2)'",
           "-c:v", "libx264", "-threads:v", "1", "-c:a", "aac", original)

    class FakeDownloader:
        def __init__(self, options):
            self.output = options["outtmpl"]
            assert options["allowed_extractors"] == ["youtube"]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def extract_info(self, url, download):
            assert url == "https://www.youtube.com/watch?v=aaaaaaaaaaa" and download
            shutil.copyfile(original, self.output.replace("%(ext)s", "mp4"))
            return {"title": "원본 화면", "uploader": "Source creator", "duration": 4}

    monkeypatch.setattr(research, "_ydl", lambda **options: FakeDownloader(options))
    if mode != "legacy":
        monkeypatch.setattr(youtube, "status", lambda _home: {
            "connected": True, "channel": {"id": "owned-channel", "title": "  내  YouTube 채널  "},
        })
    monkeypatch.setattr(Jobs, "start", lambda self, id_, command, **_: {"id": id_, "command": command})
    def collect(topic, link, **opts):
        assert link == "https://www.youtube.com/watch?v=aaaaaaaaaaa"
        assert opts["analyze_reference"] is False
        return {"topic": topic, "sources": [], "video_analysis": None}

    def analyze(url, topic, **opts):
        assert mode == "separate_reference" and url == REFERENCE and opts["editing_only"]
        return {"hook": "첫 줄에 질문", "structure": ["질문", "답변"], "layout": {"window": "tall", "accent": "mint"}}

    monkeypatch.setattr(research, "collect", collect)
    monkeypatch.setattr(research, "analyze_video", analyze)
    monkeypatch.setattr(footage, "describe_uploads", lambda folder, clips, **_: clips)
    monkeypatch.setattr(footage, "research_clips", lambda brief, *_args, **_kw: [] if not brief["find_clips"]
                        else pytest.fail("searched for a replacement despite the pinned source"))
    monkeypatch.setattr(youtube_copy, "write", lambda *_args, **_kw: None)
    music = tmp_path / "instrumental.wav"
    if mode == "music":
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=600:duration=2", music)
    monkeypatch.setattr(pipeline.bgm, "pick", lambda *_args, **_kw: music if mode == "music" else None)
    monkeypatch.setattr(pipeline.bgm, "tracks", lambda: {"test": [music]})
    monkeypatch.setattr(pipeline.bgm, "ensure_folders", lambda: None)
    for name in ("film_started", "film_waiting", "film_finished", "film_failed"):
        monkeypatch.setattr(pipeline.notify, name, lambda *_args, **_kw: None)

    def script(brief, *_args, **_kw):
        assert brief["seconds_auto"] is False and brief["source_seconds"] in (3, 4)
        return {"title": "실제 화면 위에 내레이션을 얹는 방법?!", "logline": "화면 설명", "styles": [], "keywords": [],
                "hook_title": ["원본 화면 편집", "더빙을 어떻게?"], "lines": [] if brief["audio_mode"] != "narration" else [
                    {"id": 1, "caption": "앞 장면", "narration": "앞 장면을 설명합니다.", "clip": "graphic"},
                    {"id": 2, "caption": "뒤 장면", "narration": "뒤 장면을 설명합니다.", "clip": "graphic"},
                ]}

    def audio(_script, folder, voice, **_):
        assert mode == "separate_reference"
        folder.mkdir(parents=True)
        for i in (1, 2):
            ffmpeg("-f", "lavfi", "-i", f"sine=frequency={400*i}:duration=0.4", folder / f"{i}.wav")
        return {"voice": voice, "durations": {"1": .4, "2": .4}, "total_sec": .8}

    monkeypatch.setattr(pipeline.writer, "write", script)
    monkeypatch.setattr(pipeline.narrator, "synthesize", audio)
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        assert client.post("/api/film/youtube-preview", json={"url": LINK}).status_code == 422
        job = client.post("/api/film/youtube-preview", json={"url": LINK, "rights_confirmed": True}).json()
        assert job["command"][1] == "import-youtube"
        footage.import_youtube(job["command"][2], Path(job["command"][3]))
        imported = client.get(f"/api/uploads/{job['token']}/youtube").json()
        assert imported["duration"] == 4
        assert imported["has_audio"] is True
        assert client.get(imported["preview"], headers={"Range": "bytes=0-63"}).status_code == 206
        body = {"id": "pinned-dub", "mode": "shorts", "shorts_workflow": "footage", "linked_dub": True,
                "link": LINK, "rights_confirmed": True, "find_clips": True, "channel_label": "@채널",
                "clips": [{"token": imported["token"], "name": imported["name"], "start": .5, "end": 3.5,
                           "left": 21, "right": 39, "top": 25, "bottom": 25}]}
        wrong = client.post("/api/projects", json={**body, "link": "https://youtu.be/bbbbbbbbbbb"})
        assert wrong.status_code == 422
        if mode != "legacy":
            body["source_url"] = LINK
            body["link"] = REFERENCE if mode == "separate_reference" else ""
            assert client.post("/api/projects", json={**body, "source_url": REFERENCE}).status_code == 422
        if mode == "separate_reference":
            body.pop("channel_label")
            body["audio_mode"] = "narration"
        if mode == "music":
            body["audio_mode"] = "music"
        actual = client.post("/api/projects", json=body)
        assert actual.status_code == 202, actual.text
        item = Project(tmp_path / "projects" / body["id"])
        state = StateManager(item).load()
        assert state.model_extra["film_brief"]["channel_label"] == ("@채널" if mode == "legacy" else "내 YouTube 채널")
        assert state.model_extra["film_brief"]["topic"] == "원본 화면"
        assert state.model_extra["film_brief"]["edit_reference"] == (REFERENCE if mode == "separate_reference" else None)
        pipeline.run(item)
        final = item.output / "final.mp4"
        output = probe(final)
        assert float(output["format"]["duration"]) == pytest.approx(3, abs=.05)
        assert any(row["codec_type"] == "audio" for row in output["streams"])
        srt = item.output / "final.srt"
        assert srt.is_file() == (mode == "separate_reference")
        shots = json.loads((item.root / "film" / "shots.json").read_text())
        assert all(shot["clip"] == "u1" for shot in shots)
        assert shots[0]["source_start"] == .5 and shots[-1]["source_end"] == 3.5
        for seconds, expected in (("0.2", 1), ("1.25", 1), ("2.8", 2)):
            frame = ffmpeg("-ss", seconds, "-i", final, "-vf", "crop=2:2:540:940", "-frames:v", 1,
                           "-pix_fmt", "rgb24", "-threads:v", 1, "-f", "rawvideo", "-").stdout[:3]
            assert frame[expected] > max(frame[:expected] + frame[expected + 1:]) + 45
        assert "https://www.youtube.com/watch?v=aaaaaaaaaaa" in (item.output / "credits_public.txt").read_text()
        if mode == "separate_reference":
            detail = client.get(f"/api/projects/{item.root.name}/steps/film_research").json()
            assert detail["edit_reference"]["url"] == REFERENCE
            accent = ffmpeg("-ss", "0.2", "-i", final, "-vf", "crop=2:2:80:162", "-frames:v", 1,
                            "-pix_fmt", "rgb24", "-threads:v", 1, "-f", "rawvideo", "-").stdout[:3]
            assert accent[1] > accent[0] + 55 and accent[2] > accent[0] + 30
            assert REFERENCE not in (item.output / "credits_public.txt").read_text()
            assert "00:00:00,300" in srt.read_text()
        if mode == "legacy":
            # Simulate an older project whose preview contained no audio. A settings-only revision
            # restores it from the same source link and includes the previously omitted ending.
            manager = StateManager(item)
            old = manager.load()
            clip = old.model_extra["film_clips"][0]
            clip.pop("has_audio")
            old.model_extra["film_brief"].pop("audio_mode")
            manager.save(old)
            path = item.root / "film" / "clips" / clip["file"]
            muted = path.with_name("muted.mp4")
            ffmpeg("-i", path, "-map", "0:v", "-c:v", "copy", muted)
            muted.replace(path)
            response = client.post(f"/api/projects/{item.root.name}/film/revise",
                                   json={"audio_mode": "source", "source_range": "full"})
            assert response.status_code == 202
            assert response.json()["command"][-4:] == ["--audio-mode", "source", "--source-range", "full"]
            previous_hash = final.read_bytes()
            pipeline.redo(item, pipeline.SCRIPT, audio_mode="source", source_range="full")
            assert float(probe(final)["format"]["duration"]) == pytest.approx(4, abs=.05)
            assert (item.root / "film" / "clips" / "u1-original.m4a").is_file()
            assert next((item.output / "prev").glob("*.mp4")).read_bytes() == previous_hash
