from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from dashboard.server import create_app
from speedcut import renderq


def test_render_connection_status_distinguishes_fresh_stale_and_unconfigured(monkeypatch, tmp_path):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    fresh = now - timedelta(seconds=35)
    stale = now - renderq.ONLINE_WITHIN
    rows = [
        {"revoked": True, "last_seen": now},
        {"revoked": False, "last_seen": stale},
        {"revoked": False, "last_seen": fresh},
    ]
    monkeypatch.setattr(renderq, "enabled", lambda: True)
    monkeypatch.setattr(renderq, "_now", lambda: now)
    monkeypatch.setattr(renderq, "workers", lambda: rows)
    client = TestClient(create_app(tmp_path), base_url="http://127.0.0.1")

    response = client.get("/api/render-pc/status")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"state": "online", "online_count": 1, "last_seen": fresh.isoformat()}

    rows.pop()
    assert client.get("/api/render-pc/status").json() == {
        "state": "offline", "online_count": 0, "last_seen": stale.isoformat(),
    }

    rows.pop()
    assert client.get("/api/render-pc/status").json() == {
        "state": "unconfigured", "online_count": 0, "last_seen": None,
    }
