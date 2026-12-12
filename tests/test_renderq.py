import io
import os
import tarfile
import threading

import pytest
from fastapi.testclient import TestClient

from speedcut import renderq
from speedcut.project import ProjectError

TEST_DB = os.environ.get("SPEEDCUT_TEST_DATABASE_URL")


def test_pack_skips_rebuildable_parts_and_unpack_round_trips(tmp_path):
    film = tmp_path / "film"
    for rel, body in {"BRIEF.md": "brief", "voice/a.mp3": "v", "out/frame.jpg": "x", ".venv/x": "x",
                      "_build/node_modules/m.js": "x", "src/out/keep.txt": "keep"}.items():
        (film / rel).parent.mkdir(parents=True, exist_ok=True)
        (film / rel).write_text(body, encoding="utf-8")
    archive = tmp_path / "a.tar.gz"
    renderq.pack(film, archive)
    with tarfile.open(archive) as tar:
        names = set(tar.getnames())
    assert names == {"BRIEF.md", "voice/a.mp3", "src/out/keep.txt"}
    target = tmp_path / "back"
    renderq.unpack(archive, target)
    assert (target / "voice" / "a.mp3").read_text(encoding="utf-8") == "v"


def test_pack_sends_reused_broll_as_regular_files(tmp_path):
    film = tmp_path / "film"
    film.mkdir()
    first = film / "B-roll-01.png"
    first.write_bytes(b"same photo in two scenes")
    os.link(first, film / "B-roll-05.png")
    archive = tmp_path / "timeline.tar.gz"
    renderq.pack(film, archive)
    with tarfile.open(archive, "r:gz") as bundle:
        assert all(member.isfile() for member in bundle.getmembers())
    target = tmp_path / "pc"
    renderq.unpack(archive, target)
    assert (target / "B-roll-01.png").read_bytes() == (target / "B-roll-05.png").read_bytes() == first.read_bytes()


@pytest.mark.parametrize("name", ["../evil.txt", "/abs/evil.txt"])
def test_unpack_refuses_paths_outside_the_folder(tmp_path, name):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(name)
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(ProjectError):
        renderq.unpack(archive, tmp_path / "film")
    assert not (tmp_path / "evil.txt").exists()


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_server_hands_render_to_pc_worker_and_gets_result(tmp_path, monkeypatch):
    import base64

    from dashboard.server import create_app
    from speedcut import db

    home = tmp_path / "home"
    monkeypatch.setenv("SPEEDCUT_HOME", str(home))
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    monkeypatch.setenv("SPEEDCUT_RENDER", "remote")
    key = tmp_path / "k"
    key.write_bytes(base64.b64encode(os.urandom(32)))
    monkeypatch.setenv("SPEEDCUT_MASTER_KEY_FILE", str(key))
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    film = home / "projects" / "p1" / "film"
    film.mkdir(parents=True)
    (film / "BRIEF.md").write_text("brief", encoding="utf-8")
    token = renderq.add_worker("pc")
    client = TestClient(create_app(home), base_url="http://127.0.0.1:8430")
    assert client.get("/api/worker/next?wait=0").status_code == 401
    assert client.get("/api/worker/next?wait=0", headers={"Authorization": "Bearer scw_wrong"}).status_code == 401

    logs, result = [], {}
    def wait_for_render():
        from speedcut import reasoning
        with reasoning.use("claude", "max"):
            result["final"] = renderq.wait(film, "render", "claude", None, log=logs.append, poll=0.2)

    waiter = threading.Thread(target=wait_for_render)
    waiter.start()
    auth = {"Authorization": f"Bearer {token}"}
    job = None
    for _ in range(50):
        reply = client.get("/api/worker/next?wait=1", headers=auth)
        if reply.status_code == 200:
            job = reply.json()
            break
    assert job and job["project"] == "p1" and job["kind"] == "render"
    assert job["effort"] == "max"
    with tarfile.open(fileobj=io.BytesIO(client.get(f"/api/worker/jobs/{job['id']}/input", headers=auth).content)) as tar:
        assert tar.getnames() == ["BRIEF.md"]
    assert client.post(f"/api/worker/jobs/{job['id']}/log", json={"lines": ["렌더 중 50%"]}, headers=auth).json() == {"cancelled": False}
    made = tmp_path / "made"
    made.mkdir()
    (made / "final.mp4").write_bytes(b"0" * 20_000)
    renderq.pack(made, tmp_path / "r.tar.gz")
    put = client.put(f"/api/worker/jobs/{job['id']}/result", content=(tmp_path / "r.tar.gz").read_bytes(),
                     headers={**auth, "Content-Type": "application/octet-stream"})
    assert put.status_code == 200
    waiter.join(timeout=20)
    assert result["final"] == film / "final.mp4" and (film / "final.mp4").stat().st_size == 20_000
    assert "렌더 중 50%" in logs and (film / "BRIEF.md").exists()
    renderq.revoke_worker("pc")
    assert client.get("/api/worker/next?wait=0", headers=auth).status_code == 401


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_watchdog_alerts_once_when_worker_goes_quiet_and_when_it_returns(monkeypatch):
    from datetime import timedelta

    from speedcut import db

    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    token = renderq.add_worker("pc")
    renderq.worker_for(token)   # 방금 연락함
    sent = []
    state = renderq.check_workers({}, sent.append)
    assert sent == [] and state == {"workers": {}, "jobs": {}}
    later = renderq._now() + timedelta(minutes=6)
    state = renderq.check_workers(state, sent.append, now=later)
    assert len(sent) == 1 and "연락이 끊겼습니다" in sent[0]
    state = renderq.check_workers(state, sent.append, now=later)
    assert len(sent) == 1                     # 같은 상태는 다시 알리지 않습니다
    renderq.worker_for(token)
    state = renderq.check_workers(state, sent.append)
    assert len(sent) == 2 and "다시 연결" in sent[1] and state["workers"] == {}


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_resume_reattaches_to_the_job_the_pc_is_still_doing(tmp_path, monkeypatch):
    from speedcut import db

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    film = tmp_path / "home" / "projects" / "p2" / "film"
    film.mkdir(parents=True)
    (film / "BRIEF.md").write_text("b", encoding="utf-8")
    first, attached = renderq.submit(film, "render", "claude")
    assert not attached and renderq.claim("pc")["id"] == first
    again, attached = renderq.submit(film, "render", "claude")       # 서버만 재시작된 경우
    assert again == first and attached
    other, attached = renderq.submit(film, "revise", "claude", "더 밝게")   # 다른 작업은 새로
    assert other != first and not attached


def test_only_one_worker_runs_on_a_pc(tmp_path, monkeypatch):
    import subprocess
    import sys

    from speedcut.film import worker

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.setattr(worker, "_lock_handle", None)
    assert worker.single_instance()
    other = subprocess.run([sys.executable, "-c", "from speedcut.film import worker; print(worker.single_instance())"],
                           capture_output=True, text=True, env={**os.environ, "SPEEDCUT_HOME": str(tmp_path)})
    assert other.stdout.strip() == "False"                         # 두 번째 워커는 못 뜹니다
    worker._lock_handle.close()


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_only_target_app_worker_claims_unexpired_concat_open(monkeypatch):
    from speedcut import db

    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    first = renderq.open_concat("project", "pc", "편집")
    assert renderq.open_concat("project", "pc", "편집") == first
    assert renderq.claim("pc") is None
    assert renderq.claim("pc", concat=True, concat_only=True, layered=True) is None
    assert renderq.claim("other", concat=True, concat_only=True, opens=True) is None
    assert renderq.claim("pc", concat=True, concat_only=True, opens=True)["id"] == first
    assert renderq.finish_concat_open(first, "other") is False
    assert renderq.finish_concat_open(first, "pc") is True
    assert renderq.concat_open_status("project", first)["status"] == "done"
    assert renderq.concat_open_status("other", first) is None

    late = renderq.open_concat("project", "pc", "편집")
    with db.connect() as conn:
        conn.execute("UPDATE render_jobs SET created_at = now() - interval '2 minutes' WHERE id = %s", (late,))
    assert renderq.claim("pc", concat=True, concat_only=True, opens=True) is None
    assert renderq.concat_open_status("project", late)["status"] == "failed"
    assert not renderq.project_pending("project")


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_closed_concat_can_receive_open_but_not_render(monkeypatch):
    from speedcut import db
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    monkeypatch.setenv("SPEEDCUT_RENDER", "remote")
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    token = renderq.add_worker("pc")
    assert renderq.worker_for(token) == "pc"
    renderq.report_concat("pc", None, "window", layered=True, opens=True)
    assert not renderq.concat_workers()
    assert renderq.concat_workers(launchable=True)[0]["name"] == "pc"
    with db.connect() as conn:
        conn.execute("INSERT INTO render_jobs (id,project,kind,lead,target_worker) VALUES ('a','other','concat-native','codex','pc')")
    job_id = renderq.open_concat("demo", "pc", "편집")
    assert renderq.claim("pc", concat_only=True, opens=True, layered=True)["id"] == job_id
    assert renderq.finish_concat_open(job_id, "pc")
    assert renderq.claim("pc", concat_only=True, opens=True, layered=True) is None
