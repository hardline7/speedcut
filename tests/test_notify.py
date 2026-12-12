from datetime import datetime

from speedcut import notify


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.setattr(notify, "settings", lambda: ("123:abc", "-500"))
    sent = []

    def call(method, fields=None, *, files=None, timeout=60):
        sent.append((method, dict(fields or {})))
        return {"message_id": 100 + len(sent)} if method.startswith("send") else True
    monkeypatch.setattr(notify, "_call", call)
    return sent


def test_settings_skip_during_tests_and_clean_invisible_characters(tmp_path, monkeypatch):
    assert notify.settings() is None   # pytest 중에는 실제로 보내지 않습니다
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.delenv("SPEEDCUT_NOTIFY", raising=False)
    monkeypatch.setattr(notify, "_env_files", lambda: [tmp_path / ".env"])
    (tmp_path / ".env").write_text("telegram_token=1:x\ntelegram_channel=​-5001234567\n", encoding="utf-8")
    assert notify.settings() == ("1:x", "-5001234567")
    monkeypatch.setenv("SPEEDCUT_NOTIFY", "0")
    assert notify.settings() is None


def test_reply_approval_and_button_publish_only_from_our_chat(tmp_path, monkeypatch):
    sent = _setup(tmp_path, monkeypatch)
    published = []
    actions = {"publish": lambda pid: published.append(pid) or "시작", "status": lambda: "상태", "discover": lambda: "찾기"}
    notify.film_finished("film-1", "달빛 열차", tmp_path / "missing.mp4")
    message_id = sent[-1][1] and 101
    assert notify.project_for(message_id) == "film-1" and "reply_markup" in sent[-1][1]

    notify.handle({"message": {"chat": {"id": -999}, "text": "승인", "reply_to_message": {"message_id": message_id}}}, actions)
    assert published == []                                    # 다른 방에서 온 승인은 무시
    notify.handle({"message": {"chat": {"id": -500}, "text": "보류", "reply_to_message": {"message_id": message_id}}}, actions)
    assert published == []
    notify.handle({"message": {"chat": {"id": -500}, "text": "승인!", "message_id": 7, "reply_to_message": {"message_id": message_id}}}, actions)
    assert published == ["film-1"] and sent[-1][1]["reply_to_message_id"] == "7"
    notify.handle({"callback_query": {"id": "q", "data": "pub:film-2", "message": {"chat": {"id": -500}, "message_id": 9}}}, actions)
    assert published == ["film-1", "film-2"]
    notify.handle({"message": {"chat": {"id": -500}, "text": "/status", "message_id": 8}}, actions)
    assert sent[-1][1]["text"] == "상태"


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
