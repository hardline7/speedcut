from fastapi.testclient import TestClient

from dashboard.server import create_app
from speedcut import agent_usage


def test_claude_reads_subscription_bars_without_reading_local_tool_usage():
    rows = agent_usage._claude_windows("""
  Current session
  ███                      16% used
  Current week (all models)
  █████████████            44% used
  Current week (Fable)
  ███████████              45% used
  Skills                  % of usage
  /build                  98%
""")
    assert [(row["label"], row["remaining"], row["group"]) for row in rows] == [
        ("5시간", 84, ""), ("주간", 56, ""), ("주간", 55, "fable"),
    ]


def test_agent_adapters_keep_the_limit_period_and_distinguish_used_from_remaining(monkeypatch, tmp_path):
    payload = {
        "grok": {"status": "ok", "period": "weekly", "usedPercent": 81.6, "resetsAt": "2026-12-08T14:20:00Z"},
        "agy": {"command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [
            {"window": "5h", "remaining_fraction": .63, "reset_time": "1970-01-01T00:00:00Z"},
            {"window": "weekly", "remaining_fraction": 0},
        ]}]}}},
    }
    monkeypatch.setattr(agent_usage, "_json", lambda args: payload[args[0]])
    assert agent_usage._grok("grok", tmp_path) == [
        {"label": "주간", "remaining": 18.4, "resets_at": "2026-12-08T14:20:00+00:00", "group": ""}
    ]
    assert agent_usage._gemini("agy", tmp_path) == [
        {"label": "5시간", "remaining": 63, "resets_at": None, "group": "Gemini Models"},
        {"label": "주간", "remaining": 0, "resets_at": None, "group": "Gemini Models"},
    ]
    assert agent_usage._codex_windows({"rateLimits": {
        "primary": {"usedPercent": 70, "windowDurationMins": 10080, "resetsAt": 1796888278},
        "secondary": {"usedPercent": 14, "windowDurationMins": 300},
    }}) == [
        {"label": "주간", "remaining": 30, "resets_at": "2026-12-10T07:37:58+00:00", "group": ""},
        {"label": "5시간", "remaining": 86, "resets_at": None, "group": ""},
    ]
    assert agent_usage._codex_windows({"rateLimits": {"primary": {}}}) == []


def test_usage_endpoint_caches_normalized_windows(tmp_path, monkeypatch):
    calls = []

    def snapshot(home):
        calls.append(home)
        return [{"name": "codex", "label": "Codex", "windows": [{"label": "주간", "remaining": 65}]}]

    monkeypatch.setattr(agent_usage, "snapshot", snapshot)
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        assert client.get("/api/agents/usage").json()["agents"][0]["windows"][0]["remaining"] == 65
        assert client.get("/api/agents/usage").status_code == 200
        assert calls == [tmp_path]
