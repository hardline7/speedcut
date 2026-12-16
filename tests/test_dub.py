import shutil

from fastapi.testclient import TestClient
import pytest

from dashboard.jobs import Jobs
from dashboard.server import create_app
from speedcut import stt
from speedcut.core.state_manager import StateManager
from speedcut.film import dub_plan, pipeline
from speedcut.media import ffmpeg, probe
from speedcut.project import Project


def test_interpolation_and_matching():
    words = [stt.Word("시작입니다", .3, .8), stt.Word("마지막입니다", 4, 6)]
    lines = dub_plan.sentences("시작입니다. 중간 설명\n마지막입니다.")
    cues = dub_plan.align(lines, words, 180)
    assert [c["text"] for c in cues] == lines
    assert [c["estimated"] for c in cues] == [False, True, False]
    assert 9 == cues[0]["start"] < cues[1]["start"] < cues[2]["start"] == 120
    long = "정확하게 긴 문장을 남겨야 합니다. " * 12
    assert " ".join(dub_plan.sentences(long)) == long.strip()
    assert [c["start"] for c in dub_plan.align(["하나", "둘째"], [], 90)] == [0, 45]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_dub_editor(tmp_path, monkeypatch, illustrated_scene):
    calls = []
    monkeypatch.setattr(Jobs, "start", lambda self, id_, command, **_: {"id": id_})
    monkeypatch.setattr(pipeline.notify, "film_failed", lambda *a, **kw: None)
    def recognize(self, path):
        calls.append(path.name)
        return stt.Transcript([stt.Word(word, i, i+.9) for i, word in enumerate(["마당", "정원", "마무리"])], [])
    monkeypatch.setattr(stt.Recognizer, "transcribe", recognize)
    drawings = []
    def choose(name, prompt, **kwargs):
        if "벡터 애니메이션" in prompt:
            assert "마무리" in prompt and "paper-popup" in prompt
            drawings.append(prompt)
            return illustrated_scene
        if name == "gemini":
            assert kwargs["files"][0].stat().st_size > 0
            return '{"s1":"정원","s2":"마당"}'
        assert "정원" in prompt
        return '{"1":"s2","2":"s1"}'
    monkeypatch.setattr(dub_plan.agents, "ask", choose)
    monkeypatch.setattr(dub_plan.agents, "executable", lambda name: "test")
    monkeypatch.setattr(dub_plan.agents.ai_pc, "target", lambda name: None)
    project = Project(tmp_path / "projects" / "garden")
    manager = StateManager(project)
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        assert client.get("/api/uploads/dub-space?size=999999999999999999").status_code == 507

        def upload(name, source):
            path = tmp_path / name
            ffmpeg("-f", "lavfi", "-i", source, path)
            return client.post("/api/uploads?filename="+name, content=path.read_bytes(),
                               headers={"Content-Type": "application/octet-stream"}).json()["token"]
        clips = [{"token": upload(f"clip{i}.mp4", "testsrc2=s=320x180:r=30:d=1"), "name": str(i)} for i in range(2)]
        payload = {"id": "garden", "mode": "longform", "style": "paper-popup", "autopilot": False, "dub": {"clips": clips,
                   "text": "마당\n정원\n마무리", "audio": upload("dub.mp3", "sine=frequency=440:duration=3"),
                   "music": upload("music.mp3", "sine=frequency=220:duration=1")}}
        response = client.post("/api/projects", json=payload)
        assert response.status_code == 202, response.text
        pipeline.run(project)
        state = manager.load()
        assert state.status == "WAITING_HUMAN_REVIEW"
        assert client.get("/api/projects/garden").json()["studio_mode"] == "longform"
        plan = state.dub["plan"]
        assert [shot["clip"] for shot in plan["shots"]] == ["u2", "u1", "graphic"]
        request = {**plan, "output": "final", "revision": state.dub["revision"]}
        request["cues"][0]["text"] = "새 자막"
        request["shots"][0]["clip"] = "../outside"
        assert client.post("/api/projects/garden/dub/render", json=request).status_code == 422
        request["shots"][0]["clip"] = "u1"
        assert client.post("/api/projects/garden/dub/render", json=request).status_code == 202
        assert client.post("/api/projects/garden/dub/render", json=request).status_code == 422
        pipeline.run(project)
        assert calls == ["dub.wav"]
        assert len(drawings) == 1
        assert manager.load().dub["illustration_style"] == "paper-popup"
        assert manager.load().status == "DONE"
        assert "새 자막" in (project.output / "final.srt").read_text(encoding="utf-8")
        for path, width in [(project.work / "rough_cut.mp4", 768), (project.output / "final.mp4", 1920)]:
            video, audio = probe(path)["streams"]
            assert video["width"] == width and int(video["nb_frames"]) == 90
            assert float(audio["duration"]) == pytest.approx(3, abs=.04)
            def pixels(t):
                return ffmpeg("-ss", t, "-i", path, "-vf", "scale=100:60,crop=100:36:0:0",
                              "-frames:v", 1, "-f", "rawvideo", "-pix_fmt", "gray", "-").stdout
            for t in (.1, 1.1, 2.1):
                assert sum(abs(x-y) for x, y in zip(pixels(t), pixels(t+.55))) > 5000


def test_many_files_follow_audio_past_three_minutes():
    clips = [dict(id=f"u{i}", name=str(i), frames=120, file=f"{i}.mp4") for i in range(50)]
    windows = dub_plan.inspect_clips(None, clips, False, None, print)
    frames = 190 * dub_plan.FPS
    cues = dub_plan.align(["대본"] * 38, [], frames)
    shots, _ = dub_plan.allocate(windows, cues, frames, None, print)
    assert sum(s["length"] for s in shots) == frames
    assert len({s["clip"] for s in shots}) == 48
    assert all(s["offset"] + s["length"] <= 120 for s in shots)
    assert all(a["start"] + a["length"] == b["start"] for a, b in zip(shots, shots[1:]))


def test_protect_scripted_fillers_and_repetitions():
    from speedcut.film.dub_audio import _extra_fillers

    words = [stt.Word(text, n, n+.4) for n, text in enumerate(["그", "영상", "음", "이제", "꼭", "꼭", "보세요"])]
    keep = ["그 영상 음 이제 꼭 꼭 보세요"]
    assert not _extra_fillers(words, keep, 7)
    extras = _extra_fillers(words, ["그 영상 이제 꼭 꼭 보세요"], 7)
    assert len(extras) == 1 and extras[0].span.start < 2 < extras[0].span.end
    words[2] = stt.Word("음", 2, 2.4, .1)
    assert not _extra_fillers(words, ["그 영상 이제 꼭 꼭 보세요"], 7)
    assert not _extra_fillers(words, ["전혀 다른 글입니다"], 7)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
def test_dub_cleanup_remaps_timestamps(tmp_path):
    import wave
    from speedcut.film.dub_audio import clean

    raw = tmp_path / "unmodified.wav"
    # Give the filler a unique sample value to verify removal from the actual waveform.
    with wave.open(str(raw), "wb") as f:
        f.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        for tenths, value in [(5, 0), (6, 3000), (3, 0), (3, 12000), (13, 0), (8, 4000), (10, 0)]:
            f.writeframes(value.to_bytes(2, "little") * (tenths*4800*2))
    words = [stt.Word("시작.", .5, 1.1), stt.Word("음", 1.4, 1.7), stt.Word("끝입니다.", 3, 3.8)]
    lines = ["시작.", "끝입니다."]
    path = tmp_path / "dub.wav"
    results = []
    for level in ["off", "light", "normal", "strong"]:
        shutil.copyfile(raw, path)
        mapped, frames, summary = clean(path, lines, words, 144, level, True)
        assert summary["filler"] == 1
        assert summary["silence"] == (0 if level == "off" else 3)
        assert frames + summary["saved_frames"] == 144
        assert [w.w.strip() for w in mapped] == lines
        assert mapped[1].start < 3
        with wave.open(str(path)) as f:
            assert f.getnframes() == frames * 1600
            assert (12000).to_bytes(2, "little") * 100 not in f.readframes(f.getnframes())
            cue = dub_plan.align(lines, mapped, frames)[1]
            f.setpos(cue["start"]*1600 + 2400)
            assert int.from_bytes(f.readframes(1)[:2], "little") == 4000
        results.append(frames)
    assert all(a > b for a, b in zip(results, results[1:]))
    shutil.copyfile(raw, path)
    assert clean(path, lines, words, 144, "off", False)[:2] == (words, 144)
    assert clean(path, lines, [], 144, "normal", True)[:2] == ([], 144)
    assert raw.read_bytes() == path.read_bytes()
    mapped, _, stats = clean(path, lines, words, 144, "normal", False)
    assert len(mapped) == 3 and stats["filler"] == 0 and stats["silence"] > 0


def test_strong_trim_respects_a_breath_inside_the_gap():
    from speedcut.edit import cuts
    from speedcut.film.dub_audio import _pauses
    from speedcut.timeline import Span

    words = [stt.Word("앞.", 0, 1), stt.Word("뒤.", 4, 5)]
    quiet = [Span(1.1, 3.45), Span(3.65, 3.95)]
    normal = _pauses(words, quiet, 5, 1)
    strong = _pauses(words, quiet, 5, .6)
    assert normal[0].span.duration < strong[0].span.duration
    assert strong[0].span == quiet[0]
    assert not cuts.silence_proposals(words, quiet, pause_scale=.6)
