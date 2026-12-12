from datetime import datetime, timedelta, timezone
from time import sleep

from fastapi.testclient import TestClient

from dashboard.jobs import Jobs
from dashboard.server import create_app
from speedcut.film import competitor_report, competitors, lemo, pipeline, youtube

CHANNEL = "UC" + "a" * 22
VIDEOS = ["abcdefghij" + str(i) for i in range(5)]
NOW = datetime(2026, 12, 4, 8, tzinfo=timezone.utc)


def test_monitoring_routes_and_production_queue(tmp_path, monkeypatch):
    calls = []
    videos = []
    for index, video_id in enumerate(VIDEOS):
        age = timedelta(hours=48 if index == 3 else index + 1)
        videos.append({
            "id": video_id,
            "snippet": {"title": f"영상 {index}", "publishedAt": (NOW - age).isoformat()},
            "contentDetails": {"duration": "PT4M" if index == 4 else "PT2M"},
            "statistics": {"viewCount": str([400, 80, 120, 50, 100][index])},
            "status": {"privacyStatus": "public"},
        })
    # The fourth short belongs to another age band. Add a historical peer in the first band.
    historic = {"id": "peer1234567", "title": "과거 영상", "published_at": "2026-12-03T01:00:00+00:00",
                "seconds": 60, "views": 100}

    def youtube_get(resource, home, **params):
        calls.append((resource, params))
        return {
            "channels": [{"id": CHANNEL, "snippet": {"title": "참고 채널"},
                          "contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}],
            "playlistItems": [{"contentDetails": {"videoId": video}} for video in VIDEOS],
            "videos": videos,
        }[resource]

    monkeypatch.setattr(competitors, "_page", lambda resource, home, **params: {"items": youtube_get(resource, home, **params)})
    monkeypatch.setattr(competitors, "_now", lambda: NOW)
    monkeypatch.setattr(youtube, "status", lambda home: {"connected": True})
    monkeypatch.setattr(lemo, "check", lambda: {"ok": True})
    created = []
    monkeypatch.setattr(pipeline, "create_batch", lambda home, items, settings: created.extend(items) or ["demo"])
    monkeypatch.setattr(Jobs, "start_film_batch", lambda *_: {"id": "test-job"})

    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        assert client.post("/api/competitors", json={"channel": "https://example.com/@no"}).status_code == 422
        response = client.post("/api/competitors", json={"channel": "https://www.youtube.com/@example/shorts"})
        assert response.status_code == 200
        assert calls[0][1]["forHandle"] == "@example"
        assert len(response.json()["channels"][0]["videos"]) == 4

        state = competitors.load(tmp_path)
        state["channels"][CHANNEL]["samples"]["2026-12-03"] = {
            "at": "2026-12-03T08:00:00+00:00", "videos": [historic],
        }
        competitors.save(tmp_path, state)
        latest = client.post("/api/competitors/refresh", json={}).json()
        rows = {row["id"]: row for row in latest["channels"][0]["videos"]}
        assert rows[VIDEOS[0]]["ratio"] == 4
        assert rows[VIDEOS[3]]["ratio"] is None
        assert latest["due"] is False

        result = client.post("/api/ideas/generate", json={"items": [
            {"category": "competitor", "id": VIDEOS[0], "angle": "우리 시청자가 궁금해할 질문"},
        ]})
        assert result.status_code == 202
        assert created[0]["item"]["reference"]["url"] == f"https://www.youtube.com/watch?v={VIDEOS[0]}"
        assert created[0]["item"]["title"] == "우리 시청자가 궁금해할 질문"
        assert client.request("DELETE", f"/api/competitors/{CHANNEL}", json={}).json()["channels"] == []


def test_channel_report_tracks_second_page_lives_comments_and_own_channel(tmp_path, monkeypatch):
    own, other = "UC" + "o" * 22, "UC" + "b" * 22
    published = "2026-12-02T23:30:00+00:00"
    live_start = "2026-12-03T15:10:00+00:00"
    rows = {}
    for ident, title, duration, views in (
        ("a1234567890", "경쟁 채널 쇼츠", "PT30S", 1200),
        ("b1234567890", "경쟁 채널 긴 영상", "PT8M", 300),
        ("c1234567890", "경쟁 채널 라이브", "PT60M", 600),
        ("o1234567890", "내 채널 쇼츠", "PT50S", 450),
        ("d1234567890", "다른 경쟁 채널 쇼츠", "PT40S", 50),
    ):
        rows[ident] = {"id": ident, "snippet": {"title": title, "publishedAt": published},
                       "contentDetails": {"duration": duration}, "status": {"privacyStatus": "public"},
                       "statistics": {"viewCount": str(views), "commentCount": "6"}}
    rows["c1234567890"]["liveStreamingDetails"] = {"actualStartTime": live_start, "scheduledStartTime": published}
    calls = []

    def page(resource, _, **params):
        calls.append((resource, params))
        if resource == "channels":
            ident = params.get("id") or (CHANNEL if params.get("forHandle") == "@first" else other)
            return {"items": [{"id": ident, "snippet": {"title": "내 채널" if ident == own else ident},
                              "contentDetails": {"relatedPlaylists": {"uploads": ident}}, "statistics": {"viewCount": "1800"}}]}
        if resource == "playlistItems":
            ident = params["playlistId"]
            ids = ({own: ["o1234567890"], other: ["d1234567890"]}.get(ident) or
                   (["b1234567890", "c1234567890"] if params.get("pageToken") else ["a1234567890"]))
            items = [{"contentDetails": {"videoId": video_id}, "snippet": {"publishedAt": published}} for video_id in ids]
            return {"items": items, **({"nextPageToken": "next"} if ident == CHANNEL and not params.get("pageToken") else {})}
        if resource == "videos":
            return {"items": [rows[ident] for ident in params["id"].split(",")]}
        return {"items": [{"snippet": {"totalReplyCount": 3, "topLevelComment": {
            "id": params["videoId"] + "-comment", "snippet": {"textDisplay": "다음 영상도 설명해 주세요", "likeCount": 4,
                                                             "authorDisplayName": "댓글 작성자"}
        }}}]}

    monkeypatch.setattr(competitors, "_page", page)
    monkeypatch.setattr(competitors, "_now", lambda: NOW)
    monkeypatch.setattr(youtube, "status", lambda home: {"connected": True, "channel": {"id": own}})
    monkeypatch.setattr(competitor_report, "ai_guide", lambda report: {
        "summary": f"{report['channel']['uploads']}편 분석", "at": NOW.isoformat(), "data_at": report["channel"]["at"], "tests": [],
    })

    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        first = client.post("/api/competitors", json={"channel": "@first"}).json()
        second = client.post("/api/competitors", json={"channel": "@second"}).json()
        assert first["selected_channel_id"] == CHANNEL and second["selected_channel_id"] == other
        assert {row["id"] for row in second["channels"]} == {CHANNEL, other}
        assert len(first["channels"][0]["videos"]) == 1  # monitoring feed keeps the latest upload page

        state = competitors.load(tmp_path)
        state["channels"][CHANNEL]["views_history"]["2026-12-03"] = 1500
        competitors.save(tmp_path, state)
        report = client.post(f"/api/competitors/{CHANNEL}/analysis", json={}).json()
        channel = report["channel"]
        assert (channel["start"], channel["end"]) == ("2026-11-05", "2026-12-04")
        assert (channel["uploads"], channel["short"], channel["lives"], channel["views_median"]) == (2, 1, 1, 750)
        assert channel["live_schedule"][0]["live_start"] == live_start
        assert {"date": "2026-12-03", "count": 2} in channel["upload_days"]  # KST day
        assert [row["views"] for row in channel["view_history"]] == [1500, 1800]
        assert report["own"]["short_views_median"] == 450
        assert report["comments"]["checked_videos"] == 3
        assert "댓글 작성자" not in str(report["comments"])
        assert report["experiments"]
        assert any(resource == "playlistItems" and params.get("pageToken") == "next" for resource, params in calls)
        assert client.get(f"/api/competitors/{other}/analysis").json()["channel"]["uploads"] == 1

        assert client.post(f"/api/competitors/{CHANNEL}/guide", json={}).status_code == 202
        for _ in range(25):
            guide = client.get(f"/api/competitors/{CHANNEL}/analysis").json()["guide"]
            if guide:
                break
            sleep(.01)
        assert guide["summary"] == "2편 분석"
