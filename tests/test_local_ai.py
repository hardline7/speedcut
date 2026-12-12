import subprocess

import pytest
from fastapi.testclient import TestClient

from dashboard.server import create_app
from speedcut import agents, db
from speedcut.project import ProjectError


def test_codex_detection_and_install(monkeypatch, tmp_path):
    monkeypatch.setattr(agents, "_codex_prefix", lambda: tmp_path / "my tools")
    monkeypatch.setattr(agents, "_codex_candidates", lambda: iter([tmp_path / "my tools" / "codex"]))
    monkeypatch.setattr(agents.shutil, "which", lambda name: "npm" if name.startswith("npm") else None)
    calls = []

    def run(args, **opts):
        calls.append(args)
        exe = tmp_path / "my tools" / "codex"
        exe.touch(mode=0o700)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(agents, "_run", run)
    agents.install_codex()
    agents.install_codex()
    assert len(calls) == 1 and calls[0][-1] == "@openai/codex"
    assert str(tmp_path / "my tools") in calls[0]


def test_no_npm(monkeypatch):
    monkeypatch.setattr(agents, "executable", lambda _: None)
    monkeypatch.setattr(agents.shutil, "which", lambda _: None)
    with pytest.raises(ProjectError, match="Node.js"):
        agents.install_codex()


def test_login_status_with_cli_noise(monkeypatch):
    for text, expected in [("Not logged in", False), ("Logged in using ChatGPT", True), ("", None)]:
        monkeypatch.setattr(agents, "_run", lambda *a, **kw: subprocess.CompletedProcess([], 0, "", "WARN plugin sync\n" + text))
        assert agents._logged_in("codex", "codex") is expected


def test_local_install_and_login(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "enabled", lambda: False)
    monkeypatch.setattr(agents, "executable", lambda name: None)
    calls = []
    monkeypatch.setattr(agents, "install_codex", lambda: calls.append("install"))
    monkeypatch.setattr(agents, "open_login", lambda name, device=False: calls.append((name, device)))
    monkeypatch.setattr(agents, "test", lambda name: pytest.fail("must not send a signed-out request"))
    url = "http://127.0.0.1:8430"
    app = create_app(tmp_path)
    client = TestClient(app, base_url=url, client=("127.0.0.1", 8090))
    listing = client.get("/api/agents?detect=true").json()
    assert listing["local"] and not any(row["installed"] for row in listing["agents"])
    path = "/api/agents/codex/"
    for origin in ["", "https://example.org"]:
        assert client.post(path + "install", json={}, headers={"origin": origin}).status_code == 403
    remote = TestClient(app, base_url=url, client=("192.0.2.1", 8090))
    assert remote.post(path + "install", json={}, headers={"origin": url}).status_code == 403
    assert client.post(path + "install", json={}, headers={"origin": url}).status_code == 200
    assert client.post(path + "login", json={}).status_code == 200
    assert client.post(path + "login?device=true", json={}).status_code == 200
    assert calls == ["install", ("codex", False), ("codex", True)]
    assert client.get(path + "status").json()["installed"] is False
    assert client.post(path + "test", json={}).status_code == 422
