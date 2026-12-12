"""설정에서 인증한 개인 채팅으로만 알림을 보내고 제작 명령을 받습니다."""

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
APPROVE = re.compile(r"(승인|공개)[.!]?")
HOLD = re.compile(r"(보류|거절)[.!]?")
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


def owner():
    """The studio has one shared project store and one YouTube channel."""
    from speedcut import db

    if not db.enabled():
        return ""
    with db.connect() as conn:
        row = conn.execute("SELECT name, disabled FROM users ORDER BY id LIMIT 1").fetchone()
    return row[0] if row and not row[1] else None


def configuration(home=None):
    from speedcut import vault

    if vault.enabled():
        return vault.get_json("telegram_private")
    try:
        data = json.loads(((home or speedcut_home()) / ".telegram-private.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def configure(home, data):
    from speedcut import vault

    if vault.enabled():
        vault.put_json("telegram_private", data)
    else:
        atomic_text(home / ".telegram-private.json", json_text(data))


def legacy_token():
    # A pre-existing group is never trusted as a command sender or notification target.
    return _value("TELEGRAM_TOKEN", "telegram_token", "TELEGRAM_BOT_TOKEN")


def settings() -> tuple[str, str] | None:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("SPEEDCUT_NOTIFY") == "0":
        return None
    data = configuration()
    chat = str(data.get("chat", ""))
    if data.get("token") and re.fullmatch(r"[1-9][0-9]*", chat) and data.get("owner") is not None and data["owner"] == owner():
        return data["token"], chat
    return None


def enabled() -> bool:
    return settings() is not None


def _state_file() -> Path:
    session = configuration().get("session", "")
    return speedcut_home() / (f"telegram-{session}.json" if re.fullmatch("[0-9a-f]{16}", session) else "telegram.json")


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
    if fields and "chat_id" in fields and str(fields["chat_id"]) != config[1]:
        return None
    return request_bot(config[0], method, fields, files=files, timeout=timeout)


def request_bot(token, method, fields=None, *, files=None, timeout=10):
    url = API.format(token=token, method=method)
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
    return json.dumps({"inline_keyboard": [[{"text": "✅ 승인 · YouTube 공개", "callback_data": "pub"},
                                            {"text": "⏸ 보류", "callback_data": "hold"}]]})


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
    if message_id and project_id and approve:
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
    if project_id and approve:
        _remember(message_id, project_id)
    return message_id


def _remember(message_id: int, project_id: str) -> None:
    def change(data):
        messages = data.setdefault("messages", {})
        messages[str(message_id)] = {"project": project_id, "version": _version(project_id), "at": time.time()}
        for old in list(messages)[:-300]:   # 최근 300개만 기억
            messages.pop(old, None)
    _update_state(change)


def _version(project_id):
    try:
        stat = (speedcut_home() / "projects" / project_id / "output" / "final.mp4").stat()
        return [stat.st_mtime_ns, stat.st_size]
    except OSError:
        return None


def project_for(message_id: int) -> str | None:
    row = _state().get("messages", {}).get(str(message_id))
    if (isinstance(row, dict) and row.get("version") and time.time() - row["at"] < 86400
            and row["version"] == _version(row["project"])):
        return row["project"]
    return None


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
    _safe(lambda: send(f"⏸ {title}\n{step} 확인을 기다립니다. 대시보드에서 검토한 뒤 /next {project_id}"))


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


HELP = """SpeedCut · 내 계정 전용
/short 우주에서 별이 보이는 이유
/long 10 달 탐사의 역사
/status 진행 상황
/projects 최근 프로젝트와 ID
/find 소재 찾기
/next ID 확인한 단계 진행
/stop ID 제작 중단
/resume ID 다시 시작
/upload ID 공개할 영상 확인

공개는 완성 알림 또는 확인 메시지의 버튼을 누르거나 해당 메시지에 ‘승인’이라고 답하세요."""


def handle(update: dict, actions: dict) -> None:
    config = settings()
    if not config:
        return
    query = update.get("callback_query") or {}
    message = query.get("message") if query else update.get("message")
    if not message:
        return
    sender = (query or message).get("from") or {}
    chat = message.get("chat") or {}
    if (chat.get("type") != "private" or sender.get("is_bot") or str(chat.get("id")) != config[1]
            or str(sender.get("id")) != config[1]):
        return
    mid = message.get("message_id")
    text = str(message.get("text") or "").strip()
    replied = (message.get("reply_to_message") or {}).get("message_id")
    if query or (replied and (APPROVE.fullmatch(text) or HOLD.fullmatch(text))):
        kind = query.get("data") if query else "pub" if APPROVE.fullmatch(text) else "hold"
        target = mid if query else replied
        project_id = project_for(target)
        if query:
            _call("answerCallbackQuery", {"callback_query_id": query["id"]})
        if not project_id or kind not in ("pub", "hold"):
            send("만료된 요청입니다. /upload 프로젝트ID로 다시 확인하세요.")
            return
        _update_state(lambda data: data.get("messages", {}).pop(str(target), None))
        if kind == "hold":
            send("보류했습니다. 공개하려면 /upload 프로젝트ID로 다시 확인하세요.")
        else:
            send(actions["publish"](project_id), reply_to=mid)
        return
    parts = text.split(maxsplit=1)
    if not parts:
        return
    command = parts[0].split("@")[0].lower().lstrip("/")
    arg = parts[1].strip() if len(parts) > 1 else ""
    command = {"상태": "status", "찾기": "find", "목록": "projects", "쇼츠": "short", "제작": "short",
               "롱폼": "long", "다음": "next", "중단": "stop", "재개": "resume", "업로드": "upload"}.get(command, command)
    if command in ("start", "help", "도움말"):
        send(HELP, reply_to=mid)
    elif command in ("status", "find", "projects"):
        send(actions["discover" if command == "find" else command](), reply_to=mid)
    elif command in ("short", "long", "next", "stop", "resume", "upload"):
        if not arg:
            send(HELP, reply_to=mid)
            return
        result, approval = actions["command"](command, arg)
        send(result, project_id=approval, approve=bool(approval), reply_to=mid)
    else:
        send("명령을 확인해 주세요. /help", reply_to=mid)


def run_bot(actions: dict, stop: threading.Event) -> None:
    """Keep exactly one long poller alive across connection changes."""
    from speedcut.ai_pc import ACTOR

    while not stop.is_set():
        try:
            config = settings()
            if not config:
                stop.wait(3)
                continue
            binding = configuration()
            actor = ACTOR.set(binding["owner"])
            try:
                if binding.get("daily") and daily_due():
                    mark_daily()
                    _safe(lambda: send(actions["daily"]()))
                if binding.get("daily") and "analytics" in actions and analytics_due():
                    mark_analytics()
                    _safe(actions["analytics"])
                offset = _state().get("offset", binding["offset"])
                fields = {"offset": str(offset), "timeout": "10",
                          "allowed_updates": json.dumps(["message", "callback_query"])}
                updates = request_bot(config[0], "getUpdates", fields, timeout=18)
                if updates is None:
                    stop.wait(6)
                    continue
                for update in updates:
                    if stop.is_set() or configuration().get("session") != binding["session"] or settings() != config:
                        break
                    if update["update_id"] < offset:
                        continue
                    # Claim before side effects so restarting can't replay a creation or upload.
                    offset = update["update_id"] + 1
                    _update_state(lambda data: data.__setitem__("offset", offset))
                    try:
                        handle(update, actions)
                    except Exception:
                        send("처리하지 못했습니다. 대시보드의 작업 기록을 확인하세요.")
            finally:
                ACTOR.reset(actor)
        except Exception:
            stop.wait(10)
