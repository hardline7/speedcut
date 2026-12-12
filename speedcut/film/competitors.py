"""Public YouTube video statistics for the planning page."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from statistics import median
from urllib.parse import unquote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from speedcut.film import youtube
from speedcut.project import ProjectError, atomic_text, json_text

CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
DURATION = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")
MAX_CHANNELS = 20
MAX_SHORT_SECONDS = 180
HISTORY_DAYS = 30
MIN_PEERS = 3
MAX_UPLOAD_PAGES = 20
SEOUL = ZoneInfo("Asia/Seoul")


def _path(home: Path) -> Path:
    return home / "ideas" / "competitors.json"


def load(home: Path) -> dict:
    try:
        return json.loads(_path(home).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"channels": {}, "last_attempt": None}


def save(home: Path, state: dict) -> None:
    path = _path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, json_text(state))


def _page(resource: str, home: Path, **params) -> dict:
    _, payload = youtube._api("GET", f"{youtube.API}/{resource}?{urlencode(params)}", home=home, timeout=12)
    return payload


def _get(resource: str, home: Path, **params) -> list[dict]:
    return _page(resource, home, **params).get("items", [])


def _locator(value: str) -> dict:
    value = value.strip()
    if value.startswith("https://") or value.startswith("http://"):
        try:
            url = urlsplit(value)
            parts = unquote(url.path).strip("/").split("/")
            if url.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
                if parts[0] == "channel" and len(parts) >= 2:
                    value = parts[1]
                elif parts[0].startswith("@"):
                    value = parts[0]
                elif parts[0] == "user" and len(parts) >= 2 and parts[1]:
                    return {"forUsername": parts[1]}
        except ValueError:
            pass
    if CHANNEL_ID.fullmatch(value):
        return {"id": value}
    if re.fullmatch(r"@[\w.-]{1,100}", value):
        return {"forHandle": value}
    raise ProjectError("YouTube 채널 주소, @핸들 또는 채널 ID를 입력해 주세요.")


def resolve(home: Path, value: str) -> dict:
    rows = _get("channels", home, part="snippet,contentDetails", **_locator(value))
    if not rows:
        raise ProjectError("해당 YouTube 채널을 찾지 못했습니다.")
    row = rows[0]
    return {"id": row["id"], "title": row["snippet"]["title"],
            "playlist": row["contentDetails"]["relatedPlaylists"]["uploads"], "samples": {}}


def window_start(now: datetime) -> datetime:
    day = now.astimezone(SEOUL).date() - timedelta(days=HISTORY_DAYS - 1)
    return datetime.combine(day, time.min, tzinfo=SEOUL)


def _public_video(row: dict) -> dict | None:
    snippet = row["snippet"]
    live = row.get("liveStreamingDetails") or {}
    if row["status"]["privacyStatus"] != "public" or (snippet.get("liveBroadcastContent") in {"upcoming", "live"} and not live.get("actualStartTime")):
        return None
    duration = DURATION.fullmatch(row["contentDetails"]["duration"])
    hours, minutes, seconds = (int(part or 0) for part in duration.groups()) if duration else (0, 0, 0)
    stats = row.get("statistics") or {}
    return {"id": row["id"], "title": snippet["title"], "published_at": snippet["publishedAt"],
            "seconds": hours * 3600 + minutes * 60 + seconds,
            "live_start": live.get("actualStartTime"), "live_end": live.get("actualEndTime"),
            **{name: int(stats[key]) for name, key in (("views", "viewCount"), ("likes", "likeCount"),
                                                       ("comments", "commentCount")) if key in stats}}


def _recent(home: Path, channel: dict, start: datetime) -> tuple[list[dict], list[dict], bool]:
    cards, recent, seen = [], [], set()
    params = {"part": "contentDetails,snippet", "maxResults": 50, "playlistId": channel["playlist"]}
    for page_number in range(MAX_UPLOAD_PAGES):
        page = _page("playlistItems", home, **params)
        uploads = page.get("items", [])
        ids = [row["contentDetails"]["videoId"] for row in uploads]
        fresh_ids = list(dict.fromkeys(vid for vid in ids if vid not in seen))
        seen.update(fresh_ids)
        rows = _get("videos", home, part="snippet,contentDetails,statistics,status,liveStreamingDetails", id=",".join(fresh_ids)) if fresh_ids else []
        for row in rows:
            video = _public_video(row)
            if video is None:
                continue
            if page_number == 0 and not video["live_start"] and 0 < video["seconds"] <= MAX_SHORT_SECONDS and "views" in video:
                cards.append(video)
            if datetime.fromisoformat(video["live_start"] or video["published_at"]) >= start:
                recent.append(video)
        token = page.get("nextPageToken")
        oldest = uploads[-1] if uploads else {}
        inserted = (oldest.get("snippet") or {}).get("publishedAt")
        if not token or (inserted and datetime.fromisoformat(inserted) < start):
            return cards, recent, False
        params["pageToken"] = token
    return cards, recent, True


def _now() -> datetime:
    return datetime.now(timezone.utc)


def collect(home: Path, channel: dict) -> None:
    now = _now()
    start = window_start(now)
    cards, recent, limited = _recent(home, channel, start)
    try:
        stats = _get("channels", home, part="statistics", id=channel["id"])
        total = (stats[0].get("statistics") or {}).get("viewCount") if stats else None
    except ProjectError:
        total = None
    day = str(now.astimezone(SEOUL).date())
    history = {key: value for key, value in channel.get("views_history", {}).items() if key >= str(start.date())}
    if total is not None:
        history[day] = int(total)
    channel["views_history"] = history
    channel["samples"] = {
        day: sample for day, sample in channel["samples"].items()
        if day >= start.date().isoformat()
    }
    at = now.isoformat()
    channel["samples"][now.date().isoformat()] = {"at": at, "videos": sorted(cards, key=lambda row: row["published_at"], reverse=True)}
    channel["insights"] = {"at": at, "start": str(start.date()), "end": day, "partial": limited, "videos": recent}
    channel["updated_at"] = at
    channel.pop("error", None)


def refresh(home: Path, state: dict) -> None:
    for channel in state["channels"].values():
        try:
            collect(home, channel)
        except ProjectError as exc:
            channel["error"] = str(exc)
    if state["channels"]:
        refresh_own(home, state)
    state["last_attempt"] = _now().isoformat()
    save(home, state)


def _age_band(at: str, published: str) -> int:
    age_hours = (datetime.fromisoformat(at) - datetime.fromisoformat(published)).total_seconds() / 3600
    return int(max(0, age_hours) // 24)


def _rank(channel: dict) -> list[dict]:
    samples = sorted(channel["samples"].values(), key=lambda sample: sample["at"])
    if not samples:
        return []
    by_age = defaultdict(dict)
    for sample in samples:
        for video in sample["videos"]:
            band = _age_band(sample["at"], video["published_at"])
            by_age[band][video["id"]] = video["views"]

    latest = samples[-1]
    ranked = []
    for video in latest["videos"]:
        band = _age_band(latest["at"], video["published_at"])
        peers = [views for vid, views in by_age[band].items() if vid != video["id"]]
        baseline = median(peers) if len(peers) >= MIN_PEERS else None
        ranked.append({**video, "baseline": baseline, "peers": len(peers),
                       "ratio": round(video["views"] / baseline, 2) if baseline else None})
    return ranked


def view(home: Path, state: dict) -> dict:
    channels = []
    for channel in state["channels"].values():
        channels.append({key: channel[key] for key in ("id", "title", "updated_at", "error") if key in channel}
                        | {"videos": _rank(channel)})
    last = state["last_attempt"]
    due = not last or _now() - datetime.fromisoformat(last) >= timedelta(hours=24)
    return {"connected": youtube.status(home)["connected"], "channels": channels, "due": due}


def refresh_own(home: Path, state: dict, *, force: bool = False) -> None:
    linked = youtube.status(home).get("channel") or {}
    if not linked.get("id"):
        state.pop("own", None)
        return
    own = state.get("own") or {}
    if own.get("id") != linked["id"]:
        own = dict(linked)
    if not force and own.get("updated_at") and _now() - datetime.fromisoformat(own["updated_at"]) < timedelta(hours=12):
        return
    try:
        if "playlist" not in own:
            own = resolve(home, linked["id"])
        collect(home, own)
    except ProjectError as exc:
        own["error"] = str(exc)
    state["own"] = own
