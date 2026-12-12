from datetime import datetime
from pathlib import Path

from speedcut import notify


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.setattr(notify, "settings", lambda: ("123:abc", "500"))
    sent = []

    def call(method, fields=None, *, files=None, timeout=60):
        sent.append((method, dict(fields or {})))
        return {"message_id": 100 + len(sent)} if method.startswith("send") else True
    monkeypatch.setattr(notify, "_call", call)
    return sent


def test_old_group_token_can_be_reused_but_never_receives_messages(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.setattr(notify, "_env_files", lambda: [tmp_path / ".env"])
    (tmp_path / ".env").write_text("telegram_token=1:x\ntelegram_channel=-500\n", encoding="utf-8")
    assert notify.legacy_token() == "1:x"
    assert notify.settings() is None


def private(text, mid=8, reply=None):
    msg = {"chat": {"type": "private", "id": 500}, "from": {"id": 500}, "message_id": mid, "text": text}
    if reply is not None:
        msg["reply_to_message"] = {"message_id": reply}
    return msg


def test_approval_requires_private_sender_and_one_current_message(tmp_path, monkeypatch):
    sent = _setup(tmp_path, monkeypatch)
    published = []
    actions = {"publish": lambda pid: published.append(pid) or "시작", "status": lambda: "상태"}
    video = tmp_path / "projects" / "film-1" / "output" / "final.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"one")
    mid = notify.send("완성", project_id="film-1", approve=True)
    for msg in [{**private("승인", reply=mid), "from": {"id": 501}},
                {**private("승인", reply=mid), "chat": {"type": "group", "id": -500}},
                private("승인하지 마세요", reply=mid)]:
        notify.handle({"message": msg}, actions)
    assert published == []
    query = {"id": "test", "data": "pub", "message": private("", mid), "from": {"id": 500}}
    notify.handle({"callback_query": {**query, "from": {"id": 501}}}, actions)
    assert published == []
    notify.handle({"callback_query": query}, actions)
    notify.handle({"callback_query": query}, actions)
    assert published == ["film-1"]
    mid = notify.send("수정", project_id="film-1", approve=True)
    video.write_bytes(b"another")
    notify.handle({"message": private("승인", reply=mid)}, actions)
    assert published == ["film-1"]
    mid = notify.send("완성", project_id="film-1", approve=True)
    notify.handle({"message": private("승인!", reply=mid)}, actions)
    assert published == ["film-1", "film-1"]
    notify.handle({"message": private("/status")}, actions)
    assert sent[-1][1]["text"] == "상태"


def test_telegram_link_rejects_other_chats_and_secrets_never_return(tmp_path, monkeypatch):
    from dashboard.server import create_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    monkeypatch.delenv("SPEEDCUT_NOTIFY", raising=False)
    monkeypatch.setattr(notify, "legacy_token", lambda: None)
    updates = []
    responses = {"getMe": {"is_bot": True, "username": "example_bot"}, "getWebhookInfo": {"url": ""},
                 "getUpdates": updates}
    monkeypatch.setattr(notify, "request_bot", lambda token, method, *a, **kw: responses[method])
    web = TestClient(create_app(tmp_path), base_url="http://localhost")
    token = "123456:" + "a" * 32
    url = "/api/telegram"
    link = web.post(url + "/link", json={"token": token})
    assert link.status_code == 200 and token not in link.text
    body = {"code": link.json()["code"]}
    msg = private("/start " + body["code"])
    updates.append({"update_id": 50, "message": {**msg, "chat": {"type": "group", "id": -500}}})
    updates.append({"update_id": 51, "message": {**msg, "from": {"id": 123}}})
    updates.append({"update_id": 52, "message": private("/start invalid")})
    assert not web.post(url + "/confirm", json=body).json()["connected"]
    updates.append({"update_id": 53, "message": msg})
    assert web.post(url + "/confirm", json={"code": "invalid"}).status_code == 409
    assert web.post(url + "/confirm", json=body).json()["connected"]
    assert web.post(url + "/confirm", json=body).status_code == 410
    assert notify.configuration(tmp_path)["offset"] == 54
    assert token not in web.get(url).text
    assert web.post(url + "/disconnect", json={}).is_success
    assert "token" not in notify.configuration(tmp_path)


def test_telegram_commands_create_real_projects_and_require_publication_approval(tmp_path, monkeypatch):
    import json
    from dashboard.server import create_app
    from dashboard.jobs import Jobs
    from fastapi.testclient import TestClient
    from speedcut.film import lemo, options, voice, youtube
    from speedcut.core.state_manager import StateManager
    from speedcut.project import Project

    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    sent = _setup(tmp_path, monkeypatch)
    catalog = {}
    monkeypatch.setattr(notify, "run_bot", lambda actions, stop: catalog.update(actions))
    monkeypatch.setattr(lemo, "check", lambda: {"ok": True})
    monkeypatch.setattr(voice, "default_voice", lambda engine: "example")
    monkeypatch.setattr(voice, "known", lambda name: True)
    jobs = []
    monkeypatch.setattr(Jobs, "start", lambda self, name, command, **kw: jobs.append(command))
    options.save(tmp_path, {"agent": "codex", "efforts": {"codex": "high"}, "seconds": 45})
    with TestClient(create_app(tmp_path), base_url="http://localhost"):
        for command in ("/short 지구의 위성", "롱폼 10 달 탐사의 역사"):
            notify.handle({"message": private(command)}, catalog)
        assert len(jobs) == 2
        shorts, longform = [json.loads((Path(cmd[2]) / "project.json").read_text())["film_brief"] for cmd in jobs]
        assert shorts["agent"] == "codex" and shorts["reasoning_effort"] == "high"
        assert shorts["aspect"] == "9:16" and shorts["seconds"] == 45
        assert longform["aspect"] == "16:9" and longform["seconds"] == 600
        item = Project(Path(jobs[0][2]))
        manager = StateManager(item)
        state = manager.load()
        state.status = "DONE"
        manager.save(state)
        (item.output / "final.mp4").write_bytes(b"test")
        monkeypatch.setattr(youtube, "status", lambda base: {"connected": True})
        monkeypatch.setattr(youtube, "upload_state", lambda *a, **kw: {})
        monkeypatch.setattr(youtube, "draft", lambda project: {"title": "title"})
        notify.handle({"message": private("/upload " + item.root.name)}, catalog)
        assert len(jobs) == 2 and "reply_markup" in sent[-1][1]
        notify.handle({"message": private("승인", reply=100 + len(sent))}, catalog)
        assert jobs[-1] == ["film", "go-public", str(item.root)]


def test_daily_search_runs_once_a_day_after_nine(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    morning = datetime(2026, 12, 4, 8, 59)
    assert not notify.daily_due(morning)
    nine = datetime(2026, 12, 4, 9, 0)
    assert notify.daily_due(nine)
    assert not notify.daily_due(datetime(2026, 12, 4, 23, 50))   # 밤늦게 켜면 그날은 건너뜀
    notify.mark_daily(nine)
    assert not notify.daily_due(datetime(2026, 12, 4, 10, 0))
    assert notify.daily_due(datetime(2026, 12, 5, 9, 1))


def test_ideas_report_lists_titles(tmp_path, monkeypatch):
    sent = _setup(tmp_path, monkeypatch)
    notify.ideas_found("IT", {"items": [{"title": "우주선 출발"}, {"title": "손님 5명"}]})
    assert "IT 소재 2개" in sent[-1][1]["text"] and "1. 우주선 출발" in sent[-1][1]["text"]


def test_analytics_runs_once_after_midnight(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    assert not notify.analytics_due(datetime(2026, 12, 5, 0, 1))
    assert notify.analytics_due(datetime(2026, 12, 5, 0, 6))
    assert not notify.analytics_due(datetime(2026, 12, 5, 13, 0))
    notify.mark_analytics(datetime(2026, 12, 5, 0, 6))
    assert not notify.analytics_due(datetime(2026, 12, 5, 3, 0))


def test_poll_ignores_queued_commands_and_uses_paired_account(tmp_path, monkeypatch):
    from threading import Event
    from speedcut.ai_pc import ACTOR

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.delenv("SPEEDCUT_NOTIFY", raising=False)
    monkeypatch.setattr(notify, "owner", lambda: "owner")
    notify.configure(tmp_path, {"owner": "owner", "session": "ab" * 8, "token": "mock", "chat": "500", "offset": 10})
    stop = Event()
    replies = []

    def call(token, method, fields, **kwargs):
        if method == "getUpdates":
            if fields["offset"] == "12":
                stop.set()
                return []
            assert fields["offset"] == "10"
            return [{"update_id": i, "message": private("/status")} for i in (9, 10, 10, 11)]
        assert fields["chat_id"] == "500"
        replies.append(fields["text"])
        return {"message_id": 17}

    monkeypatch.setattr(notify, "request_bot", call)
    previous = ACTOR.get()
    notify.run_bot({"status": ACTOR.get}, stop)
    assert ACTOR.get() == previous
    assert replies == ["owner", "owner"]
    assert notify._state()["offset"] == 12
