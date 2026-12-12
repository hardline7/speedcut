import base64
import io
import json
import os
import tarfile
import threading
import wave

import pytest

from speedcut.film import voice, voicestudio
from speedcut.project import ProjectError

TEST_DB = os.environ.get("SPEEDCUT_TEST_DATABASE_URL")
PROFILES = [{"profile": "d00d0001", "name": "demo_voice", "kind": "clone", "version": "2"},
            {"profile": "aa11", "name": "narrator", "kind": "design", "version": "1"}]


def _wav(path, seconds=0.5):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\x00\x20\x00\xe0" * int(12000 * seconds))   # 들리는 크기(무음 자르기에 안 잘림)
    return path


def test_voice_studio_profile_preference(monkeypatch):
    monkeypatch.setattr(voicestudio, "remote", lambda: False)
    monkeypatch.setattr(voicestudio, "local_profiles", lambda: PROFILES[::-1])
    monkeypatch.delenv("SPEEDCUT_VOICESTUDIO_VOICE", raising=False)
    assert voicestudio.default_voice() == "vs:aa11"
    monkeypatch.setenv("SPEEDCUT_VOICESTUDIO_VOICE", "Demo_Voice")
    assert voicestudio.default_voice() == "vs:d00d0001"
    monkeypatch.setenv("SPEEDCUT_VOICESTUDIO_VOICE", "missing")
    assert voicestudio.default_voice() == "vs:aa11"


def test_first_profile_is_the_default_voice_studio_voice_and_engine(monkeypatch):
    monkeypatch.setattr(voicestudio, "remote", lambda: False)
    monkeypatch.setattr(voicestudio, "local_profiles", lambda: PROFILES)
    rows = voicestudio.catalog()
    assert [row["id"] for row in rows] == ["vs:d00d0001", "vs:aa11"] and rows[0]["default"]
    assert voice.default_voice("voicestudio") == "vs:d00d0001" == voice.news_voice("voicestudio")
    assert voice.known("vs:aa11") and not voice.known("vs:gone") and voice.label("vs:aa11") == "narrator (Voice Studio)"
    assert voice.engine_of("vs:aa11") == "voicestudio" and voice.engine_of("ko-KR-SunHiNeural") == "elevenlabs"


def test_voice_studio_down_falls_back_to_the_other_engine_default(monkeypatch):
    monkeypatch.setattr(voicestudio, "remote", lambda: False)

    def down():
        raise ProjectError("꺼짐")

    monkeypatch.setattr(voicestudio, "local_profiles", down)
    monkeypatch.setattr(voice.elevenlabs, "api_key", lambda: None)
    assert voicestudio.catalog() == [] and voice.default_voice("voicestudio") == voice.DEFAULT_VOICE


def test_speak_sends_profile_and_fixed_seed(tmp_path, monkeypatch):
    sent = {}

    class Reply(io.BytesIO):
        headers = {"Content-Type": "audio/wav"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_open(path, *, data=None, headers=None, timeout=10):
        sent.update(path=path, data=data.decode("utf-8"), headers=headers)
        return Reply(b"R" * 5000)

    monkeypatch.setattr(voicestudio, "_open", fake_open)
    out = voicestudio.speak("d00d0001", "안녕하세요", tmp_path / "a.wav")
    assert out.read_bytes() == b"R" * 5000 and sent["path"] == "/generate"
    for part in ('name="profile_id"\r\n\r\nd00d0001', 'name="seed"\r\n\r\n42', 'name="language"\r\n\r\nko', "안녕하세요"):
        assert part in sent["data"]
    with pytest.raises(ProjectError):
        voicestudio.speak("../x", "a", tmp_path / "b.wav")


def test_synthesize_here_makes_lines_and_durations(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(voicestudio, "speak", lambda profile, text, target: calls.append(text) or _wav(target, 1.0))
    script = {"lines": [{"id": 1, "caption": "자막1", "narration": "첫 줄, 입니다", "tts": None},
                        {"id": 2, "caption": "자막2", "narration": "둘째 줄"}]}
    made = voicestudio.synthesize_here(script, tmp_path / "voice", "vs:d00d0001", 1.0, log=lambda m: None)
    assert made["provider"] == "voicestudio" and set(made["durations"]) == {"1", "2"} and made["total_sec"] > 1
    assert calls == ["첫 줄 입니다", "둘째 줄"]                          # 쉼표 쉼은 뺍니다
    lines = json.loads((tmp_path / "voice" / "lines.json").read_text(encoding="utf-8"))
    assert [row["voice"] for row in lines] == ["vs:d00d0001"] * 2
    voicestudio.synthesize_here(script, tmp_path / "voice", "vs:d00d0001", 1.0, log=lambda m: None)
    assert len(calls) == 2                                              # 같은 문장은 다시 만들지 않습니다


def test_remote_voice_receives_decimal_pronunciation_without_a_worker_upgrade(tmp_path, monkeypatch):
    from speedcut import renderq

    def wait(folder, *_args, **_kwargs):
        request = json.loads((folder / "request.json").read_text())
        row = request["script"]["lines"][0]
        assert row["tts"] == "이십사쩜 오퍼센트"
        assert row["caption"] == "24.5%"
        (folder / "result.json").write_text("{}")

    monkeypatch.setattr(voicestudio, "find", lambda _: {"name": "demo_voice"})
    monkeypatch.setattr(voicestudio, "remote", lambda: True)
    monkeypatch.setattr(renderq, "wait", wait)
    voicestudio.synthesize({"lines": [{"id": 1, "narration": "이십 사 점 오퍼센트", "caption": "24.5%"}]},
                           tmp_path / "project" / "film" / "voice", "vs:d00d0001", 1.0)


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_server_gets_voice_list_from_worker_and_hands_voice_job_to_pc(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from dashboard.server import create_app
    from speedcut import db, renderq

    home = tmp_path / "home"
    monkeypatch.setenv("SPEEDCUT_HOME", str(home))
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    monkeypatch.setenv("SPEEDCUT_RENDER", "remote")
    key = tmp_path / "k"
    key.write_bytes(base64.b64encode(os.urandom(32)))
    monkeypatch.setenv("SPEEDCUT_MASTER_KEY_FILE", str(key))
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    token = renderq.add_worker("pc")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(create_app(home), base_url="http://127.0.0.1:8430")

    assert client.post("/api/worker/voices", json={"voices": PROFILES}).status_code == 401
    need = client.post("/api/worker/voices", json={"voices": PROFILES + [{"profile": "../bad", "version": "1"}]}, headers=auth).json()
    assert sorted(need["need_samples"]) == ["aa11", "d00d0001"]
    sample = _wav(tmp_path / "s.wav").read_bytes()
    assert client.put("/api/worker/voices/d00d0001/sample?version=2", content=sample, headers=auth).status_code == 200
    assert client.post("/api/worker/voices", json={"voices": PROFILES}, headers=auth).json() == {"need_samples": ["aa11"]}
    assert voice.default_voice("voicestudio") == "vs:d00d0001"
    assert voicestudio.sample("vs:d00d0001", tmp_path / "c").read_bytes() == sample
    with pytest.raises(ProjectError):
        voicestudio.sample("vs:aa11", tmp_path / "c")

    folder = home / "projects" / "p3" / "film" / "voice"
    script = {"lines": [{"id": 1, "caption": "자막", "narration": "안녕하세요"}]}
    result = {}
    waiter = threading.Thread(target=lambda: result.setdefault("made", voice.synthesize(script, folder, "vs:d00d0001", log=lambda m: None)))
    monkeypatch.setattr(renderq, "wait", _fast_wait(renderq.wait))
    waiter.start()
    job = None
    for _ in range(50):
        reply = client.get("/api/worker/next?wait=1", headers=auth)
        if reply.status_code == 200:
            job = reply.json()
            break
    assert job and job["kind"] == "voice" and job["project"] == "p3"
    with tarfile.open(fileobj=io.BytesIO(client.get(f"/api/worker/jobs/{job['id']}/input", headers=auth).content)) as tar:
        asked = json.load(tar.extractfile("request.json"))
    assert asked["voice"] == "vs:d00d0001" and asked["script"]["lines"][0]["narration"] == "안녕하세요"
    made = tmp_path / "made"
    _wav(made / "1.wav")
    (made / "result.json").write_text(json.dumps({"voice": "vs:d00d0001", "provider": "voicestudio",
                                                  "durations": {"1": 0.5}, "total_sec": 0.5}), encoding="utf-8")
    renderq.pack(made, tmp_path / "r.tar.gz")
    assert client.put(f"/api/worker/jobs/{job['id']}/result", content=(tmp_path / "r.tar.gz").read_bytes(),
                      headers={**auth, "Content-Type": "application/octet-stream"}).status_code == 200
    waiter.join(timeout=20)
    assert result["made"]["provider"] == "voicestudio" and (folder / "1.wav").is_file()


def _fast_wait(real):
    def wait(*args, **kwargs):
        return real(*args, **{**kwargs, "poll": 0.2})
    return wait
