"""DB(PostgreSQL) 로그인·비밀값 테스트. SPEEDCUT_TEST_DATABASE_URL이 있을 때만 돌립니다(서버에서 speedcut_test DB로)."""

import base64
import json
import os

import pytest
from fastapi.testclient import TestClient

TEST_DB = os.environ.get("SPEEDCUT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")


@pytest.fixture
def database(tmp_path, monkeypatch):
    from speedcut import db

    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    key = tmp_path / "master.key"
    key.write_bytes(base64.b64encode(os.urandom(32)))
    monkeypatch.setenv("SPEEDCUT_MASTER_KEY_FILE", str(key))
    with db.connect() as conn:
        conn.execute("TRUNCATE users, sessions, login_attempts, audit_log, secrets RESTART IDENTITY CASCADE")
    return tmp_path


def test_password_is_hashed_and_lockout_after_five_failures(database):
    from speedcut import auth, db

    auth.add_user("demo_user", "correct-horse-1")
    with db.connect() as conn:
        stored = conn.execute("SELECT pw_hash FROM users").fetchone()[0]
    assert "correct-horse-1" not in stored and stored.startswith("$argon2id$")
    assert auth.verify("demo_user", "correct-horse-1", "10.0.0.1")
    for _ in range(5):
        assert auth.verify("demo_user", "wrong", "10.0.0.1") is None
    assert auth.locked("demo_user", "10.0.0.1")
    assert auth.verify("demo_user", "correct-horse-1", "10.0.0.1") is None   # 잠긴 동안은 맞아도 거절


def test_sessions_are_stored_hashed_and_revoked_on_password_change(database):
    from speedcut import auth, db

    auth.add_user("demo_user", "correct-horse-1")
    token = auth.start_session(auth.verify("demo_user", "correct-horse-1", None), None, "pytest")
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM sessions WHERE token_hash = %s", (token.encode(),)).fetchone()[0] == 0
    assert auth.session_user(token) == "demo_user"
    auth.set_password("demo_user", "another-horse-2")
    assert auth.session_user(token) is None


def test_dashboard_login_flow_uses_database(database, monkeypatch):
    from dashboard.server import create_app
    from speedcut import auth

    auth.add_user("demo_user", "correct-horse-1")
    monkeypatch.setenv("SPEEDCUT_ALLOWED_HOSTS", "speedcut.example.com")
    client = TestClient(create_app(database / "home"), base_url="http://speedcut.example.com")
    page = client.get("/")
    assert page.status_code == 200 and 'action="/login"' in page.text   # HAProxy 상태 확인도 200
    assert client.get("/api/projects").status_code == 401
    form = {"content-type": "application/x-www-form-urlencoded"}
    assert "맞지 않습니다" in client.post("/login", content="user=demo_user&password=nope", headers=form).text
    good = client.post("/login", content="user=demo_user&password=correct-horse-1", headers=form, follow_redirects=False)
    assert good.status_code == 303 and "speedcut_session" in client.cookies
    assert client.get("/api/projects").status_code == 200
    client.get("/logout")
    assert client.get("/api/projects").status_code == 401
    client.cookies.clear()
    client.cookies.set("speedcut_session", "forged")
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", auth=("demo_user", "correct-horse-1")).status_code == 200
    assert any(row["action"] == "login.ok" for row in auth.recent())


def test_secrets_live_encrypted_in_db_and_import_removes_files(database, monkeypatch):
    from speedcut import admin, db, vault
    from speedcut.film import elevenlabs, youtube

    home = database / "home"
    home.mkdir()
    monkeypatch.setenv("SPEEDCUT_HOME", str(home))
    monkeypatch.setattr(admin, "_env_files", lambda: [home / ".env"])
    (home / ".env").write_text("ELEVENLABS_API_KEY=el-key\ntelegram_token=1:x\ntelegram_channel=-500\nOTHER=keep\n", encoding="utf-8")
    (home / "youtube_token.json").write_text(json.dumps({"refresh_token": "r-1", "scope": "x"}), encoding="utf-8")
    names = admin.import_secrets(delete_files=True)
    assert names == ["ELEVENLABS_API_KEY", "telegram_channel", "telegram_token", "youtube_token"]
    assert not (home / "youtube_token.json").exists() and (home / ".env").read_text(encoding="utf-8") == "OTHER=keep\n"
    with db.connect() as conn:
        assert all(b"el-key" not in bytes(row[0]) for row in conn.execute("SELECT ciphertext FROM secrets"))
    assert elevenlabs.api_key() == "el-key"
    assert youtube.status(home)["connected"]
    youtube.save_client(json.dumps({"installed": {"client_id": "a.apps.googleusercontent.com", "client_secret": "s"}}), home)
    assert vault.get_json("youtube_client")["client_id"] == "a.apps.googleusercontent.com"
    assert not (home / "youtube_client.json").exists()


def test_telegram_binding_is_private_to_studio_owner(database, monkeypatch):
    from dashboard.server import create_app
    from speedcut import auth, db, notify, vault

    auth.add_user("owner", "correct-horse-1")
    auth.add_user("another", "correct-horse-2")
    app = create_app(database)
    url = "/api/telegram"
    token = "123456:" + "x" * 32
    vault.put("telegram_token", token)
    vault.put("telegram_channel", "-500")
    updates = []
    replies = {"getMe": {"is_bot": True, "username": "example_bot"}, "getWebhookInfo": {"url": ""},
               "getUpdates": updates}
    monkeypatch.setattr(notify, "request_bot", lambda token, method, *args, **kwargs: replies[method])
    monkeypatch.delenv("SPEEDCUT_NOTIFY", raising=False)
    web = TestClient(app, base_url="http://localhost")
    assert web.get(url).status_code == 401
    for uid in (2, 1):
        web.cookies.set("speedcut_session", auth.start_session(uid, None, "test"))
        if uid == 2:
            assert web.post(url + "/link", json={}).status_code == 403
            assert web.post(url + "/disconnect", json={}).status_code == 403
    assert web.get(url).json()["saved"]
    pairing = web.post(url + "/link", json={}).json()
    updates.append({"update_id": 1, "message": {"chat": {"type": "private", "id": 42}, "from": {"id": 42},
                                                "text": "/start " + pairing["code"]}})
    assert web.post(url + "/confirm", json={"code": pairing["code"]}).json()["connected"]
    assert token not in web.get(url).text
    with db.connect() as conn:
        encrypted = conn.execute("SELECT ciphertext FROM secrets WHERE name='telegram_private'").fetchone()[0]
    assert token.encode() not in encrypted
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert notify.settings() == (token, "42")
    assert web.post(url + "/disconnect", json={}).is_success
    assert not notify.settings() and not vault.get("telegram_token")
