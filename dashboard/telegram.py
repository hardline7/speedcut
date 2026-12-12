"""One private Telegram controller per studio. Tokens never leave this module in HTTP responses."""
from pathlib import Path
import os
import re
import secrets
from threading import Lock
import time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from speedcut import notify, vault

TOKEN = re.compile(r"[0-9]{5,16}:[A-Za-z0-9_-]{24,128}")


def install(app, home: Path):
    pending = {}
    lock = Lock()

    def authorize(request):
        user = request.state.user or ""
        if user != notify.owner():
            raise HTTPException(403, "스튜디오를 처음 설정한 계정에서만 봇을 관리할 수 있습니다.")
        return user

    def result(**data):
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    def available(config):
        return not config and bool(notify.legacy_token())

    @app.get("/api/telegram")
    def status(request: Request):
        authorize(request)
        config = notify.configuration(home)
        return result(connected=bool(config.get("chat")), username=config.get("username"),
                      saved=available(config), daily=bool(config.get("daily")),
                      disabled=os.getenv("SPEEDCUT_NOTIFY") == "0")

    @app.post("/api/telegram/link")
    def link(request: Request, body: dict):
        user = authorize(request)
        if os.getenv("SPEEDCUT_NOTIFY") == "0":
            raise HTTPException(409, "서버 설정에서 텔레그램 사용을 꺼 두었습니다.")
        config = notify.configuration(home)
        if config.get("chat"):
            raise HTTPException(409, "기존 연결을 먼저 해제하세요.")
        token = str(body.get("token") or "").strip()
        if not token and available(config):
            token = notify.legacy_token()
        if not TOKEN.fullmatch(token or ""):
            raise HTTPException(422, "BotFather에서 받은 봇 토큰을 확인하세요.")
        me = notify.request_bot(token, "getMe")
        if not me or not me.get("is_bot") or not re.fullmatch(r"[A-Za-z0-9_]+", me.get("username", "")):
            raise HTTPException(422, "봇을 확인할 수 없습니다. 토큰과 인터넷 연결을 확인하세요.")
        webhook = notify.request_bot(token, "getWebhookInfo")
        if webhook is None or webhook.get("url"):
            raise HTTPException(409, "다른 서비스에 연결되지 않은 SpeedCut 전용 봇을 사용하세요.")
        code = secrets.token_urlsafe(24)
        with lock:
            if notify.configuration(home).get("chat"):
                raise HTTPException(409, "이미 연결됐습니다.")
            pending.clear()
            pending.update(token=token, username=me["username"], code=code, until=time.monotonic() + 300,
                           owner=user, daily=body.get("daily") is True)
        return result(link=f"https://t.me/{me['username']}?start={code}", code=code)

    @app.post("/api/telegram/confirm")
    def confirm(request: Request, body: dict):
        user = authorize(request)
        with lock:
            if not pending or pending["until"] <= time.monotonic():
                pending.clear()
                raise HTTPException(410, "연결 시간이 지났습니다. 새 링크를 만드세요.")
            if user != pending["owner"] or body.get("code") != pending["code"]:
                raise HTTPException(409, "마지막으로 만든 연결 링크를 사용하세요.")
            updates = notify.request_bot(pending["token"], "getUpdates",
                                         {"offset": "-50", "timeout": "0", "allowed_updates": '["message","callback_query"]'})
            if updates is None:
                raise HTTPException(409, "봇의 응답을 확인할 수 없습니다. 다른 곳에서 사용 중인지 확인하세요.")
            for update in updates:
                msg = update.get("message") or {}
                sender = msg.get("from") or {}
                chat = msg.get("chat") or {}
                if (chat.get("type") != "private" or sender.get("is_bot") or not sender.get("id")
                        or sender["id"] != chat.get("id") or msg.get("text") != "/start " + pending["code"]):
                    continue
                data = {key: pending[key] for key in ("owner", "token", "username", "daily")}
                # Skip all activity before the handshake, including queued commands from the previous chat.
                data.update(chat=str(chat["id"]), offset=updates[-1]["update_id"] + 1, session=secrets.token_hex(8))
                notify.configure(home, data)
                pending.clear()
                return result(connected=True)
        return result(connected=False)

    @app.post("/api/telegram/disconnect")
    def disconnect(request: Request):
        authorize(request)
        with lock:
            pending.clear()
            notify.configure(home, {"disabled": True})
            if vault.enabled():
                for key in ("telegram_token", "telegram_channel"):
                    vault.put(key, None)
        return result(connected=False)

    @app.post("/api/telegram/test")
    def test(request: Request):
        authorize(request)
        if not notify.send("✅ SpeedCut 1:1 연결 확인\n\n" + notify.HELP):
            raise HTTPException(409, "메시지를 보내지 못했습니다. 연결된 봇과 차단 여부를 확인하세요.")
        return result(sent=True)
