"""텔레그램 알림과 승인.

- 설정: 엔진 폴더나 데이터 폴더(~/SPEEDCUT)의 .env에 telegram_token(봇 토큰), telegram_channel(채팅방 id).
  환경 변수 TELEGRAM_TOKEN / TELEGRAM_CHAT_ID도 됩니다. 토큰은 화면이나 기록에 남기지 않습니다.
- 알림: 기획(소재 찾기) 결과, 영상 생성 시작·확인 대기·완성(영상 첨부)·실패.
- 승인: 완성 알림에 "승인"으로 답하거나 [승인] 버튼을 누르면 YouTube에 공개로 올립니다(이미 올렸으면 공개로 바꿈).
- 매일 오전 9시(SPEEDCUT_DAILY_AT으로 변경)에 Grok 소재 찾기를 시작합니다. 대시보드가 켜져 있어야 합니다.
- 알림은 실패해도 영상 작업을 멈추지 않습니다.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from speedcut.project import ENGINE, atomic_text, json_text, speedcut_home

API = "https://api.telegram.org/bot{token}/{method}"
VIDEO_LIMIT = 45 * 1024 * 1024      # 봇 API 업로드 한도(50MB)보다 조금 작게
APPROVE = re.compile(r"^\s*(승인|공개|ㅇㅋ|오케이|ok|okay|yes|go|👍|✅)\b", re.I)
HOLD = re.compile(r"^\s*(보류|거절|no|nope|❌)\b", re.I)
_lock = threading.Lock()


# ---- 설정 ---------------------------------------------------------------------------

def _env_files() -> list[Path]:
    return [Path(ENGINE) / ".env", speedcut_home() / ".env"]


def _value(*names: str) -> str | None:
    from speedcut import vault

    if vault.enabled():   # 서버: DB에 암호화해 둔 telegram_token·telegram_channel
        for name in names:
            if name in vault.KNOWN and (value := vault.get(name)):
                return value.strip()
        return None
    for name in names:
        if os.environ.get(name):
            return os.environ[name].strip()
    wanted = {name.lower() for name in names}
    for path in _env_files():
        try:
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                key, _, value = line.partition("=")
                if key.strip().lower() in wanted and value.strip():
                    return value.strip().strip('"').strip("'")
        except OSError:
            continue
    return None


def settings() -> tuple[str, str] | None:
    """(봇 토큰, 채팅방 id). 테스트 중이거나 SPEEDCUT_NOTIFY=0이면 None."""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("SPEEDCUT_NOTIFY") == "0":
        return None
    token = _value("TELEGRAM_TOKEN", "telegram_token", "TELEGRAM_BOT_TOKEN")
    chat = _value("TELEGRAM_CHAT_ID", "telegram_channel", "telegram_chat_id")
    if not token or not chat:
        return None
    chat = re.sub(r"[^0-9A-Za-z_@-]", "", chat)   # 복사할 때 섞여 들어온 보이지 않는 글자 제거
    return (token, chat) if chat else None


def enabled() -> bool:
    return settings() is not None


def _state_file() -> Path:
    return speedcut_home() / "telegram.json"


def _state() -> dict:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _update_state(change) -> dict:
    with _lock:
        data = _state()
        change(data)
        _state_file().parent.mkdir(parents=True, exist_ok=True)
        atomic_text(_state_file(), json_text(data))
        return data


# ---- 보내기 -------------------------------------------------------------------------

def _call(method: str, fields: dict | None = None, *, files: dict | None = None, timeout: int = 60) -> dict | None:
    config = settings()
    if not config:
        return None
    url = API.format(token=config[0], method=method)
    try:
        if files:
            boundary = uuid.uuid4().hex
            body = bytearray()
            for key, value in (fields or {}).items():
                body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
            for key, (name, data, mime) in files.items():
                body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"; filename=\"{name}\"\r\n"
                         f"Content-Type: {mime}\r\n\r\n").encode() + data + b"\r\n"
            body += f"--{boundary}--\r\n".encode()
            request = Request(url, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        else:
            request = Request(url, data=urlencode(fields or {}).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read() or b"{}")
        return data.get("result") if data.get("ok") else None
    except (HTTPError, URLError, OSError, ValueError):
        return None


def _keyboard(project_id: str | None) -> str | None:
    if not project_id:
        return None
    return json.dumps({"inline_keyboard": [[{"text": "✅ 승인 · YouTube 공개", "callback_data": f"pub:{project_id}"[:64]},
                                            {"text": "⏸ 보류", "callback_data": f"hold:{project_id}"[:64]}]]})


def send(text: str, *, project_id: str | None = None, approve: bool = False, reply_to: int | None = None) -> int | None:
    """메시지를 보내고 message_id를 돌려줍니다. approve면 승인 버튼을 붙이고, 답장으로 승인할 수 있게 기억합니다."""
    config = settings()
    if not config:
        return None
    fields = {"chat_id": config[1], "text": text[:4000], "disable_web_page_preview": "true"}
    if reply_to:
        fields["reply_to_message_id"] = str(reply_to)
    if approve and (keyboard := _keyboard(project_id)):
        fields["reply_markup"] = keyboard
    result = _call("sendMessage", fields)
    message_id = (result or {}).get("message_id")
    if message_id and project_id:
        _remember(message_id, project_id)
    return message_id


def _video_for_telegram(video: Path) -> Path | None:
    if video.stat().st_size <= VIDEO_LIMIT:
        return video
    small = video.parent.parent / "work" / "telegram_preview.mp4"
    try:
        if not small.is_file() or small.stat().st_mtime < video.stat().st_mtime:
            small.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", "scale='if(gt(iw,ih),-2,720)':'if(gt(iw,ih),720,-2)'",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k",
                            "-movflags", "+faststart", str(small)], check=True, capture_output=True, timeout=600)
        return small if small.stat().st_size <= VIDEO_LIMIT else None
    except (OSError, subprocess.SubprocessError):
        return None


def send_video(video: Path, caption: str, *, project_id: str | None = None, approve: bool = False) -> int | None:
    config = settings()
    if not config:
        return None
    clip = _video_for_telegram(video) if video.is_file() else None
    if clip is None:
        return send(caption + "\n\n(영상이 커서 첨부하지 못했습니다. 대시보드에서 확인해 주세요.)", project_id=project_id, approve=approve)
    fields = {"chat_id": config[1], "caption": caption[:1000], "supports_streaming": "true"}
    if approve and (keyboard := _keyboard(project_id)):
        fields["reply_markup"] = keyboard
    result = _call("sendVideo", fields, files={"video": (f"{project_id or 'video'}.mp4", clip.read_bytes(), "video/mp4")}, timeout=300)
    message_id = (result or {}).get("message_id")
    if not message_id:
        return send(caption + "\n\n(영상 첨부에 실패했습니다.)", project_id=project_id, approve=approve)
    if project_id:
        _remember(message_id, project_id)
    return message_id


def _remember(message_id: int, project_id: str) -> None:
    def change(data):
        messages = data.setdefault("messages", {})
        messages[str(message_id)] = project_id
        for old in list(messages)[:-300]:   # 최근 300개만 기억
            messages.pop(old, None)
    _update_state(change)


def project_for(message_id: int) -> str | None:
    return _state().get("messages", {}).get(str(message_id))


# ---- 영상 생성 알림 ----------------------------------------------------------------

def _safe(action):
    try:
        action()
    except Exception:   # 알림 실패가 영상 작업을 멈추면 안 됩니다.
        pass


def film_started(project_id: str, title: str, *, revise: str | None = None) -> None:
    text = (f"✏️ 수정 시작 · {title}\n요청: {revise[:300]}" if revise else f"🎬 영상 생성 시작 · {title}")
    _safe(lambda: send(f"{text}\n({project_id})"))


def film_waiting(project_id: str, title: str, step: str) -> None:
    _safe(lambda: send(f"⏸ {title}\n{step} 확인을 기다립니다. 대시보드에서 확인해 주세요.\n({project_id})"))


def film_finished(project_id: str, title: str, video: Path, *, minutes: int | None = None, revise: bool = False) -> None:
    took = f" · {minutes}분 걸림" if minutes else ""
    caption = (f"✅ {'수정 완료' if revise else '영상 완성'} · {title}{took}\n\n"
               "이 메시지에 '승인'이라고 답하거나 아래 버튼을 누르면 YouTube에 공개로 올립니다.")
    _safe(lambda: send_video(video, caption, project_id=project_id, approve=True))


def film_failed(project_id: str, title: str, error: str) -> None:
    _safe(lambda: send(f"❌ 영상 생성 실패 · {title}\n{error[:500]}\n({project_id})"))


def ideas_found(label: str, data: dict) -> None:
    rows = data.get("items") or []
    lines = [f"{index}. {row.get('title', '')}" for index, row in enumerate(rows, 1)]
    _safe(lambda: send(f"💡 {label} 소재 {len(rows)}개를 찾았습니다\n\n" + "\n".join(lines) +
                       "\n\n대시보드 기획 페이지에서 골라 제작을 시작하세요."))


def ideas_failed(label: str, error: str) -> None:
    _safe(lambda: send(f"⚠️ {label} 소재 찾기 실패\n{error[:400]}"))


# ---- 봇: 답장 승인, 명령, 매일 소재 찾기 --------------------------------------------

def daily_due(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    hour, _, minute = (os.environ.get("SPEEDCUT_DAILY_AT") or "09:00").partition(":")
    at = now.replace(hour=int(hour), minute=int(minute or 0), second=0, microsecond=0)
    # 대시보드를 늦게 켜도 3시간 안이면 따라잡고, 그보다 늦으면 다음 날로 넘깁니다(밤에 갑자기 돌지 않게).
    return at <= now < at.replace(hour=min(23, at.hour + 3)) and _state().get("last_daily") != now.date().isoformat()


def mark_daily(now: datetime | None = None) -> None:
    day = (now or datetime.now()).date().isoformat()
    _update_state(lambda data: data.__setitem__("last_daily", day))


def analytics_due(now: datetime | None = None) -> bool:
    """자정 채널 분석: 0시 5분부터(애널리틱스 집계가 조금 늦게 들어옴), 그날 정오 전까지 한 번."""
    now = now or datetime.now()
    hour, _, minute = (os.environ.get("SPEEDCUT_ANALYTICS_AT") or "00:05").partition(":")
    at = now.replace(hour=int(hour), minute=int(minute or 0), second=0, microsecond=0)
    return at <= now < now.replace(hour=12, minute=0, second=0, microsecond=0) and _state().get("last_analytics") != now.date().isoformat()


def mark_analytics(now: datetime | None = None) -> None:
    day = (now or datetime.now()).date().isoformat()
    _update_state(lambda data: data.__setitem__("last_analytics", day))


def handle(update: dict, actions: dict) -> None:
    """텔레그램 업데이트 하나를 처리합니다. 설정한 채팅방에서 온 것만 받습니다.
    actions: publish(project_id) -> str, status() -> str, discover() -> str"""
    config = settings()
    if not config:
        return
    chat = config[1]
    if "callback_query" in update:
        query = update["callback_query"]
        message = query.get("message") or {}
        if str((message.get("chat") or {}).get("id")) != chat:
            return
        kind, _, project_id = str(query.get("data") or "").partition(":")
        if kind == "pub" and project_id:
            _call("answerCallbackQuery", {"callback_query_id": query["id"], "text": "YouTube 공개 처리를 시작합니다"})
            send(actions["publish"](project_id), reply_to=message.get("message_id"))
        elif kind == "hold":
            _call("answerCallbackQuery", {"callback_query_id": query["id"], "text": "보류했습니다"})
        return
    message = update.get("message") or update.get("channel_post") or {}
    if str((message.get("chat") or {}).get("id")) != chat:
        return
    text = str(message.get("text") or "").strip()
    replied = (message.get("reply_to_message") or {}).get("message_id")
    if replied and (project_id := project_for(replied)):
        if APPROVE.match(text):
            send(actions["publish"](project_id), reply_to=message.get("message_id"))
        elif HOLD.match(text):
            send("⏸ 보류했습니다. 공개하려면 다시 '승인'이라고 답해 주세요.", reply_to=message.get("message_id"))
        return
    command = text.split("@")[0].lower()
    if command in ("/status", "/상태"):
        send(actions["status"](), reply_to=message.get("message_id"))
    elif command in ("/find", "/찾기"):
        send(actions["discover"](), reply_to=message.get("message_id"))
    elif command in ("/help", "/start"):
        send("SpeedCut 봇\n- 완성 알림에 '승인'으로 답하면 YouTube 공개\n- /status 진행 상황\n- /find 지금 소재 찾기\n"
             f"- 매일 {os.environ.get('SPEEDCUT_DAILY_AT') or '09:00'}에 자동으로 소재를 찾습니다", reply_to=message.get("message_id"))


def run_bot(actions: dict, stop: threading.Event) -> None:
    """대시보드 안에서 도는 봇 루프: 텔레그램 업데이트를 받고, 매일 정해진 시각에 소재 찾기를 시작합니다."""
    offset = _state().get("offset")
    while not stop.is_set():
        try:
            if daily_due():
                mark_daily()
                _safe(lambda: send(actions["daily"]()))
            if "analytics" in actions and analytics_due():
                mark_analytics()
                _safe(actions["analytics"])
            fields = {"timeout": "25", "allowed_updates": json.dumps(["message", "channel_post", "callback_query"])}
            if offset:
                fields["offset"] = str(offset)
            updates = _call("getUpdates", fields, timeout=40) or []
            for update in updates:
                offset = update["update_id"] + 1
                _safe(lambda: handle(update, actions))
            if updates:
                _update_state(lambda data: data.__setitem__("offset", offset))
            else:
                stop.wait(1)
        except Exception:
            stop.wait(10)
