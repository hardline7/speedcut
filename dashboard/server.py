"""SpeedCut loopback dashboard, API and SSE server."""

import asyncio
import base64
from contextvars import copy_context
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Event, Lock, Thread, Timer
import time
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4
import webbrowser

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from PIL import Image
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from watchfiles import awatch

from dashboard import ai_connections, concat_local, data, notes, sharing, tts_api
from dashboard.jobs import Jobs
from speedcut import agents, ai_pc, auth, db, memory as user_memory, renderq, system
from speedcut.core import claude_status
from speedcut.core.state_manager import StateManager
from speedcut.edit import style as edit_style
from speedcut.film.footage import MAX_UPLOADS, ClipTrim
from speedcut.film import ideas, script_assistant, site_search
from speedcut.film import dub as dub_editor
from speedcut.film.options import WorkModel
from speedcut.film.pipeline import ScriptEdit, save_script, script_needs_staging, script_pending_path, stage_script
from speedcut.film.ranking import MAX_ITEMS as MAX_RANK_ITEMS, MIN_ITEMS as MIN_RANK_ITEMS, RankLabel, Setup as RankingSetup
from speedcut.gen.assets import AUDIO_TYPES, IMAGE_TYPES, VIDEO_TYPES, LIBRARY_CATEGORIES, library_root, resolve_asset
from speedcut.gen.gallery import DEMO as GALLERY_TEMPLATES, GALLERY
from speedcut.motion.renderer import PALETTES
from speedcut.project import BGM, CaptionStyle, FONTS, MotionTemplate, Profile, Project, ProjectError, Storyboard, atomic_text, data_hash, json_text, speedcut_home

STATIC = Path(__file__).resolve().parent / "static"
STUDIO_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
              "media-src 'self' blob: https://lemomo-ai.github.io/lemo-opuscar-films/; "
              "img-src 'self' data: {images}; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
WATCHED = {"project.json", "work/events.jsonl", "work/04_clean_cut.json", "work/04_05_cut_plan.json",
           "work/claude_status.json",
           "work/06_edit_timeline.json", "work/09_qa_report.json", "work/02_style_recommendations.json",
           "output/review_list.md", "raw/storyboard.json", "work/gen_beats.json"}
PRESETS = {
    "A": "앰버 스튜디오", "B": "테크 블루", "C": "테라코타", "D": "비비드 팝", "E": "모노 시네마",
    "F": "웜 골드",
}
UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")


class UploadedClip(ClipTrim):
    token: str = Field(pattern=r"^upload:[0-9a-f]{32}$")
    credit: str = Field(default="", max_length=180)
    rank_note: str = Field(default="", max_length=160)
    assigned_rank: int | None = Field(default=None, ge=1, le=MAX_RANK_ITEMS, strict=True)
    assigned_label: RankLabel = ""


class NewProject(WorkModel):
    dub: dub_editor.Inputs | None = None
    id: str = Field(pattern=data.PROJECT_ID.pattern)
    mode: Literal["longform", "shorts", "gen", "film"] = "longform"
    title: str = Field(default="", max_length=150)
    src: str | None = None
    face: str | None = None
    audio: str | None = None
    script: str | None = None
    narration_text: str = Field(default="", max_length=16000)
    hint: str | None = Field(default=None, max_length=500)
    model: Literal["large-v3", "small"] = "large-v3"
    topic: str | None = Field(default=None, max_length=500)
    link: str | None = Field(default=None, max_length=500)
    style: str = Field(default="auto", max_length=60)
    aspect: Literal["9:16", "16:9"] = "9:16"
    seconds: Annotated[int, Field(ge=20)] | Literal["auto"] = "auto"   # auto: 대본 AI가 자료 분량에 맞춰 정함
    voice: str = Field(default="auto", max_length=60)    # auto: 고른 음성 엔진의 기본 목소리
    engine: Literal["voicestudio", "elevenlabs"] = "voicestudio"
    autopilot: bool = True
    shorts_workflow: Literal["edit", "footage", "ranking"] = "edit"
    clips: list[UploadedClip] = Field(default_factory=list, max_length=MAX_RANK_ITEMS)
    ranking: RankingSetup | None = None
    find_clips: bool = False
    rights_confirmed: bool = False
    linked_dub: bool = False
    source_url: str | None = Field(default=None, max_length=500)
    channel_label: str = Field(default="", max_length=40)
    framing: Literal["center", "top", "bottom", "contain"] = "center"
    audio_mode: Literal["source", "music", "narration"] | None = None
    duration_mode: Literal["source", "edited"] | None = None
    manual_edit: bool = False


class YouTubeClipInput(BaseModel):
    url: str = Field(min_length=10, max_length=500)
    rights_confirmed: bool = False


class FilmRedo(BaseModel):
    step: Literal["film_research", "film_script", "film_voice"]
    request: str | None = Field(default=None, max_length=1000)
    voice: str | None = Field(default=None, max_length=60)


class FilmApprove(BaseModel):
    clip_ids: list[Annotated[str, Field(pattern=r"^[uc][0-9]{1,15}$")]] | None = Field(default=None, max_length=8)
    script_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class IdeaPick(BaseModel):
    category: str = Field(pattern=ideas.CATEGORY_KEY)
    id: str = Field(pattern=r"^[0-9a-f]{10}$")


class CompetitorPick(BaseModel):
    category: Literal["competitor"]
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    angle: str = Field(min_length=1, max_length=150)


class CompetitorChannel(BaseModel):
    channel: str = Field(min_length=1, max_length=500)


class IdeaSettings(WorkModel):
    autopilot: bool = True
    aspect: Literal["9:16", "16:9"] = "9:16"
    seconds: Annotated[int, Field(ge=20)] | Literal["auto"] = "auto"   # auto: AI가 아이템마다 판단
    voice: str | None = Field(default="auto", max_length=60)   # auto: 고른 엔진의 기본 목소리(ElevenLabs면 토막 뉴스는 Jisoo)
    engine: Literal["voicestudio", "elevenlabs"] = "voicestudio"
    style: str = Field(default="auto", max_length=60)


class IdeaBatch(BaseModel):
    items: list[IdeaPick | CompetitorPick] = Field(min_length=1, max_length=30)
    settings: IdeaSettings = IdeaSettings()


class YouTubeClient(BaseModel):
    json_text: str = Field(min_length=20, max_length=20000)


class VideoShare(BaseModel):
    enabled: bool


class YouTubeMeta(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=15)
    privacy: Literal["private", "unlisted", "public"] = "private"
    category: str = Field(default="27", pattern=r"^\d{1,3}$")


class FilmRevise(BaseModel):
    request: str = Field(default="", max_length=2000)
    audio_mode: Literal["source", "music", "narration"] | None = None
    source_range: Literal["selected", "full"] | None = None


class AudioToken(BaseModel):
    token: str = Field(pattern=r"^upload:[0-9a-f]{32}$")


class PlanStart(BaseModel):
    start: str = Field(default="search", max_length=40)


class TopicSettings(ideas.Catalog):
    first: Literal["search", "competitors"] | int | None = None
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class AgentSettings(BaseModel):
    writer: Literal["claude", "codex", "gemini", "grok"]
    auto: bool = False


class Feedback(BaseModel):
    utterance: str = Field(min_length=1, max_length=3000)
    timecode: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    source: Literal["rough", "final", "cuts", "source"] | None = None


class VoiceChoice(BaseModel):
    name: str = Field(pattern=data.VOICE_NAME.pattern)
    scene_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class StyleChoice(BaseModel):
    color_scheme: str | None = None
    thumbnail_accent: str | None = None
    subtitle_font: str | None = None


class ResetOptions(BaseModel):
    confirm: bool = False
    snapshot_memory: bool = False


class UpdateOptions(BaseModel):
    source: str = Field(min_length=1, max_length=1024)
    confirm: bool = False


class RollbackOptions(BaseModel):
    project: str | None = Field(default=None, pattern=data.PROJECT_ID.pattern)
    revision: int | None = Field(default=None, ge=1)
    engine_backup: str | None = Field(default=None, pattern=system.ARCHIVE.pattern)
    confirm: bool = False


class DiagnoseOptions(BaseModel):
    project: str | None = Field(default=None, pattern=data.PROJECT_ID.pattern)


class SelfTestOptions(BaseModel):
    full: bool = False


class MemoryDecision(BaseModel):
    action: Literal["accept", "replace", "exception", "reject"]
    condition: str | None = Field(default=None, pattern=r"^[\w-]{1,48}$")


class ShortsChoice(BaseModel):
    candidate: int = Field(ge=1, le=3, strict=True)


class TakeChoice(BaseModel):
    choice: str = Field(pattern=r"^(KEEP|T\d+_\d+)$")


class RenderOptions(BaseModel):
    fake_tts: bool = False
    model: Literal["large-v3", "small"] | None = None
    profile: Profile | None = None


class StudioSettings(BaseModel):
    profile: Profile | None = None
    caption_style: CaptionStyle | None = None
    bgm: BGM | None = None
    sfx: Literal["auto", "off"] | None = None
    scene_id: str | None = None
    template: MotionTemplate | None = None
    media_path: str | None = None


def create_app(home: Path | None = None) -> FastAPI:
    base = (home or speedcut_home()).resolve()
    base.mkdir(parents=True, exist_ok=True)
    projects_dir, memory = base / "projects", base / "user_memory"
    projects_dir.mkdir(exist_ok=True)
    jobs = Jobs(base)
    share_lock = Lock()
    publish_queue_lock = Lock()
    memory_lock = Lock()
    competitor_lock = Lock()
    idea_batch_lock = Lock()
    competitor_guides: set[str] = set()
    @asynccontextmanager
    async def lifespan(_app):
        stop = Event()
        jobs.recover_film_batch()
        for pending in projects_dir.glob("*/work/film_script_edit.json"):
            id_ = pending.parents[1].name
            if data.PROJECT_ID.fullmatch(id_) and not pending.parents[1].is_symlink():
                jobs.start(f"script-edit:{id_}", ["film", "apply-script", str(pending.parents[1])])
        Thread(target=watch_competitors, args=(stop,), daemon=True).start()
        Thread(target=notify.run_bot, name="telegram-bot", daemon=True, args=(bot_actions, stop)).start()
        if renderq.enabled():
            Thread(target=watch_workers, name="worker-watch", daemon=True, args=(stop,)).start()
        if renderq.enabled():
            Thread(target=tts_api.reap_expired, args=(stop,), daemon=True).start()
        try:
            yield
        finally:
            stop.set()
            jobs.film_shutdown.set()
            await asyncio.to_thread(studio.close)

    app = FastAPI(title="SpeedCut Studio", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.include_router(tts_api.router)
    app.include_router(ai_connections.router)
    from dashboard import telegram
    telegram.install(app, base)

    # 서버에 둘 때는 SPEEDCUT_ALLOWED_HOSTS(쉼표 구분)에 도메인·IP를 더합니다. DB(SPEEDCUT_DATABASE_URL)가 켜져 있으면
    # 로그인이 필요하고, 사용자·세션·잠금·감사 기록은 모두 DB에 둡니다(speedcut/auth.py).
    extra_hosts = [host.strip() for host in os.environ.get("SPEEDCUT_ALLOWED_HOSTS", "").split(",") if host.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *extra_hosts])
    login_required = db.enabled()
    trusted_proxies = {ip.strip() for ip in os.environ.get("SPEEDCUT_TRUSTED_PROXIES", "").split(",") if ip.strip()}
    secure_cookie = os.environ.get("SPEEDCUT_SECURE_COOKIE") == "1"
    COOKIE = "speedcut_session"

    def _ip(request: Request) -> str | None:
        peer = request.client.host if request.client else None
        if peer in trusted_proxies:   # HAProxy가 붙인 X-Forwarded-For의 마지막 값만 믿습니다
            forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
            if forwarded:
                return forwarded[-1][:64]
        return peer

    def _same_origin(request: Request) -> bool:
        if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            return False
        origin = request.headers.get("origin")
        if not origin:
            return True
        wanted = urlsplit(origin)
        # HTTPS를 앞단 프록시(HAProxy)가 풀어 주면 안쪽 요청은 http로 보이므로, 그때는 주소만 맞춥니다.
        scheme_ok = wanted.scheme == request.url.scheme or (bool(extra_hosts) and wanted.scheme == "https")
        return scheme_ok and wanted.netloc == request.url.netloc

    async def _who(request: Request) -> str | None:
        user = await asyncio.to_thread(auth.session_user, request.cookies.get(COOKIE))
        if user:
            return user
        header = request.headers.get("authorization", "")   # curl·스크립트용 Basic 인증(같은 잠금 규칙)
        if header.lower().startswith("basic "):
            try:
                name, _, secret = base64.b64decode(header[6:]).decode("utf-8").partition(":")
            except (ValueError, UnicodeDecodeError):
                return None
            if await asyncio.to_thread(auth.verify, name, secret, _ip(request)):
                return name.strip().lower()
        return None

    async def _login(request: Request) -> Response:
        if not _same_origin(request):
            return JSONResponse({"detail": "다른 사이트의 요청입니다."}, status_code=403)
        fields = parse_qs((await request.body())[:4096].decode("utf-8", "replace"))
        name, secret = (fields.get("user") or [""])[0], (fields.get("password") or [""])[0]
        ip = _ip(request)
        user_id = await asyncio.to_thread(auth.verify, name, secret, ip)
        if not user_id:
            await asyncio.sleep(1)
            locked = await asyncio.to_thread(auth.locked, name.strip().lower(), ip)
            message = (f"로그인 실패가 많아 {auth.LOCK_MINUTES}분 동안 잠겼습니다. 잠시 뒤 다시 시도해 주세요." if locked
                       else "아이디나 비밀번호가 맞지 않습니다.")
            return HTMLResponse(_login_page(message), status_code=200, headers={"Cache-Control": "no-store"})
        token = await asyncio.to_thread(auth.start_session, user_id, ip, request.headers.get("user-agent"))
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                            secure=secure_cookie or request.headers.get("x-forwarded-proto") == "https")
        return response

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path in concat_local.ROUTES:
            if request.method != "POST" or not login_required:
                return Response(status_code=404)
            return await call_next(request)
        if re.fullmatch(ai_connections.PREFIX + r"(?:pair|inspect|activate|poll|media|result/[0-9a-f]{32})",
                        request.url.path):
            if request.method != "POST" or not login_required:
                return Response(status_code=404)
            if not request.headers.get("authorization", "").lower().startswith("bearer "):
                return Response(status_code=401)
            return await call_next(request)
        if tts_api.PUBLIC_PATH.fullmatch(request.url.path):
            return await tts_api.authorize(request, call_next)
        if request.url.path in {"/mcp", "/mcp/media"}:
            return await call_next(request)
        user = None
        public_share = request.method in {"GET", "HEAD"} and sharing.PUBLIC_PATH.fullmatch(request.url.path)
        if login_required and not public_share:
            if request.url.path == "/login" and request.method == "POST":
                return await _login(request)
            if request.url.path.startswith("/api/worker/"):
                # PC 렌더 워커: 사용자 로그인 대신 DB에 해시로 저장한 워커 토큰(Bearer)으로만 들어옵니다.
                if not renderq.enabled():
                    return JSONResponse({"detail": "PC 렌더를 쓰지 않는 서버입니다."}, status_code=404)
                header = request.headers.get("authorization", "")
                worker = await asyncio.to_thread(renderq.worker_for, header[7:].strip()) if header.lower().startswith("bearer ") else None
                if not worker:
                    await asyncio.to_thread(auth.audit, "worker.denied", ip=_ip(request), detail={"path": request.url.path})
                    return JSONResponse({"detail": "워커 토큰이 필요합니다."}, status_code=401)
                request.state.worker = worker
                response = await call_next(request)
                response.headers.setdefault("X-Content-Type-Options", "nosniff")
                return response
            user = await _who(request)
            if request.url.path == "/logout":
                if user:
                    await asyncio.to_thread(auth.end_session, request.cookies.get(COOKIE))
                    await asyncio.to_thread(auth.audit, "logout", user=user, ip=_ip(request))
                response = RedirectResponse("/", status_code=303)
                response.delete_cookie(COOKIE)
                return response
            if not user:
                if request.url.path.startswith("/api/"):
                    return JSONResponse({"detail": "로그인이 필요합니다."}, status_code=401)
                # 로그인 화면은 200으로 줍니다(HAProxy 상태 확인이 GET /을 정상으로 봅니다).
                return HTMLResponse(_login_page(""), status_code=200, headers={"Cache-Control": "no-store"})
        if request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("origin")
            if origin:
                wanted = urlsplit(origin)
                # HTTPS를 앞단 프록시(HAProxy)가 풀어 주면 안쪽 요청은 http로 보이므로, 그때는 주소만 맞춥니다.
                scheme_ok = wanted.scheme == request.url.scheme or (extra_hosts and wanted.scheme == "https")
                if not scheme_ok or wanted.netloc != request.url.netloc:
                    return JSONResponse({"detail": "로컬 대시보드에서 요청을 실행해 주세요."}, status_code=403)
            if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
                return JSONResponse({"detail": "다른 사이트의 요청입니다."}, status_code=403)
            content_type = request.headers.get("content-type", "").split(";", 1)[0]
            accepted = "application/octet-stream" if request.url.path == "/api/uploads" else "application/json"
            if content_type != accepted:
                return JSONResponse({"detail": "요청 콘텐츠 형식을 확인해 주세요."}, status_code=415)
        request.state.user = user
        actor = ai_pc.ACTOR.set(user or "")
        try:
            response = await call_next(request)
        finally:
            ai_pc.ACTOR.reset(actor)
        if login_required and request.method not in {"GET", "HEAD"}:
            await asyncio.to_thread(auth.audit, f"{request.method} {request.url.path}", user=user, ip=_ip(request),
                                    detail={"status": response.status_code})
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", STUDIO_CSP.format(images="https://i.ytimg.com"))
        return response

    @app.exception_handler(ProjectError)
    async def project_error(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    def project(id_: str) -> Project:
        return data.project_at(base, id_)

    def catalog():
        payload = data.json_file(memory, memory / "voices.json", {})
        return payload if isinstance(payload, dict) else {}

    def requested_voices() -> list:
        found = data.json_file(memory, memory / "voice-requests.json", {})
        if isinstance(found, list):
            return found
        return found.get("requests", []) if isinstance(found, dict) else []

    def voice_exists(name: str) -> bool:
        return any(row.get("name") == name for row in catalog().get("voices", []))

    trash = projects_dir / ".trash"

    def archived_project(archive: str) -> tuple[str, Project]:
        id_, _, suffix = archive.rpartition("-")
        if (not data.PROJECT_ID.fullmatch(id_) or not re.fullmatch(r"[0-9a-f]{32}", suffix)
                or trash.is_symlink() or projects_dir.is_symlink()):
            raise HTTPException(404, "휴지통에서 프로젝트를 찾을 수 없습니다.")
        folder = trash / archive
        if folder.is_symlink() or not data.inside_file(folder, folder / "project.json"):
            raise HTTPException(404, "휴지통에서 프로젝트를 찾을 수 없습니다.")
        return id_, Project(folder)

    @app.get("/api/projects")
    def all_projects():
        rows = []
        for folder in projects_dir.iterdir():
            if folder.is_dir() and not folder.is_symlink() and data.PROJECT_ID.fullmatch(folder.name):
                try:
                    item = project(folder.name)
                    state = data.load_state(item)
                    rows.append({**data.summary(item, state), "poster": data.project_poster(item, state)})
                except FileNotFoundError:
                    continue
                except HTTPException as exc:
                    if exc.status_code not in {404, 422}:
                        raise
        return sorted(rows, key=lambda item: item["updated_at"], reverse=True)

    @app.get("/api/project-trash")
    def project_trash():
        if not trash.is_dir() or trash.is_symlink() or projects_dir.is_symlink():
            return []
        rows = []
        for folder in trash.iterdir():
            try:
                id_, item = archived_project(folder.name)
                row = data.summary(item)
                rows.append((folder.stat().st_ctime, {**row, "id": id_, "archive": folder.name}))
            except (FileNotFoundError, HTTPException):
                continue
        return [row for _, row in sorted(rows, key=lambda item: item[0], reverse=True)]

    @app.post("/api/project-trash/{archive}/restore")
    def restore_project(archive: str):
        with jobs.lock:
            id_, item = archived_project(archive)
            data.load_state(item)
            target = projects_dir / id_
            if (target.exists() or target.is_symlink()
                    or jobs.active.intersection({id_, f"upload-{id_}", f"openfilm-ai:{id_}"})):
                raise HTTPException(409, "같은 ID의 프로젝트가 이미 있습니다. 휴지통의 프로젝트는 보관됩니다.")
            try:
                (item.work / data.FILM_QUEUE_MARKER).unlink(missing_ok=True)
                item.root.rename(target)
            except FileNotFoundError as exc:
                raise HTTPException(404, "휴지통에서 프로젝트를 찾을 수 없습니다.") from exc
            except OSError as exc:
                raise HTTPException(409, "프로젝트를 복구할 수 없습니다. 프로젝트 폴더를 확인해 주세요.") from exc
        return {"restored": id_}

    @app.delete("/api/projects/{id}")
    def remove_project(id: str):
        with jobs.lock:
            item = project(id)
            if (jobs.active.intersection({id, f"upload-{id}", f"openfilm-ai:{id}", f"script-edit:{id}"})
                    or (renderq.enabled() and renderq.project_pending(id)) or data.is_running(item)):
                raise HTTPException(409, "이 프로젝트의 작업이 끝나거나 중단된 뒤 삭제해 주세요.")
            if trash.is_symlink():
                raise HTTPException(409, "프로젝트 보관 폴더를 확인해 주세요.")
            try:
                trash.mkdir(mode=0o700, exist_ok=True)
                item.root.rename(trash / f"{id}-{uuid4().hex}")
            except OSError as exc:
                raise HTTPException(409, "프로젝트를 삭제할 수 없습니다. 프로젝트 폴더를 확인해 주세요.") from exc
        return {"deleted": id}

    @app.get("/api/production")
    def production():
        """제작 화면 위 탭 줄: 만드는 중·확인 대기·멈춤·방금(3시간 안) 끝난 영상. 만드는 중이면 세부 단계 계산용 최근 기록을 붙입니다."""
        now = time.time()
        rows = []
        for folder in projects_dir.iterdir():
            if not (folder.is_dir() and data.PROJECT_ID.fullmatch(folder.name) and (folder / "project.json").is_file()) \
                    or folder.name.startswith("selftest-"):   # 자가 검사 프로젝트는 탭에 올리지 않습니다
                continue
            try:
                item = project(folder.name)
                row = data.summary(item)
            except HTTPException:
                continue
            age = now - (folder / "project.json").stat().st_mtime
            if row["status"] in ("RUNNING", "WAITING_HUMAN_REVIEW", "WAITING_CLAUDE") or \
                    (row["status"] in ("DONE", "BLOCKED") and age < 3 * 3600):
                recent = data.recent(item, 800) if row["status"] == "RUNNING" else []
                events = [event for event in recent if event.get("type") == "live_log"] if row["mode"] == "film" else []
                # 이번 실행이 시작된 시각(실행 시작 이벤트: step 없이 RUNNING) → 탭에 '제작 N분째'
                started = next((event.get("at") for event in reversed(recent) if event.get("type") == "step_progress"
                                and event.get("status") == "RUNNING" and not event.get("step")), None)
                rows.append({key: row[key] for key in ("id", "title", "mode", "status", "step", "updated_at")}
                            | {"events": events[-400:], "started_at": started, "presentation": row.get("presentation")})
        order = {"RUNNING": 0, "WAITING_HUMAN_REVIEW": 1, "WAITING_CLAUDE": 1, "BLOCKED": 2, "DONE": 3}
        return sorted(rows, key=lambda row: (order.get(row["status"], 4), row["updated_at"]))

    @app.get("/api/uploads/dub-space")
    def dub_space(size: int = Query(ge=0)):
        import shutil

        # Check the entire batch before transferring the first clip. Keep room for rendering.
        if size + 512 * 1024**2 > shutil.disk_usage(base).free:
            raise HTTPException(507, "저장 공간이 부족합니다. 영상 수를 줄이거나 SpeedCut이 설치된 디스크에 공간을 확보해 주세요.")
        return {"ok": True}

    @app.post("/api/uploads", status_code=201)
    async def upload(request: Request, filename: str):
        original = Path(filename).name
        suffix = Path(original).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
            raise HTTPException(422, "파일 확장자를 확인해 주세요.")
        token = uuid4().hex
        store = base / ".dashboard-uploads"
        if store.is_symlink():
            raise HTTPException(409, "업로드 경로를 확인해 주세요.")
        location = store / token
        location.mkdir(parents=True)
        target = location / f"input{suffix}"
        try:
            with target.open("xb") as file:
                async for piece in request.stream():
                    file.write(piece)
            if not target.stat().st_size:
                raise HTTPException(422, "빈 파일입니다.")
        except BaseException:
            target.unlink(missing_ok=True)
            location.rmdir()
            raise
        return {"token": f"upload:{token}", "filename": original}

    def source_arg(value: str) -> tuple[str, Path | None]:
        if not value.startswith("upload:"):
            selected = Path(value).expanduser()
            if not selected.is_absolute() or not selected.is_file():
                raise HTTPException(422, "입력 파일의 절대 경로를 확인해 주세요.")
            return str(selected.resolve()), None
        token = value.removeprefix("upload:")
        if not UPLOAD_ID.fullmatch(token):
            raise HTTPException(422, "업로드 토큰을 확인해 주세요.")
        upload_dir = base / ".dashboard-uploads" / token
        files = list(upload_dir.glob("input.*"))
        if (len(files) != 1 or upload_dir.is_symlink() or
                data.inside_file(base, files[0]) is None):
            raise HTTPException(404, "업로드 파일이 없어 다시 선택해야 합니다.")
        return str(files[0]), files[0]

    @app.get("/api/uploads/{token}/preview")
    def upload_preview(token: str):
        from speedcut.film.footage import VIDEO_EXTENSIONS

        path, _ = source_arg(f"upload:{token}")
        if Path(path).suffix.lower() not in VIDEO_EXTENSIONS:
            raise HTTPException(404, "영상 파일을 찾을 수 없습니다.")
        return FileResponse(path, headers={"Cache-Control": "no-store"})

    @app.post("/api/film/youtube-preview", status_code=202)
    def youtube_preview(body: YouTubeClipInput):
        from speedcut.film.footage import youtube_url

        if not body.rights_confirmed:
            raise HTTPException(422, "영상의 다운로드·편집·게시 권한을 확인해 주세요.")
        url = youtube_url(body.url)
        store = base / ".dashboard-uploads"
        if store.is_symlink():
            raise HTTPException(409, "업로드 경로를 확인해 주세요.")
        token = uuid4().hex
        location = store / token
        location.mkdir(parents=True)
        try:
            job = jobs.start(f"youtube-preview-{token}", ["film", "import-youtube", url, str(location)])
        except HTTPException:
            location.rmdir()
            raise
        return {**job, "token": token}

    @app.get("/api/uploads/{token}/youtube")
    def youtube_preview_info(token: str):
        path, _ = source_arg(f"upload:{token}")
        info = data.json_file(base, Path(path).with_name("youtube.json"), {})
        if not info:
            raise HTTPException(404, "YouTube 미리보기 정보를 찾을 수 없습니다.")
        return {**info, "token": f"upload:{token}", "preview": f"/api/uploads/{token}/preview"}

    @app.post("/api/projects", status_code=202)
    def new_project(body: NewProject):
        target = data.project_at(base, body.id, must_exist=False)
        if (target.root / "project.json").exists():
            raise HTTPException(409, "이미 같은 이름의 프로젝트가 있습니다.")
        if body.dub:
            if body.mode != "longform":
                raise HTTPException(422, "폴더 영상 더빙은 롱폼에서 사용해 주세요.")
            with target.locked():
                cleanup = dub_editor.initialize(target, body, source_arg)
            return jobs.start(body.id, ["film", "run", str(target.root)], uploads=cleanup)
        narration_text = body.narration_text.strip()
        if narration_text and not (body.mode == "shorts" and body.shorts_workflow == "footage"):
            raise HTTPException(422, "내 대본 입력은 실사 클립 쇼츠에서 사용해 주세요.")
        rank_mode = body.mode == "shorts" and body.shorts_workflow == "ranking"
        use_footage = body.mode == "shorts" and body.shorts_workflow in {"footage", "ranking"}
        if rank_mode:
            if not body.ranking or not MIN_RANK_ITEMS <= len(body.clips) <= MAX_RANK_ITEMS:
                raise HTTPException(422, f"순위 기준을 적고 영상 파일을 {MIN_RANK_ITEMS}~{MAX_RANK_ITEMS}개 추가해 주세요.")
            if body.linked_dub or body.source_url or any(not row.credit.strip() for row in body.clips):
                raise HTTPException(422, "순위 쇼츠에는 원본 파일을 사용하고 각 파일의 출처를 적어 주세요.")
            ranks = {row.assigned_rank for row in body.clips}
            if ranks != {None} and ranks != set(range(1, len(body.clips) + 1)):
                raise HTTPException(422, "1위부터 빈 순위나 중복 없이 영상을 추가해 주세요.")
        elif body.ranking or len(body.clips) > MAX_UPLOADS:
            raise HTTPException(422, f"실사 클립은 최대 {MAX_UPLOADS}개까지 추가할 수 있습니다.")
        if body.source_url and not (use_footage and body.linked_dub):
            raise HTTPException(422, "실사 클립의 원본 URL은 미리보기를 준비한 뒤 사용할 수 있습니다.")
        if body.mode == "film" or use_footage:
            from speedcut.film import lemo

            from speedcut.film import research

            link, topic, title = (body.link or "").strip(), (body.topic or "").strip(), (body.title or "").strip()
            if narration_text:
                first = narration_text.splitlines()[0].strip()
                topic = topic or (first if len(first) >= 2 else "내 대본")[:500]
                title = title or topic[:60]
            source_url = (body.source_url or "").strip()
            edit_reference = link if source_url else ""
            if not topic and not link and not source_url and not (use_footage and body.clips):
                raise HTTPException(422, "참고 링크나 주제 중 하나는 넣어 주세요.")
            if not use_footage:
                ready = lemo.check()
                if not ready["ok"]:
                    raise HTTPException(409, "애니메이션 제작 준비가 덜 됐습니다: " + "; ".join(ready["problems"]))
            from pydantic import ValidationError

            from speedcut.film import footage, pipeline

            clips = []
            cleanup = []
            imported_title = None
            if use_footage:
                if body.clips and not body.rights_confirmed:
                    raise HTTPException(422, "업로드한 클립의 편집·게시 권한을 확인해 주세요.")
                if not body.clips and not body.find_clips:
                    raise HTTPException(422, "파일을 추가하거나 관련 클립 검색을 켜 주세요.")
                if len({row.token for row in body.clips}) != len(body.clips):
                    raise HTTPException(422, "같은 파일을 중복 선택했습니다.")
                if body.linked_dub and (not (source_url or link) or len(body.clips) != 1):
                    raise HTTPException(422, "미리보기에서 원본 영상의 영역과 구간을 선택해 주세요.")
                for number, row in enumerate(body.clips, 1):
                    path, _ = source_arg(row.token)
                    source = Path(path)
                    clip = footage.input_clip(source, ClipTrim(**row.model_dump(
                        exclude={"token", "credit", "rank_note", "assigned_rank", "assigned_label"})), number)
                    if rank_mode:
                        clip.update(credit=" ".join(row.credit.split()), rank_note=" ".join(row.rank_note.split()))
                        if row.assigned_rank is not None:
                            clip["assigned_rank"] = row.assigned_rank
                        if row.assigned_label.strip():
                            clip["assigned_label"] = row.assigned_label
                    if body.linked_dub:
                        receipt = source.with_name("youtube.json")
                        info = data.json_file(base, receipt, {})
                        link = footage.youtube_url(source_url or link)
                        if info.get("url") != link:
                            raise HTTPException(422, "현재 링크의 영상을 다시 불러와 주세요.")
                        if clip["end"] - clip["start"] < 2:
                            raise HTTPException(422, "원본에서 2초 이상의 구간을 선택해 주세요.")
                        imported_title = info["name"]
                        clip.update(linked_source=True, source_url=link, name=imported_title, author=info.get("author"))
                        if "has_audio" not in info:
                            clip.pop("has_audio", None)  # 배포 전에 받아 둔 미리보기는 무음으로 저장됐습니다.
                        cleanup.append(receipt)
                    clips.append((source, clip))
                    cleanup.append(source)

            if rank_mode:
                topic = topic or body.ranking.criterion
                title = title or f"{topic[:40]} TOP {len(clips)}"
            elif link and not topic:
                found = imported_title or research.link_title(link)
                topic = found or "참고 영상의 핵심 내용"
                title = title or found or ""
            if source_url and not title:
                title = imported_title or ""
            if use_footage and clips and not topic:
                topic = clips[0][1]["name"]

            from speedcut.film import voice as narrator

            # 기획 화면과 같은 규칙: 목소리 auto는 고른 엔진의 기본, 길이 auto는 대본 AI가 정함
            voice = narrator.default_voice(body.engine) if body.voice == "auto" else body.voice
            auto_length = body.seconds == "auto"
            channel_label = ""
            duration_mode = body.duration_mode if use_footage else None
            audio_mode = "narration"
            if use_footage:
                if rank_mode or body.linked_dub or (narration_text and clips):
                    duration_mode = "source"
                elif duration_mode is None and clips:
                    duration_mode = "edited" if body.find_clips and body.audio_mode in {None, "narration"} else "source"
                audio_mode = "narration" if narration_text else body.audio_mode or ("source" if duration_mode == "source" else "narration")
            if use_footage:
                from speedcut.film import youtube

                linked_channel = youtube.status(base)
                channel = (linked_channel.get("channel") or {}) if linked_channel.get("connected") else {}
                channel_label = " ".join((channel.get("title") or body.channel_label).split())[:40]
            # 프로젝트 폴더를 여기서 바로 만들고 실행만 작업으로 넘깁니다. 화면이 바로 열어도 404가 나지 않습니다.
            try:
                with target.locked():
                    if (target.root / "project.json").exists():
                        raise HTTPException(409, "이미 같은 이름의 프로젝트가 있습니다.")
                    pipeline.initialize(target, pipeline.Brief(
                        narration_text=narration_text, title=title or body.id, topic=topic, link=link or None, edit_reference=edit_reference or None,
                        style="auto" if rank_mode or (use_footage and audio_mode != "narration") else body.style, aspect="9:16" if use_footage else body.aspect,
                        seconds=60 if auto_length else body.seconds, seconds_auto=auto_length,
                        voice=voice, autopilot=True if rank_mode else body.autopilot, agent=body.agent,
                        reasoning_effort=body.reasoning_effort,
                        presentation="footage" if use_footage else "animation",
                        channel_label=channel_label, audio_mode=audio_mode, duration_mode=duration_mode,
                        framing=body.framing if use_footage and not rank_mode else "center",
                        ranking=body.ranking if rank_mode else None,
                        manual_edit=rank_mode or (use_footage and body.manual_edit),
                        concat_editable=bool(renderq.enabled() and ((not use_footage) or duration_mode == "source")),
                        find_clips=use_footage and body.find_clips and duration_mode != "source"), clips)
            except ValidationError as exc:
                raise HTTPException(422, "입력값을 확인해 주세요: " + "; ".join(row["msg"] for row in exc.errors())[:300]) from exc
            return jobs.start(body.id, ["film", "run", str(target.root)], uploads=cleanup)
        if body.mode == "gen":
            command = ["gen", "init", str(target.root)]
            if body.title:
                command.append(f"--title={body.title}")
            return jobs.start(body.id, command)
        if not (body.src or body.face or body.audio):
            raise HTTPException(422, "화면, 얼굴 카메라 또는 음성 파일을 선택해 주세요.")
        command = ["edit", "init", str(target.root), "--model", body.model]
        uploads = []
        for name in ("src", "face", "audio", "script"):
            if value := getattr(body, name):
                source, uploads_path = source_arg(value)
                command.extend([f"--{name}", source])
                if uploads_path:
                    uploads.append(uploads_path)
        if body.title:
            command.extend(["--title", body.title])
        if body.hint:
            command.extend(["--hint", body.hint])
        if body.mode == "shorts":
            command.append("--vertical")
        return jobs.start(body.id, command, uploads=uploads)

    @app.get("/api/projects/{id}")
    def project_detail(id: str):
        return data.detail(project(id), base)

    @app.get("/api/jobs/{id}")
    def job_status(id: str):
        return jobs.get(id)

    agent_cache = {"at": 0.0, "rows": None}
    agent_usage_cache = {"at": 0.0, "rows": None}
    agent_usage_lock = Lock()

    def film_project(id_: str) -> Project:
        item = project(id_)
        if data.summary(item)["mode"] != "film":
            raise HTTPException(409, "애니메이션과 실사 클립 쇼츠에서 사용할 수 있습니다.")
        return item

    from dashboard import concat_delivery, concat_editor, timeline as timeline_routes

    studio = timeline_routes.install(app, film_project, jobs, source_arg, base, studio_project=project)
    delivery = concat_delivery.Delivery(base, project)
    delivery.install(app)
    concat_editor.install(app, project, jobs, delivery)
    concat_local.install(app, project, delivery)

    @app.get("/api/projects/{id}/film/clips/{clip_id}")
    def film_clip(id: str, clip_id: str):
        item = film_project(id)
        extra = data.load_state(item).model_extra
        rows = [*(extra.get("film_clips") or []), *(extra.get("film_script_clips") or [])]
        row = next((row for row in rows if row["id"] == clip_id), None)
        folder = item.root / "film" / "clips"
        path = data.inside_file(folder, folder / row["file"]) if row else None
        if path is None:
            raise HTTPException(404, "클립을 찾을 수 없습니다.")
        return FileResponse(path)

    @app.post("/api/projects/{id}/dub/render", status_code=202)
    def render_dub(id: str, body: dub_editor.Edit):
        item = film_project(id)
        if data.is_running(item):
            raise HTTPException(409, "이 프로젝트의 편집 작업이 진행 중입니다.")
        with item.locked():
            dub_editor.save_edit(item, body)
        return jobs.start(id, ["film", "run", str(item.root)])

    @app.post("/api/projects/{id}/film/approve", status_code=202)
    def film_approve(id: str, body: FilmApprove | None = None):
        item = film_project(id)
        summary = data.summary(item)
        if summary["status"] != "WAITING_HUMAN_REVIEW":
            raise HTTPException(409, "확인을 기다리는 단계가 없습니다.")
        command = ["film", "approve", str(item.root)]
        if body and body.clip_ids is not None:
            if summary["presentation"] != "footage" or summary["step"] != "film_research":
                raise HTTPException(409, "자료 조사 확인에서 클립을 선택할 수 있습니다.")
            command.append(f"--clips={','.join(body.clip_ids)}")
        if body and body.script_revision:
            if summary["step"] != "film_script":
                raise HTTPException(409, "대본 확인을 기다리는 단계가 아닙니다.")
            command.extend(["--script-revision", body.script_revision])
        return jobs.start(id, command)

    @app.post("/api/projects/{id}/film/script/proposal")
    def film_script_proposal(id: str, body: script_assistant.Request):
        return script_assistant.propose(film_project(id), body)

    @app.post("/api/projects/{id}/film/script")
    def film_script_save(id: str, body: ScriptEdit):
        item = film_project(id)
        state = data.load_state(item)
        if script_needs_staging(state) or data.is_running(item) or script_pending_path(item).is_file():
            stage_script(item, body)
            if script_pending_path(item).is_file():
                try:
                    jobs.start(f"script-edit:{id}", ["film", "apply-script", str(item.root)])
                except HTTPException as exc:
                    with jobs.lock:
                        if f"script-edit:{id}" not in jobs.active:
                            raise exc
        else:
            save_script(item, body)
        return data.step_detail(item, "film_script", f"/api/projects/{id}")

    @app.post("/api/projects/{id}/film/redo", status_code=202)
    def film_redo(id: str, body: FilmRedo):
        item = film_project(id)
        command = ["film", "redo", str(item.root), "--step", body.step]
        if (body.request or "").strip():
            command.extend(["--request", body.request.strip()])
        if body.voice:
            command.extend(["--voice", body.voice])
        return jobs.start(id, command)

    @app.post("/api/projects/{id}/film/revise", status_code=202)
    def film_revise(id: str, body: FilmRevise):
        item = film_project(id)
        request = body.request.strip()
        state = data.load_state(item)
        if state.model_extra.get("film_brief", {}).get("presentation") == "footage":
            if len(request) < 2 and not (body.audio_mode or body.source_range):
                raise HTTPException(422, "수정 요청을 적거나 오디오·길이 설정을 바꿔 주세요.")
            if body.source_range or body.audio_mode in {"source", "music"}:
                from speedcut.film import footage

                clips = state.model_extra.get("film_clips") or []
                if body.source_range == "full":
                    clips = [{**clip, "start": 0., "end": clip["duration"]} for clip in clips]
                footage.source_timeline(clips)
            command = ["film", "redo", str(item.root), "--step", "film_script"]
            if request:
                command.append(f"--request={request}")
            if body.audio_mode:
                command.extend(["--audio-mode", body.audio_mode])
            if body.source_range:
                command.extend(["--source-range", body.source_range])
            return jobs.start(id, command)
        if len(request) < 2 or body.audio_mode or body.source_range:
            raise HTTPException(422, "수정 요청을 두 글자 이상 적어 주세요.")
        return jobs.start(id, ["film", "revise", str(item.root), f"--request={request}"])

    @app.post("/api/film/transcribe")
    def film_transcribe(body: AudioToken):
        """녹음한 수정 요청을 이 컴퓨터에서 받아써 글로 돌려줍니다(소리는 밖으로 나가지 않음)."""
        from faster_whisper import WhisperModel

        from speedcut.project import LOCAL

        path, upload_path = source_arg(body.token)
        local = Path(os.environ.get("SPEEDCUT_MODELS", LOCAL / "models")) / "small"
        model = WhisperModel(str(local) if local.is_dir() else "small", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(path, language="ko", vad_filter=True)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        if upload_path:
            try:
                upload_path.unlink()
                upload_path.parent.rmdir()
            except OSError:
                pass
        if not text:
            raise HTTPException(422, "말소리를 알아듣지 못했습니다. 다시 녹음해 주세요.")
        return {"text": text}

    def plan_path():
        return base / "preferences" / f"plan-{data_hash(ai_pc.ACTOR.get())}.json"

    @app.put("/api/ideas/start")
    def plan_start(body: PlanStart):
        if body.start not in {"search", "competitors", *ideas.categories(base)}:
            raise HTTPException(422, "기획 첫 화면을 확인해 주세요.")
        path = plan_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_text(path, body.model_dump_json())
        return body

    skill_lock = Lock()

    @app.post("/api/ideas/search-skill")
    def install_search_skill():
        with skill_lock:
            try:
                site_search.install()
            except (OSError, subprocess.SubprocessError):
                raise HTTPException(503, "검색 스킬을 설치하지 못했습니다. 잠시 뒤 다시 시도하세요.")
        return {"installed": site_search.installed()}

    @app.get("/api/ideas")
    def idea_list():
        from speedcut.film import ideas

        with jobs.lock:
            active = set(jobs.active)
            generating = jobs.film_batch_id is not None
        config = ideas.catalog(base)
        labels = config.labels()
        lists = ideas.available(base, labels)
        try:
            start = PlanStart.model_validate(data.json_file(base, plan_path(), {})).start
        except ValueError:  # 삭제된 첫 화면을 저장한 계정은 카테고리 목록으로 엽니다.
            start = "search"
        if start not in {"search", "competitors", *labels}:
            start = "search"
        return {"search_skill": site_search.installed(), "social_api": bool(os.getenv("SCRAPECREATORS_API_KEY")),
                "categories": labels, "lists": lists, "start": start, "config": config.model_dump(),
                "revision": data_hash(config.model_dump()),
                "searching": [key for key in labels if f"ideas-{key}" in active or lists[key].get("draft")],
                "generating": generating}

    @app.put("/api/ideas/topics")
    def topic_settings(body: TopicSettings):
        with idea_batch_lock:
            old = ideas.catalog(base)
            if body.revision != data_hash(old.model_dump()):
                raise HTTPException(409, "다른 창에서 주제를 변경했습니다. 새로고침한 뒤 다시 저장하세요.")
            prior = {t.id: t for t in old.topics}
            ids, names = set(), set()
            for topic in body.topics:
                if topic.id is None:
                    topic.id = "topic-" + uuid4().hex[:12]
                elif topic.id not in prior or topic.id in ids:
                    raise HTTPException(422, "등록된 주제인지 확인하세요.")
                key = " ".join(topic.label.split()).casefold()
                if key in names:
                    raise HTTPException(422, "같은 이름의 주제가 있습니다.")
                ids.add(topic.id)
                names.add(key)
            changed = {k for k, old_topic in prior.items() if old_topic not in body.topics}
            if changed & set(ideas.searching(base)) or any(f"ideas-{k}" in jobs.active for k in changed):
                raise HTTPException(409, "검색 중인 주제는 검색이 끝나면 변경할 수 있습니다.")
            first = body.first
            if isinstance(first, int):
                if not 0 <= first < len(body.topics):
                    raise HTTPException(422, "기획 첫 화면을 확인해 주세요.")
                first = body.topics[first].id
            path = base / "ideas/topics.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_text(path, ideas.Catalog(model=body.model, topics=body.topics).model_dump_json())
            if first is not None:
                plan_path().parent.mkdir(parents=True, exist_ok=True)
                atomic_text(plan_path(), PlanStart(start=first).model_dump_json())
        return idea_list()

    @app.post("/api/ideas/{category}/discover", status_code=202)
    def idea_discover(category: str):
        with idea_batch_lock:
            if category not in ideas.categories(base):
                raise HTTPException(404, "저장된 주제를 찾을 수 없습니다.")
            if category in ideas.searching(base):
                raise HTTPException(409, "이 주제는 이미 찾는 중입니다.")
            return jobs.start(f"ideas-{category}", ["film", "ideas", category])

    @app.post("/api/ideas/generate", status_code=202)
    def idea_generate(body: IdeaBatch):
        from speedcut.film import ideas, lemo, pipeline

        ready = lemo.check()
        if not ready["ok"]:
            raise HTTPException(409, "애니메이션 제작 준비가 덜 됐습니다: " + "; ".join(ready["problems"]))
        chosen = []
        for pick in body.items:
            if isinstance(pick, CompetitorPick):
                angle = pick.angle.strip()
                if not angle:
                    raise HTTPException(422, "영상에서 다룰 관점을 입력해 주세요.")
                url = f"https://www.youtube.com/watch?v={pick.id}"
                chosen.append({"category": "competitor", "item": {"id": pick.id, "title": angle,
                    "format": "explainer", "summary": ["이 관점으로 독립적으로 자료를 조사해 설명합니다."],
                    "reference": {"url": url}, "sources": [url]}})
                continue
            chosen.append(pick)
        with idea_batch_lock:
            lists = ideas.available(base)
            resolved = []
            for pick in chosen:
                if isinstance(pick, dict):
                    resolved.append(pick)
                    continue
                if pick.category not in lists:
                    raise HTTPException(404, "삭제된 주제입니다. 목록을 확인하세요.")
                catalog = lists[pick.category]
                rows = [*catalog.get("items", []), *(catalog.get("draft") or {}).get("items", [])]
                item = next((row for row in rows if row["id"] == pick.id), None)
                if item is None:
                    raise HTTPException(404, "목록에 없는 아이템입니다. 다시 찾아 주세요.")
                resolved.append({"category": pick.category, "item": item})
            names = pipeline.create_batch(base, resolved, body.settings.model_dump())
            started = jobs.start_film_batch(names)
        return {**started, "projects": names}

    @app.get("/api/competitors")
    def competitor_list():
        from speedcut.film import competitors

        return competitors.view(base, competitors.load(base))

    @app.post("/api/competitors")
    def competitor_add(body: CompetitorChannel):
        from speedcut.film import competitors

        channel = competitors.resolve(base, body.channel)
        with competitor_lock:
            state = competitors.load(base)
            channels = state["channels"]
            if channel["id"] not in channels:
                if len(channels) >= competitors.MAX_CHANNELS:
                    raise HTTPException(409, "채널은 최대 20개까지 등록할 수 있습니다.")
                competitors.collect(base, channel)
                channels[channel["id"]] = channel
                competitors.save(base, state)
            return {**competitors.view(base, state), "selected_channel_id": channel["id"]}

    @app.delete("/api/competitors/{channel_id}")
    def competitor_remove(channel_id: str):
        from speedcut.film import competitors

        with competitor_lock:
            state = competitors.load(base)
            if state["channels"].pop(channel_id, None) is not None:
                competitors.save(base, state)
            return competitors.view(base, state)

    @app.post("/api/competitors/refresh")
    def competitor_refresh():
        from speedcut.film import competitors

        if not competitor_lock.acquire(blocking=False):
            raise HTTPException(409, "경쟁 채널을 갱신 중입니다.")
        try:
            state = competitors.load(base)
            if state["channels"]:
                competitors.refresh(base, state)
            return competitors.view(base, state)
        finally:
            competitor_lock.release()

    def competitor_detail(state: dict, channel_id: str) -> dict:
        from speedcut.film import competitor_report, youtube

        channel = state["channels"].get(channel_id)
        if not channel:
            raise HTTPException(404, "등록된 경쟁 채널을 찾지 못했습니다.")
        own_id = (youtube.status(base).get("channel") or {}).get("id")
        return competitor_report.view(state, channel, own_id, guide_pending=channel_id in competitor_guides)

    @app.get("/api/competitors/{channel_id}/analysis")
    def competitor_analysis(channel_id: str):
        from speedcut.film import competitors

        return competitor_detail(competitors.load(base), channel_id)

    @app.post("/api/competitors/{channel_id}/analysis")
    def competitor_analyze(channel_id: str, force: bool = False):
        from speedcut.film import competitor_report, competitors

        if not competitor_lock.acquire(blocking=False):
            raise HTTPException(409, "채널 데이터를 갱신 중입니다. 잠시 후 다시 시도해 주세요.")
        try:
            state = competitors.load(base)
            channel = state["channels"].get(channel_id)
            if not channel:
                raise HTTPException(404, "등록된 경쟁 채널을 찾지 못했습니다.")
            if force or "insights" not in channel:
                competitors.collect(base, channel)
            competitors.refresh_own(base, state, force=force)
            competitor_report.collect_comments(base, channel, force=force)
            competitors.save(base, state)
            return competitor_detail(state, channel_id)
        finally:
            competitor_lock.release()

    @app.post("/api/competitors/{channel_id}/guide", status_code=202)
    def write_competitor_guide(channel_id: str):
        from speedcut.film import competitor_report, competitors

        if not competitor_lock.acquire(blocking=False):
            raise HTTPException(409, "채널 데이터를 갱신 중입니다. 잠시 후 다시 시도해 주세요.")
        try:
            state = competitors.load(base)
            report = competitor_detail(state, channel_id)
            if not report["ready"]:
                raise HTTPException(409, "채널 데이터를 먼저 수집해 주세요.")
            if channel_id in competitor_guides:
                return {"pending": True}
            if len(competitor_guides) >= 2:
                raise HTTPException(409, "가이드 2개를 작성 중입니다. 완료 후 다시 시도해 주세요.")
            state["channels"][channel_id].pop("guide_error", None)
            competitors.save(base, state)
            competitor_guides.add(channel_id)
        finally:
            competitor_lock.release()

        def finish():
            result, error = None, None
            try:
                result = competitor_report.ai_guide(report)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("경쟁 채널 AI 가이드 작성 실패")
                result, error = None, "AI 가이드를 만들지 못했습니다. 다시 시도해 주세요."
            finally:
                with competitor_lock:
                    try:
                        latest = competitors.load(base)
                        channel = latest["channels"].get(channel_id)
                        if channel and channel.get("insights", {}).get("at") == report["channel"]["at"]:
                            if result:
                                channel["guide"] = result
                            if error:
                                channel["guide_error"] = error
                            competitors.save(base, latest)
                    finally:
                        competitor_guides.discard(channel_id)

        Thread(target=copy_context().run, args=(finish,), daemon=True, name="competitor-guide").start()
        return {"pending": True}

    def watch_competitors(stop: Event):
        from speedcut.film import competitors

        while not stop.wait(900):
            if not competitor_lock.acquire(blocking=False):
                continue
            try:
                state = competitors.load(base)
                if state["channels"]:
                    view = competitors.view(base, state)
                    if view["connected"] and view["due"]:
                        competitors.refresh(base, state)
            except (OSError, ValueError, ProjectError):
                import logging
                logging.getLogger(__name__).exception("경쟁 채널 자동 갱신 실패")
            finally:
                competitor_lock.release()

    # ---- 3 · 업로드 (YouTube) ----
    @app.get("/api/projects/{id}/share")
    def video_share(id: str):
        return JSONResponse(sharing.info(project(id)), headers=sharing.HEADERS)

    @app.post("/api/projects/{id}/share")
    def set_video_share(id: str, body: VideoShare):
        with share_lock:
            return JSONResponse(sharing.set_enabled(project(id), body.enabled), headers=sharing.HEADERS)

    @app.get("/share/{id}/{token}", include_in_schema=False)
    @app.head("/share/{id}/{token}", include_in_schema=False)
    def shared_page(id: str, token: str, request: Request):
        scheme = request.url.scheme
        if request.client and request.client.host in trusted_proxies and request.headers.get("x-forwarded-proto") == "https":
            scheme = "https"
        return sharing.view(base, id, token, origin=f"{scheme}://{request.url.netloc}")

    @app.get("/share/{id}/{token}/video", include_in_schema=False)
    @app.head("/share/{id}/{token}/video", include_in_schema=False)
    def shared_video(id: str, token: str):
        return sharing.view(base, id, token, asset="video")

    @app.get("/share/{id}/{token}/cover.jpg", include_in_schema=False)
    @app.head("/share/{id}/{token}/cover.jpg", include_in_schema=False)
    def shared_cover(id: str, token: str):
        with share_lock:
            return sharing.view(base, id, token, asset="cover")

    @app.get("/api/youtube")
    def youtube_status():
        from speedcut.film import youtube

        return youtube.status(base)

    @app.post("/api/youtube/client")
    def youtube_client(body: YouTubeClient):
        from speedcut.film import youtube

        youtube.save_client(body.json_text, base)
        return youtube.status(base)

    @app.get("/api/youtube/login", include_in_schema=False)
    def youtube_login(request: Request):
        from speedcut.film import youtube

        redirect = f"{request.url.scheme}://{request.url.netloc}/api/youtube/callback"
        return RedirectResponse(youtube.login_url(redirect, base), status_code=303)

    @app.get("/api/youtube/callback", include_in_schema=False)
    def youtube_callback(code: str = "", state: str = "", error: str = ""):
        from speedcut.film import youtube

        if error or not code:
            message = "YouTube 연결을 취소했습니다."
        else:
            try:
                channel = youtube.finish_login(code, state, base)
                message = f"YouTube 채널 '{channel['title']}'을(를) 연결했습니다."
            except ProjectError as exc:
                message = str(exc)
        from html import escape

        return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>SpeedCut</title>"
                            f"<meta http-equiv=refresh content='2;url=/upload'><p style='font:16px sans-serif;padding:40px'>"
                            f"{escape(message)}<br>잠시 뒤 업로드 페이지로 돌아갑니다.</p>")

    @app.post("/api/youtube/logout")
    def youtube_logout():
        from speedcut.film import youtube

        youtube.logout(base)
        return youtube.status(base)

    @app.get("/api/publish")
    def publish_list():
        from speedcut.film import youtube

        with jobs.lock:
            active = set(jobs.active)
        rows = []
        for folder in sorted(projects_dir.iterdir(), key=lambda path: path.stat().st_mtime, reverse=True):
            if not (folder / "project.json").is_file() or not (folder / "output" / "final.mp4").is_file():
                continue
            item = project(folder.name)
            summary = data.summary(item)
            if summary["mode"] != "film" or summary["status"] != "DONE":
                continue
            brief = data.json_file(item.root, item.root / "project.json", {}).get("film_brief") or {}
            state = youtube.upload_state(item, check_revision=True)
            if f"upload-{folder.name}" in active:
                state["status"] = "uploading"
            final = item.output / "final.mp4"
            draft = youtube.draft(item)
            if state.get("revision") and not state.get("revision_draft"):
                draft = {**draft, "privacy": "private"}
            meta = youtube.prepare_metadata(item, draft)
            names = {value: key for key, value in youtube.CATEGORY_NAMES.items()}
            video_url = f"/api/projects/{folder.name}/media/final"
            if revision := state.get("revision"):
                video_url += f"?v={revision}"
            rows.append({**summary, "aspect": brief.get("aspect"), "seconds": brief.get("seconds"),
                         "meta": meta, "upload": state, "seo": youtube.seo_preview(item, meta),
                         "category_name": names.get(meta.get("category"), ""),
                         "model": data.film_model(item, brief),
                         "made_at": datetime.fromtimestamp(final.stat().st_mtime, timezone.utc).isoformat(),
                         "cover": f"/api/projects/{folder.name}/media/cover",
                         "video": video_url})
        return {"youtube": youtube.status(base), "videos": rows}

    @app.get("/api/analytics")
    def analytics_view():
        from speedcut.film import analytics, youtube

        history = analytics.snapshots(base)
        latest = history[-1] if history else None
        with jobs.lock:
            running = "analytics" in jobs.active
        series = [{"date": row["date"], "views": row["channel"]["views"], "subscribers": row["channel"]["subscribers"]}
                  for row in history if row.get("channel")]
        return {"youtube": youtube.status(base), "latest": latest, "series": series, "reports": analytics.reports(base)[:30],
                "running": running}

    @app.post("/api/analytics/refresh", status_code=202)
    def analytics_refresh():
        return jobs.start("analytics", ["film", "analytics"])

    @app.get("/api/publish/stats")
    def publish_stats():
        """올린 영상들의 YouTube 조회수·좋아요·댓글 수(한 번에 50개까지, 할당량 1).""" 
        from speedcut.film import youtube

        if not youtube.status(base)["connected"]:
            return {}
        ids = {}
        for folder in projects_dir.iterdir():
            if (folder / "output" / "youtube.json").is_file():
                video_id = youtube.upload_state(project(folder.name)).get("video_id")
                if video_id:
                    ids[video_id] = folder.name
        result = {}
        keys = list(ids)
        for start in range(0, len(keys), 50):
            _, found = youtube._api("GET", f"{youtube.API}/videos?" + urlencode(
                {"part": "statistics", "id": ",".join(keys[start:start + 50])}), home=base)
            for row in found.get("items") or []:
                stats = row.get("statistics") or {}
                result[ids[row["id"]]] = {key: int(stats.get(name) or 0) for key, name in
                                          (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount"))}
        return result

    @app.post("/api/projects/{id}/youtube/rewrite")
    def youtube_rewrite(id: str):
        """AI가 제목과 설명, 태그, 챕터 초안을 다시 제안합니다."""
        from speedcut.film import youtube, youtube_copy

        item = project(id)
        old = youtube.draft(item)
        youtube_copy.write(item, log=lambda message: None)
        fresh = youtube.draft(item, fresh=True)
        return {**fresh, "privacy": old["privacy"], "seo": youtube.seo_preview(item, fresh)}

    @app.post("/api/projects/{id}/youtube/draft")
    def youtube_draft(id: str, body: YouTubeMeta):
        from speedcut.film import youtube

        item = project(id)
        with publish_queue_lock:
            with jobs.lock:
                if f"upload-{id}" in jobs.active:
                    raise HTTPException(409, "YouTube 처리 중입니다.")
            revision = youtube.upload_state(item, check_revision=True).get("revision")
            return youtube.save_draft(item, body.model_dump(), revision=revision)

    @app.post("/api/projects/{id}/youtube/update")
    def youtube_update(id: str, body: YouTubeMeta):
        from speedcut.film import youtube

        item = project(id)
        with jobs.lock:
            if f"upload-{id}" in jobs.active:
                raise HTTPException(409, "YouTube 처리 중입니다.")
        result = youtube.update(item, home=base, meta=body.model_dump())
        meta = youtube.draft(item)
        return {**result, "meta": meta, "seo": youtube.seo_preview(item, meta)}

    @app.post("/api/projects/{id}/youtube/upload", status_code=202)
    def youtube_upload(id: str, body: YouTubeMeta,
                       revision: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None):
        from speedcut.film import youtube

        item = project(id)
        if not youtube.status(base)["connected"]:
            raise HTTPException(409, "YouTube 채널을 먼저 연결해 주세요.")
        if not (item.output / "final.mp4").is_file():
            raise HTTPException(409, "완성 영상이 없습니다.")
        with publish_queue_lock:
            with jobs.lock:
                if f"upload-{id}" in jobs.active:
                    raise HTTPException(409, "이미 올리는 중입니다.")
            ready = youtube.upload_state(item, check_revision=True).get("revision")
            if ready != revision:
                raise HTTPException(409, "업로드할 영상 버전이 바뀌었습니다. 목록을 새로고침해 주세요.")
            youtube.save_draft(item, body.model_dump(), revision=revision)
            command = ["film", "upload", str(item.root)]
            if revision:
                command.extend(["--revision", revision])
            return jobs.start(f"upload-{id}", command)

    @app.get("/api/film/styles")
    def film_styles():
        from speedcut.film import elevenlabs, illustration, lemo, voice

        engines = voice.engines()
        name = engines["elevenlabs"]["provider"]
        tts = {"provider": name}
        if name == "elevenlabs":
            try:
                tts.update(elevenlabs.usage())
            except ProjectError:
                pass
        engines["elevenlabs"]["tts"] = tts
        # 기본 엔진은 Voice Studio. 목록이 비면(PC 워커·Voice Studio가 아직 안 알려 줌) ElevenLabs로 시작합니다.
        engine = "voicestudio" if engines["voicestudio"]["catalog"] else "elevenlabs"
        rows = engines["voicestudio"]["catalog"] + engines["elevenlabs"]["catalog"]
        styles = lemo.styles()
        return {"styles": styles, "illustrationStyles": styles or illustration.catalog(),
                "voices": {row["id"]: f"{row['name']} (Voice Studio)" if row["id"].startswith("vs:")
                                              else voice.label(row["id"]) for row in rows},
                "catalog": engines[engine]["catalog"], "default_voice": engines[engine]["default_voice"],
                "engine": engine, "engines": engines, "tts": tts, "ready": lemo.check()}

    # 제작 옵션(기획 화면·새로 만들기 창 공통): 기본값과 마지막으로 고른 값
    @app.get("/api/film/options")
    def film_options():
        from speedcut.film import options, ranking

        return {"defaults": options.DEFAULTS, "options": options.load(base), "seconds": list(options.SECONDS),
                "effortLevels": options.reasoning.LEVELS, "rankLayout": ranking.OVERLAY,
                "rankCounts": {"min": ranking.MIN_ITEMS, "default": ranking.DEFAULT_ITEMS, "max": ranking.MAX_ITEMS}}

    @app.put("/api/film/options")
    async def film_options_save(request: Request):
        from speedcut.film import options

        body = await request.json()
        return {"options": await asyncio.to_thread(options.save, base, body)}

    @app.get("/api/film/voices/{name}/sample")
    def film_voice_sample(name: str):
        from speedcut.film import voice

        if not voice.known(name):
            raise HTTPException(404)
        found = voice.sample(name, base / "cache" / "voice-samples")
        return FileResponse(found, media_type="audio/wav" if found.suffix == ".wav" else "audio/mpeg",
                            headers={"Cache-Control": "private, max-age=3600"})

    # ---- PC 렌더 워커 API (Bearer 워커 토큰, 위 guard에서 확인) ----------------------------
    @app.get("/api/render-pc/status")
    def render_pc_status(response: Response):
        result = renderq.connection_status()
        response.headers["Cache-Control"] = "no-store"
        return result

    @app.get("/api/worker/next")
    async def worker_next(request: Request, wait: int = 25, effort_supported: bool = False,
                          concat_only: bool = False, concat_version: str | None = None,
                          concat_mode: Literal["window", "headless"] = "headless", concat_native: bool = False,
                          concat_scenes: bool = False, concat_open: bool = False, concat_sync: bool = False):
        worker = request.state.worker
        if concat_only:
            if concat_version and not concat_editor.VERSION.fullmatch(concat_version):
                raise HTTPException(422, "Concat 버전 형식이 잘못되었습니다.")
            await asyncio.to_thread(renderq.report_concat, worker, concat_version, concat_mode, concat_native, concat_scenes, concat_open)
        deadline = time.monotonic() + max(0, min(wait, 50))
        while True:
            if concat_only:
                job = await asyncio.to_thread(renderq.claim, worker, concat=bool(concat_version), concat_only=True,
                                              layered=concat_native, scenes=concat_scenes,
                                              opens=concat_open and concat_mode == "window")
            else:
                job = await asyncio.to_thread(renderq.claim, worker)
            if job:
                if job.get("effort") and not effort_supported:
                    await asyncio.to_thread(renderq.add_log, job["id"], worker, [
                        f"{worker}의 렌더 워커는 추론 모드를 지원하지 않아 애니메이션에 기본값을 사용합니다. 워커를 업데이트하세요."
                    ])
                await asyncio.to_thread(auth.audit, "worker.claim", user=worker, detail={"job": job["id"], "project": job["project"]})
                return job
            if concat_only and concat_sync and (pending := await asyncio.to_thread(delivery.next, worker)):
                return pending
            if time.monotonic() >= deadline:
                return Response(status_code=204)
            await asyncio.sleep(2)

    @app.get("/api/worker/jobs/{job_id}/input")
    async def worker_input(request: Request, job_id: str):
        if not await asyncio.to_thread(renderq.owned, job_id, request.state.worker):
            raise HTTPException(404, "맡은 작업이 아닙니다.")
        path = renderq.job_dir(job_id) / "input.tar.gz"
        if not path.is_file():
            raise HTTPException(404, "작업 묶음이 없습니다.")
        return FileResponse(path, media_type="application/gzip")

    @app.post("/api/worker/jobs/{job_id}/log")
    async def worker_log(request: Request, job_id: str):
        body = await request.json()
        lines = [str(line) for line in (body.get("lines") or []) if line] if isinstance(body, dict) else []
        alive = await asyncio.to_thread(renderq.add_log, job_id, request.state.worker, lines)
        return {"cancelled": not alive}

    @app.put("/api/worker/jobs/{job_id}/result")
    async def worker_result(request: Request, job_id: str):
        worker = request.state.worker
        if not await asyncio.to_thread(renderq.owned, job_id, worker):
            raise HTTPException(409, "맡은 작업이 아니거나 이미 끝났습니다.")
        target = renderq.job_dir(job_id) / "result.tar.gz"
        target.parent.mkdir(parents=True, exist_ok=True)
        part, total = target.with_name("result.part"), 0
        with open(part, "wb") as handle:
            async for chunk in request.stream():
                total += len(chunk)
                if total > renderq.MAX_BYTES:
                    handle.close()
                    part.unlink(missing_ok=True)
                    raise HTTPException(413, "결과 파일이 너무 큽니다.")
                handle.write(chunk)
        os.replace(part, target)
        await asyncio.to_thread(renderq.finish, job_id, worker)
        await asyncio.to_thread(auth.audit, "worker.done", user=worker, detail={"job": job_id, "bytes": total})
        return {"ok": True}

    @app.post("/api/worker/jobs/{job_id}/fail")
    async def worker_fail(request: Request, job_id: str):
        body = await request.json()
        error = str((body or {}).get("error") or "이유 모름")[:1500] if isinstance(body, dict) else "이유 모름"
        await asyncio.to_thread(renderq.finish, job_id, request.state.worker, error)
        await asyncio.to_thread(auth.audit, "worker.fail", user=request.state.worker, detail={"job": job_id})
        return {"ok": True}

    # PC 워커가 이 PC의 Voice Studio 목소리 목록과 미리 듣기 샘플을 알려 줍니다(서버는 Voice Studio에 직접 닿지 않음).
    @app.post("/api/worker/voices")
    async def worker_voices(request: Request):
        from speedcut.film import voicestudio

        body = await request.json()
        rows = body.get("voices") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise HTTPException(422, "voices 목록이 필요합니다.")
        need = await asyncio.to_thread(voicestudio.save_catalog, [row for row in rows if isinstance(row, dict)],
                                       request.state.worker)
        return {"need_samples": need}

    @app.put("/api/worker/voices/{profile}/sample")
    async def worker_voice_sample(request: Request, profile: str, version: str):
        from speedcut.film import voicestudio

        if not voicestudio.PROFILE_ID.fullmatch(profile):
            raise HTTPException(422, "목소리 id가 맞지 않습니다.")
        folder = voicestudio.store()
        folder.mkdir(parents=True, exist_ok=True)
        part, total = folder / f"{profile}.part", 0
        with open(part, "wb") as handle:
            async for chunk in request.stream():
                total += len(chunk)
                if total > 20 * 1024 * 1024:
                    handle.close()
                    part.unlink(missing_ok=True)
                    raise HTTPException(413, "샘플이 너무 큽니다.")
                handle.write(chunk)
        try:
            voicestudio.save_sample(profile, version, part)
        except ProjectError as exc:
            part.unlink(missing_ok=True)
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True}

    @app.get("/api/agents")
    def agent_list(fresh: bool = False, detect: bool = False):
        if detect and not login_required:
            rows = [{"name": key, "label": entry["label"], "installed": bool(agents.executable(key))}
                    for key, entry in agents.AGENTS.items()]
            return {**agents.settings(base), "agents": rows, "local": True}
        # CLI 상태 확인은 몇 초 걸리므로 1분 동안 재사용합니다. 설정 화면의 새로고침은 fresh=true로 다시 확인합니다.
        now = time.monotonic()
        if fresh or agent_cache["rows"] is None or now - agent_cache["at"] > 60:
            agent_cache.update(at=now, rows=agents.statuses())
        return {**agents.settings(base), "agents": agent_cache["rows"]}

    @app.post("/api/agents/settings")
    def agent_settings(body: AgentSettings):
        return agents.save_settings(body.writer, body.auto, base)

    @app.get("/api/agents/usage")
    def agent_allowances():
        from speedcut import agent_usage

        with agent_usage_lock:
            if agent_usage_cache["rows"] is None or time.monotonic() - agent_usage_cache["at"] >= 300:
                agent_usage_cache.update(rows=agent_usage.snapshot(base), at=time.monotonic())
            return {"agents": agent_usage_cache["rows"]}

    @app.get("/api/agents/{name}/status")
    def agent_status(name: Literal["claude", "codex", "gemini", "grok"]):
        return agents.status(name)

    @app.post("/api/agents/codex/install")
    def install_codex(request: Request):
        # A hosted dashboard must never install packages on the server on behalf of a browser.
        if (login_required or request.url.hostname not in {"127.0.0.1", "localhost"}
                or not request.client or request.client.host not in {"127.0.0.1", "::1"}
                or not request.headers.get("origin") or not _same_origin(request)):
            raise HTTPException(403, "내 PC에서 실행한 스피드컷의 AI 연결 메뉴를 이용하세요.")
        agents.install_codex()
        agent_cache.update(at=0, rows=None)
        return agents.status("codex")

    @app.post("/api/agents/{name}/login")
    def agent_login(name: Literal["claude", "codex", "gemini", "grok"], device: bool = False):
        agents.open_login(name, device=device)
        agent_cache.update(at=0, rows=None)
        return {"ok": True}

    @app.post("/api/agents/{name}/test")
    def agent_test(name: Literal["claude", "codex", "gemini", "grok"]):
        actor = ai_pc.ACTOR.set("")
        try:
            if name == "codex" and not agents.status(name)["logged_in"]:
                raise HTTPException(422, "먼저 Codex에 로그인한 뒤 상태를 새로고침하세요.")
            return agents.test(name)
        except ProjectError as exc:
            if name != "codex":
                raise
            raise HTTPException(422, "Codex가 응답하지 않았습니다. 인터넷 연결과 사용 한도를 확인하고 다시 시도하세요.") from exc
        finally:
            ai_pc.ACTOR.reset(actor)

    def start_writer(id_: str, item: Project):
        return jobs.start(id_, ["edit", "write-editorial", str(item.root), "--agent", agents.settings(base)["writer"]])

    @app.post("/api/projects/{id}/write-editorial", status_code=202)
    def write_editorial(id: str):
        item = project(id)
        state = data.summary(item)
        if state["mode"] not in ("longform", "shorts") or state["status"] != "WAITING_CLAUDE":
            raise HTTPException(409, "AI 작성을 기다리는 단계가 없습니다.")
        return start_writer(id, item)

    def after_job(id_: str, command: list[str], code: int):
        """자동 작성이 켜져 있으면 작업이 Claude 작성 대기에서 멈춘 직후 연결한 AI로 이어서 씁니다."""
        if code != 0 or command[:2] == ["edit", "write-editorial"] or not agents.settings(base)["auto"]:
            return
        try:
            item = project(id_)
            state = data.summary(item)
        except (HTTPException, ProjectError, OSError, ValueError):
            return
        if state["mode"] in ("longform", "shorts") and state["status"] == "WAITING_CLAUDE":
            start_writer(id_, item)

    jobs.on_finish = after_job

    # ---- 텔레그램 봇: 완성 알림 답장 승인 → YouTube 공개, /status, /find, 매일 소재 찾기 ----
    def telegram_publish(project_id: str) -> str:
        from speedcut.film import youtube

        try:
            item = film_project(project_id)
            if data.summary(item)["status"] != "DONE":
                return "아직 제작이 완료되지 않았습니다."
        except HTTPException:
            return "이 영상을 찾지 못했습니다."
        if not (item.output / "final.mp4").is_file():
            return "완성 영상이 없습니다."
        if not youtube.status(base)["connected"]:
            return "YouTube 채널이 연결되어 있지 않습니다. 대시보드 업로드 페이지에서 연결해 주세요."
        if youtube.upload_state(item, check_revision=True).get("revision"):
            return "수정본은 업로드 메뉴에서 새 영상으로 올려 주세요."
        try:
            jobs.start(f"upload-{project_id}", ["film", "go-public", str(item.root)])
        except HTTPException as exc:
            return f"지금은 처리할 수 없습니다: {exc.detail}"
        return f"⏳ YouTube 공개 처리를 시작합니다 · {youtube.draft(item)['title']}"

    def telegram_discover(prefix: str = "🔎 소재 찾기를 시작합니다") -> str:
        from speedcut.film import ideas

        started = []
        for key, label in ideas.categories(base).items():
            if key in ideas.searching(base):
                continue
            try:
                jobs.start(f"ideas-{key}", ["film", "ideas", key])
                started.append(label)
            except HTTPException:
                pass
        if not started:
            return "이미 모든 카테고리를 찾는 중입니다."
        return f"{prefix} ({' · '.join(started)}). 찾는 대로 알려 드립니다."

    def telegram_status() -> str:
        with jobs.lock:
            active = sorted(jobs.active)
        running = []
        for folder in projects_dir.iterdir():
            if (folder / "project.json").is_file():
                row = data.summary(project(folder.name))
                if row["status"] == "RUNNING":
                    running.append(f"- {row['title']} ({row['step'] or '준비'})")
        searching = [name.split("-", 1)[1] for name in active if name.startswith("ideas-")]
        lines = ["📊 SpeedCut 상태"]
        lines.append("제작 중:\n" + "\n".join(running) if running else "제작 중인 영상 없음")
        if searching:
            lines.append("소재 찾는 중: " + ", ".join(searching))
        uploads = [name[7:] for name in active if name.startswith("upload-")]
        if uploads:
            lines.append("YouTube 처리 중: " + ", ".join(uploads))
        return "\n".join(lines)

    from speedcut import notify

    def telegram_projects():
        rows = []
        for path in projects_dir.glob("*/project.json"):
            try:
                row = data.summary(film_project(path.parent.name))
                rows.append((row["updated_at"], f"{row['title'][:70]} · {row['status']}\n{row['id']}"))
            except (HTTPException, ProjectError, OSError, ValueError):
                continue
        return "최근 프로젝트\n" + ("\n\n".join(text for _, text in sorted(rows, reverse=True)[:10]) or "아직 없습니다.")

    def telegram_command(command, arg):
        from speedcut.film import options, pipeline, youtube

        try:
            if command in ("short", "long"):
                settings = options.load(base)
                agent = settings["agent"]
                seconds = settings["seconds"]
                topic = arg
                if command == "long":
                    match = re.fullmatch(r"(\d+)분?\s+(.+)", arg, re.S)
                    if not match or int(match[1]) < 4:
                        return "롱폼은 분량과 주제를 입력하세요. 예) /long 10 우주 탐사의 역사 (4분부터)", None
                    seconds, topic = int(match[1]) * 60, match[2].strip()
                elif seconds != "auto" and seconds > 180:
                    seconds = "auto"
                if not 2 <= len(topic) <= 500:
                    return "주제를 2~500자로 입력하세요.", None
                pid = pipeline.project_id(topic) + "-" + uuid4().hex[:6]
                link = topic if re.fullmatch(r"https://\S+", topic) else None
                new_project(NewProject(id=pid, mode="film", title="" if link else topic[:100],
                                       topic=None if link else topic, link=link,
                                       aspect="16:9" if command == "long" else "9:16", seconds=seconds,
                                       engine=settings["engine"], voice=settings["voice"], autopilot=settings["autopilot"],
                                       agent=agent, reasoning_effort=settings["efforts"][agent]))
                return f"제작을 시작했습니다. {agent} · {settings['efforts'][agent]}\n{pid}", None
            item = film_project(arg)
            summary = data.summary(item)
            if command == "upload":
                if summary["status"] != "DONE" or not (item.output / "final.mp4").is_file():
                    return "완성된 영상만 올릴 수 있습니다.", None
                if not youtube.status(base)["connected"]:
                    return "업로드 메뉴에서 YouTube 계정을 먼저 연결하세요.", None
                if youtube.upload_state(item, check_revision=True).get("revision"):
                    return "이미 올린 영상의 수정본입니다. 업로드 메뉴에서 새 영상으로 올려 주세요.", None
                return f"다음 영상을 YouTube에 공개할까요?\n{youtube.draft(item)['title']}\n{arg}", arg
            if command == "next":
                film_approve(arg)
                return f"다음 단계를 시작합니다. {arg}", None
            if command == "stop":
                stop_project(arg)
                return f"중단을 요청했습니다. {arg}", None
            if command == "resume":
                if summary["status"] in ("DONE", "RUNNING", "WAITING_HUMAN_REVIEW"):
                    return "중단된 프로젝트만 재개할 수 있습니다. 확인 대기 중이면 /next 명령을 사용하세요.", None
                resume(arg, RenderOptions())
                return f"제작을 재개합니다. {arg}", None
            return notify.HELP, None
        except HTTPException as exc:
            return str(exc.detail)[:300], None
        except (ProjectError, ValueError):
            return "프로젝트와 제작 설정을 확인하세요.", None

    bot_actions = {
        "publish": telegram_publish, "status": telegram_status, "discover": telegram_discover,
        "projects": telegram_projects, "command": telegram_command,
        "daily": lambda: telegram_discover("☀️ 오늘의 소재 찾기를 시작합니다"),
        "analytics": lambda: jobs.start("analytics", ["film", "analytics"]),
    }

    def watch_workers(stop):
        while not stop.wait(60):
            try:
                if not notify.enabled():
                    continue
                state = notify._state().get("worker_alerts") or {}
                fresh = renderq.check_workers(state, notify.send)
                if fresh != state:
                    notify._update_state(lambda data: data.__setitem__("worker_alerts", fresh))
            except Exception:
                pass

    def mark_stopped(id: str) -> None:
        if id.startswith("script-edit:"):
            id = id.removeprefix("script-edit:")
            pending = script_pending_path(project(id))
            if pending.is_file():
                draft = json.loads(pending.read_text(encoding="utf-8"))
                draft.update(applying=False, error="대본 변경 반영을 중단했습니다. 다시 적용할 수 있습니다.")
                atomic_text(pending, json_text(draft))
        item = project(id)
        if renderq.enabled():
            renderq.cancel_project(id)
        with item.locked():
            manager = StateManager(item)
            state = manager.load()
            if state.status == "RUNNING":
                step = state.steps.get(state.current_step)
                if step and step.status == "RUNNING":
                    step.status = "BLOCKED"
                    step.error = "사용자가 작업을 중단했습니다."
                manager.blocked(state, ProjectError("사용자가 작업을 중단했습니다."))

    jobs.on_stop = mark_stopped

    @app.post("/api/projects/{id}/stop", status_code=202)
    def stop_project(id: str):
        item = project(id)
        if data.load_state(item).mode == "film" and renderq.enabled() and renderq.cancel_project(id):
            return {"status": "stopping"}
        if jobs.stop(id) or jobs.stop(f"script-edit:{id}"):
            return {"status": "stopping"}
        raise HTTPException(409, "중단할 수 있는 실행 중 작업이 없습니다.")

    @app.post("/api/projects/{id}/resume", status_code=202)
    def resume(id: str, body: RenderOptions):
        item = project(id)
        if (item.work / data.FILM_QUEUE_MARKER).is_file():
            raise HTTPException(409, "제작 대기열에 있습니다. 순서가 오면 자동으로 시작합니다.")
        if body.fake_tts or body.model or body.profile:
            if data.summary(item)["mode"] == "gen":
                command = ["gen", "render", str(item.root)]
                if body.fake_tts:
                    command.append("--fake-tts")
                if body.profile:
                    command.extend(["--profile", body.profile])
            else:
                if body.fake_tts or body.profile:
                    raise HTTPException(422, "시험 음성과 렌더 프로필은 GEN 전용입니다.")
                command = ["edit", "render", str(item.root)]
            if body.model:
                command.extend(["--model", body.model])
        else:
            command = ["resume", str(item.root)]
        return jobs.start(id, command)

    def gen_project(id: str) -> Project:
        selected = project(id)
        if data.summary(selected)["mode"] != "gen":
            raise HTTPException(422, "GEN 프로젝트가 필요합니다.")
        return selected

    @app.post("/api/projects/{id}/gen/tts", status_code=202)
    def gen_tts(id: str):
        item = gen_project(id)
        return jobs.start(id, ["gen", "tts", str(item.root)])

    @app.get("/api/projects/{id}/gen/materials")
    def gen_materials(id: str):
        item = gen_project(id)
        library = library_root(base)
        groups = [(item.original / "media", item.root, "")]
        groups.extend((library / key, library, "library:") for key in LIBRARY_CATEGORIES)
        materials = []
        for folder, root, prefix in groups:
            if not folder.is_dir() or folder.is_symlink():
                continue
            for file in sorted(folder.rglob("*")):
                if not data.inside_file(folder, file):
                    continue
                suffix = file.suffix.lower()
                kind = "image" if suffix in IMAGE_TYPES else "video" if suffix in VIDEO_TYPES else "audio" if suffix in AUDIO_TYPES else None
                if kind:
                    materials.append({"path": prefix + file.relative_to(root).as_posix(), "name": file.name, "kind": kind})
        return materials

    @app.post("/api/projects/{id}/gen/settings")
    def gen_settings(id: str, body: StudioSettings):
        item = gen_project(id)
        if data.is_running(item):
            raise HTTPException(409, "GEN 작업이 완료된 뒤 설정을 저장해 주세요.")
        with item.locked():
            path = data.inside_file(item.original, item.original / "storyboard.json")
            if not path:
                raise HTTPException(404, "스토리보드를 찾을 수 없습니다.")
            document = json.loads(path.read_text(encoding="utf-8"))
            for field in ("profile", "caption_style", "sfx"):
                if (value := getattr(body, field)) is not None:
                    document[field] = value
            if "bgm" in body.model_fields_set:
                if body.bgm:
                    if resolve_asset(item, body.bgm.path, base).suffix.lower() not in AUDIO_TYPES:
                        raise HTTPException(422, "BGM은 오디오 파일이어야 합니다.")
                    document["bgm"] = body.bgm.model_dump()
                else:
                    document.pop("bgm", None)
            if body.scene_id:
                row = next((row for row in document["scenes"] if row.get("scene_id", row.get("id")) == body.scene_id), None)
                if row is None:
                    raise HTTPException(422, "씬을 찾을 수 없습니다.")
                if body.template:
                    row["template"] = body.template
                if "media_path" in body.model_fields_set:
                    if body.media_path:
                        if resolve_asset(item, body.media_path, base).suffix.lower() not in IMAGE_TYPES | VIDEO_TYPES:
                            raise HTTPException(422, "씬 소재는 이미지 또는 영상이어야 합니다.")
                        row["media"] = {**(row.get("media") or {}), "path": body.media_path}
                    else:
                        row.pop("media", None)
            try:
                Storyboard.model_validate(document)
            except ValueError as exc:
                raise HTTPException(422, "선택한 템플릿에 필요한 스토리보드 데이터를 확인해 주세요.") from exc
            atomic_text(path, json_text(document))
            StateManager(item).event("live_log", message="GEN 스토리보드 설정 갱신")
        return data.detail(item, base)

    @app.get("/api/gen/gallery")
    def gen_gallery():
        index = data.json_file(GALLERY, GALLERY / "index.json", {})
        return {"templates": list(GALLERY_TEMPLATES), "profiles": index.get("profiles", [])}

    @app.get("/api/gen/gallery/{profile}/{name}")
    def gallery_preview(profile: Literal["shorts", "longform"], name: str):
        selected = Path(name)
        if selected.stem not in GALLERY_TEMPLATES or selected.suffix not in {".png", ".mp4"}:
            raise HTTPException(404, "템플릿을 찾을 수 없습니다.")
        file = data.inside_file(GALLERY, GALLERY / profile / selected.name)
        if not file:
            raise HTTPException(404, "템플릿 미리보기가 아직 생성되지 않았습니다.")
        return FileResponse(file)

    @app.post("/api/gen/gallery", status_code=202)
    def build_gallery():
        return jobs.start("gen-gallery", ["gen", "gallery"])

    @app.post("/api/projects/{id}/cuts/{cut_id}/toggle", status_code=202)
    def toggle(id: str, cut_id: int):
        item = project(id)
        rows = data.json_file(item.root, item.work / "04_05_cut_plan.json", {}).get("cuts", [])
        row = next((candidate for candidate in rows if candidate["cut_id"] == cut_id), None)
        if not row or (row["action"] != "CUT" and not row.get("restored")):
            raise HTTPException(409, "복원하거나 재삭제할 수 있는 컷이 아닙니다.")
        return jobs.start(id, ["edit", "toggle", str(item.root), str(cut_id)])

    @app.post("/api/projects/{id}/approve-roughcut", status_code=202)
    def approve(id: str):
        item = project(id)
        state = data.summary(item)
        if state["mode"] not in ("longform", "shorts") or state["step"] != "07_rough_render" or (
            state["status"] != "WAITING_HUMAN_REVIEW" and not state["approved"]
        ):
            raise HTTPException(409, "검토를 기다리는 가편집이 없습니다.")
        return jobs.start(id, ["edit", "approve-roughcut", str(item.root)])

    @app.post("/api/projects/{id}/shorts/plan", status_code=202)
    def plan_shorts(id: str):
        item = project(id)
        if not data.summary(item)["report_done"]:
            raise HTTPException(409, "EDIT 본편을 완성한 후 쇼츠를 기획해 주세요.")
        return jobs.start(id, ["edit", "shorts-plan", str(item.root)])

    @app.post("/api/projects/{id}/shorts/render", status_code=202)
    def render_shorts(id: str, body: ShortsChoice):
        item = project(id)
        if not data.summary(item)["report_done"]:
            raise HTTPException(409, "EDIT 본편을 완성한 후 쇼츠를 제작해 주세요.")
        return jobs.start(id, ["edit", "shorts-render", str(item.root), "--candidate", str(body.candidate)])

    @app.post("/api/projects/{id}/takes/{line}", status_code=202)
    def choose_take(id: str, line: int, body: TakeChoice):
        return jobs.start(id, ["edit", "take", str(project(id).root), str(line), body.choice])

    @app.post("/api/projects/{id}/feedback", status_code=202)
    def feedback(id: str, body: Feedback):
        item = project(id)
        return user_memory.enqueue(item, body.model_dump())

    @app.get("/api/projects/{id}/replay")
    def replay(id: str):
        file = data.event_file(project(id))
        return [row for _, row in data.events_from(file) if row] if file else []

    @app.get("/api/projects/{id}/events")
    async def events(id: str, request: Request):
        item = project(id)
        previous = request.headers.get("last-event-id", "")
        file = data.event_file(item)
        offset = int(previous) if previous.isdecimal() and len(previous) <= 18 else (
            file.stat().st_size if file else 0
        )

        async def stream():
            nonlocal offset
            heartbeat = claude_status.read(item, base)
            yield _sse("snapshot", data.summary(item))
            async for changes in awatch(item.root, debounce=110, step=55, rust_timeout=1000,
                                       yield_on_timeout=True):
                if await request.is_disconnected():
                    return
                file = data.event_file(item)
                if file:
                    if offset > file.stat().st_size:
                        offset = 0
                    for position, row in data.events_from(file, offset):
                        offset = position
                        if row:
                            yield _sse(row["type"], row, position)
                agent = claude_status.read(item, base)
                changed = heartbeat != agent
                heartbeat = agent
                if changed or any(Path(name).is_relative_to(item.root) and
                       Path(name).relative_to(item.root).as_posix() in WATCHED for _, name in changes):
                    yield _sse("snapshot", data.summary(item))
                else:
                    yield ": ping\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/projects/{id}/timeline-assets")
    def timeline(id: str):
        return data.timeline_assets(project(id))

    @app.get("/api/projects/{id}/deliverables")
    def deliverables(id: str):
        return data.deliverables(project(id))

    @app.get("/api/projects/{id}/film/preview")
    def film_preview(id: str, name: str):
        path = data.film_preview(project(id), name)
        if path is None:
            raise HTTPException(404, "미리보기 화면이 없습니다.")
        return FileResponse(path, media_type="image/png" if path.suffix.lower() == ".png" else "image/jpeg",
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{id}/steps/{step}")
    def step_detail(id: str, step: str):
        detail = data.step_detail(project(id), step, link_base=f"/api/projects/{id}")
        if detail is None:
            raise HTTPException(404, "아직 실행하지 않은 단계입니다.")
        return detail

    @app.get("/api/projects/{id}/steps/{step}/file")
    def step_file(id: str, step: str, name: str):
        found = data.step_file(project(id), step, name)
        if found is None:
            raise HTTPException(404, "이 단계의 파일이 아닙니다.")
        path, mime = found
        return FileResponse(path, media_type=mime)

    @app.get("/api/projects/{id}/media/{key}")
    @app.head("/api/projects/{id}/media/{key}")
    def media(id: str, key: str):
        item = project(id)
        if key == "cover":
            cover = data.film_cover(item)
            if cover is None:
                raise HTTPException(404, "썸네일이 없습니다.")
            return FileResponse(cover, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
        if key in {"poster", "filmstrip"}:
            try:
                manifest = data.timeline_assets(item)
            except ProjectError:
                if key != "poster":
                    raise
                return Response(status_code=204, headers={"Cache-Control": "no-store"})
            if not manifest.get(key):
                if key == "poster":
                    return Response(status_code=204, headers={"Cache-Control": "no-store"})
                raise HTTPException(404, "아직 사용할 미리보기가 없습니다.")
            reference, mime = item.work / "dashboard" / f"{key}.jpg", "image/jpeg"
        elif key == "source":
            reference = data.source_path(item, StateManager(item).load().model_dump(mode="json"))
            mime = ({"mp4": "video/mp4", "mov": "video/quicktime", "m4v": "video/mp4",
                     "webm": "video/webm", "mkv": "video/x-matroska"}.get(
                         reference.suffix.lower().lstrip("."), "application/octet-stream")
                    if reference else "application/octet-stream")
        elif key in data.MEDIA:
            relative, _, mime = data.MEDIA[key]
            reference = item.root / relative
        else:
            raise HTTPException(404, "미디어를 찾을 수 없습니다.")
        safe = data.inside_file(item.root, reference) if reference else None
        if safe is None:
            raise HTTPException(404, "미디어가 아직 생성되지 않았습니다.")
        return FileResponse(safe, media_type=mime, headers={"Cache-Control": "no-cache"})

    @app.get("/api/projects/{id}/evidence")
    def evidence(id: str, path: str):
        item = project(id)
        roots = (item.work / "qa_frames", item.work / "ocr_review")
        target = item.root / path
        if target.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            raise HTTPException(404, "검수 프레임을 찾을 수 없습니다.")
        found = data.inside_file(item.root, target)
        if not found or not any(not root.is_symlink() and found.is_relative_to(root) for root in roots):
            raise HTTPException(404, "검수 프레임을 찾을 수 없습니다.")
        return FileResponse(found)

    @app.post("/api/projects/{id}/open-output")
    def open_output(id: str):
        item = project(id)
        if item.output.is_symlink() or not item.output.is_dir():
            raise HTTPException(404, "완성 폴더를 찾을 수 없습니다.")
        if os.name == "nt":
            os.startfile(item.output)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(item.output)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"path": str(item.output)}

    @app.get("/api/voices")
    def voices():
        picked = requested_voices()
        names = {row if isinstance(row, str) else row.get("name") for row in picked}
        payload = catalog()
        result = []
        for row in payload.get("voices", []):
            name = row.get("name", "")
            if not data.VOICE_NAME.fullmatch(name):
                continue
            sample = data.inside_file(memory, memory / "voice-samples" / f"{name}.wav")
            result.append({**row, "sample": f"/api/voices/{name}/sample" if sample else None,
                           "requested": name in names})
        return {"default_voice": payload.get("default_voice"), "voices": result}

    @app.get("/api/voices/{name}/sample")
    @app.head("/api/voices/{name}/sample")
    def voice_sample(name: str):
        if not data.VOICE_NAME.fullmatch(name) or not voice_exists(name):
            raise HTTPException(404, "목소리를 찾을 수 없습니다.")
        found = data.inside_file(memory, memory / "voice-samples" / f"{name}.wav")
        if not found:
            raise HTTPException(404, "목소리 샘플이 없습니다.")
        return FileResponse(found, media_type="audio/wav")

    @app.post("/api/voices/{name}/request", status_code=202)
    def request_voice(name: str):
        if not data.VOICE_NAME.fullmatch(name) or not voice_exists(name):
            raise HTTPException(404, "목소리를 찾을 수 없습니다.")
        with memory_lock:
            if memory.is_symlink():
                raise HTTPException(409, "사용자 메모리 경로를 확인해 주세요.")
            entries = requested_voices()
            if not any(row == name or (isinstance(row, dict) and row.get("name") == name)
                       for row in entries):
                entries.append({"name": name, "requested_at": datetime.now(timezone.utc).isoformat()})
                atomic_text(memory / "voice-requests.json", json_text({"requests": entries}))
        return {"name": name, "requested": True}

    @app.post("/api/projects/{id}/voice")
    def choose_voice(id: str, body: VoiceChoice):
        item = project(id)
        if not voice_exists(body.name):
            raise HTTPException(422, "카탈로그에서 목소리를 선택해 주세요.")
        with item.locked():
            if StateManager(item).load().mode != "gen":
                raise HTTPException(409, "목소리 패널은 GEN 전용입니다.")
            storyboard_path = item.original / "storyboard.json"
            document = data.json_file(item.root, storyboard_path)
            if not isinstance(document, dict):
                raise HTTPException(422, "스토리보드를 읽을 수 없습니다.")
            target = document
            if body.scene_id:
                target = next((row for row in document.get("scenes", [])
                               if (row.get("scene_id") or row.get("id")) == body.scene_id), None)
                if target is None:
                    raise HTTPException(404, "씬을 찾을 수 없습니다.")
            profile = {"provider": "google_ai_studio", "speaking_rate": 1.0,
                       **(target.get("voice_profile") or {}), "voice_name": body.name}
            target["voice_profile"] = profile
            Storyboard.model_validate(document)
            atomic_text(storyboard_path, json_text(document))
            StateManager(item).event("live_log", message=f"TTS 목소리 선택 · {body.name}",
                                     scene_id=body.scene_id)
        return data.detail(item, base)

    @app.get("/api/presets/preview")
    def preset_preview(id: str | None = None):
        item = project(id) if id else None
        state = StateManager(item).load() if item else None
        if state and state.mode == "gen":
            return {"poster": data.project_poster(item, state),
                    "presets": [_preset(key) for key in PRESETS], "gen": True}
        has_frame = bool(item and data.inside_file(item.root, item.work / "02_style_frame.jpg"))
        selection = {}
        if state:
            stored = data.json_file(item.root, item.work / "style_preset.json", {})
            selection = getattr(state, "overrides", {}).get("edit_preset") or {
                key: stored[key] for key in ("pack_id", "color_scheme", "subtitle_font", "thumbnail_accent") if key in stored
            }
        return _edit_preset_catalog(id if has_frame else None, edit_style.PACKS, selection)

    @app.get("/api/presets/recommendations/{id}")
    def presets(id: str):
        item = project(id)
        recommendations = data.json_file(item.root, item.work / "02_style_recommendations.json", {})
        keys = [key for key in recommendations.get("recommended", []) if key in edit_style.PACKS]
        return _edit_preset_catalog(id if keys else None, keys, {}, recommendations=True)

    @app.get("/api/presets/image/{id}/{key}")
    def preset_image(id: str, key: str, color_scheme: str | None = None,
                     subtitle_font: str | None = None, thumbnail_accent: str | None = None):
        item = project(id)
        if key not in edit_style.PACKS:
            raise HTTPException(404, "스타일 팩이 없습니다.")
        custom = {name: value for name, value in (
            ("color_scheme", color_scheme), ("subtitle_font", subtitle_font), ("thumbnail_accent", thumbnail_accent),
        ) if value is not None}
        preset = edit_style.resolve({"pack_id": key, **custom})
        existing = data.inside_file(item.root, item.work / f"style-{key}.jpg")
        if existing and not custom:
            return FileResponse(existing, media_type="image/jpeg")
        raw = data.inside_file(item.root, item.work / "02_style_frame.jpg")
        if not raw:
            raise HTTPException(404, "받아쓰기 후 실제 영상 미리보기가 준비됩니다.")
        face_path = data.inside_file(item.root, item.work / "02_style_face.jpg")
        with Image.open(raw) as main:
            face = None
            if face_path:
                with Image.open(face_path) as frame:
                    face = frame.convert("RGB")
            payload = data.json_file(item.root, item.work / "02_style_recommendations.json", {})
            preview = edit_style.paint_preview(main, face, payload.get("sample", ""), preset)
        output = BytesIO()
        preview.save(output, "JPEG", quality=88)
        return Response(output.getvalue(), media_type="image/jpeg")

    @app.post("/api/projects/{id}/preset/{key}")
    def apply_preset(id: str, key: str, body: StyleChoice = StyleChoice()):
        item = project(id)
        with item.locked():
            manager = StateManager(item)
            state = manager.load()
            overrides = dict(getattr(state, "overrides", {}))
            if state.mode == "film":
                raise HTTPException(409, "애니메이션 프로젝트의 스타일은 새 프로젝트를 만들 때 정합니다.")
            if state.mode == "gen":
                if key not in PALETTES:
                    raise HTTPException(409, "렌더에 사용할 수 없는 색 조합입니다.")
                overrides["style"] = key
                label = PRESETS[key]
            else:
                if key in edit_style.COLORS:
                    choice = {"pack_id": edit_style.DEFAULT, "color_scheme": key}
                elif key not in edit_style.PACKS:
                    raise HTTPException(422, "알 수 없는 EDIT 스타일 팩입니다.")
                else:
                    choice = {"pack_id": key, **body.model_dump(exclude_none=True)}
                preset = edit_style.resolve(choice)
                overrides["edit_preset"] = {name: value for name, value in preset.document().items()
                                            if name in {"pack_id", "color_scheme", "subtitle_font", "thumbnail_accent"}}
                state.style_config.style_pack = preset.pack_id
                state.style_config.color_scheme = edit_style.COLOR_IDS[preset.color_scheme]
                state.style_config.subtitle_font = preset.subtitle_font
                state.style_config.thumbnail_accent = preset.thumbnail_accent
                label = preset.name_ko
            state.overrides = overrides
            manager.save(state)
            manager.event("live_log", message=f"스타일 선택 · {label}")
        return {"key": key}

    @app.get("/api/memory")
    def memory_read():
        return user_memory.view(base)

    @app.post("/api/memory/candidates/{cid}/decide")
    def memory_decide(cid: str, body: MemoryDecision):
        return user_memory.decide(cid, body.action, condition=body.condition, home=base)

    @app.post("/api/system/self-test", status_code=202)
    def self_test(body: SelfTestOptions = SelfTestOptions()):
        id_ = datetime.now().strftime("selftest-%Y%m%d-%H%M%S") + "-" + uuid4().hex[:4]
        return jobs.start(id_, ["self-test", id_, *(["--full"] if body.full else [])])

    @app.get("/api/system/backups")
    def system_backups():
        return {"engines": system.archives(base)}

    @app.post("/api/system/rollback", status_code=202)
    def rollback(body: RollbackOptions):
        if not body.confirm or bool(body.project) == bool(body.engine_backup) or (body.engine_backup and body.revision):
            raise HTTPException(422, "복원 대상과 실행 확인을 선택해 주세요.")
        if body.engine_backup:
            return jobs.start("system", ["system", "rollback", "--engine-backup", body.engine_backup, "--apply"], exclusive=True)
        item = project(body.project)
        command = ["system", "rollback", str(item.root)]
        if body.revision:
            command += ["--revision", str(body.revision)]
        return jobs.start(body.project, command)

    @app.post("/api/system/factory-reset", status_code=202)
    def factory_reset(body: ResetOptions):
        if not body.confirm:
            raise HTTPException(422, "공장 초기화 실행을 확인해 주세요.")
        command = ["system", "factory-reset", "--apply"]
        if body.snapshot_memory:
            command.append("--snapshot-memory")
        return jobs.start("system", command, exclusive=True)

    @app.post("/api/system/update", status_code=202)
    def update_engine(body: UpdateOptions):
        if not body.confirm:
            raise HTTPException(422, "엔진 업데이트 실행을 확인해 주세요.")
        source = Path(body.source).expanduser()
        if not source.is_absolute():
            raise HTTPException(422, "배포 폴더의 절대 경로를 입력해 주세요.")
        return jobs.start("system", ["system", "update", "--source", str(source), "--apply"], exclusive=True)

    @app.post("/api/system/diagnose")
    def diagnose(body: DiagnoseOptions):
        bundle = system.diagnose(project(body.project) if body.project else None, home=base)
        return {"name": bundle.name, "url": f"/api/system/diagnostics/{bundle.name}"}

    @app.get("/api/system/diagnostics/{name}")
    def diagnostic_file(name: str):
        if not re.fullmatch(r"diagnostic_\d{8}_\d{6}_[0-9a-f]{8}\.zip", name):
            raise HTTPException(404, "진단 보고서를 찾을 수 없습니다.")
        bundle = data.inside_file(base, base / "diagnostics" / name)
        if bundle is None:
            raise HTTPException(404, "진단 보고서를 찾을 수 없습니다.")
        return FileResponse(bundle, media_type="application/zip", filename=name)

    @app.get("/api/font")
    def font():
        return FileResponse(FONTS / "PretendardVariable.woff2", media_type="font/woff2",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/font/ranking-display")
    def ranking_display_font():
        return FileResponse(FONTS / "BlackHanSans-Regular.ttf", media_type="font/ttf",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/", include_in_schema=False)
    @app.head("/", include_in_schema=False)
    @app.get("/projects", include_in_schema=False)
    @app.get("/projects/{id}", include_in_schema=False)
    @app.get("/projects/{id}/timeline", include_in_schema=False)
    @app.get("/projects/{id}/steps/{step}", include_in_schema=False)
    @app.get("/new", include_in_schema=False)
    @app.head("/new", include_in_schema=False)
    @app.get("/upload", include_in_schema=False)
    @app.get("/analytics", include_in_schema=False)
    @app.get("/notes", include_in_schema=False)
    def page(id: str | None = None, step: str | None = None):
        return FileResponse(STATIC / "index.html", media_type="text/html",
                            headers={"Cache-Control": "no-cache", "Content-Security-Policy": STUDIO_CSP.format(images="https: http:")})

    notes.install(app, base)
    from dashboard import speedcut_mcp
    from speedcut.film import openfilm_assistant, openfilm_mcp, research

    UploadToken = Annotated[str, Field(pattern=r"^upload:[a-f0-9]{32}$")]

    class McpProject(NewProject):
        src: UploadToken | None = None
        face: UploadToken | None = None
        audio: UploadToken | None = None
        script: UploadToken | None = None

    PageSize = Annotated[int, Field(ge=1, le=100)]
    Offset = Annotated[int, Field(ge=0)]
    Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    FrameTimes = Annotated[list[openfilm_assistant.Seconds], Field(min_length=1, max_length=3)]

    def mcp_projects(limit: PageSize = 25, offset: Offset = 0):
        rows = all_projects()
        return {"projects": rows[offset:offset + limit], "total": len(rows)}

    def mcp_project(id: str):
        item = project(id)
        result = data.summary(item)
        return {**result, "url": f"/projects/{id}", "deliverables": deliverables(id),
                "events": [event for event in data.recent(item, 20) if event.get("type") in {"step_progress", "error"}]}

    def mcp_new_project(body: McpProject):
        for link in (body.link, body.source_url):
            if link:
                try:
                    url = urlsplit(link.strip())
                    host = url.hostname or ""
                    if (url.scheme != "https" or url.username or url.port not in {None, 443}
                            or not any(host == root or host.endswith("." + root) for root in research.HOSTS)):
                        raise ValueError
                except ValueError:
                    raise HTTPException(422, "YouTube, 인스타그램 또는 틱톡의 HTTPS 링크를 입력해 주세요.") from None
        return new_project(body)

    def mcp_source_info(token: openfilm_assistant.Token):
        return youtube_preview_info(token)

    def mcp_timeline(id: str):
        return openfilm_mcp.project_tool(studio.open_project(id, register=False), openfilm_mcp.READ, {})

    def mcp_frames(id: str, seconds: FrameTimes):
        item = studio.open_project(id, register=False)
        value = openfilm_mcp.project_tool(item, openfilm_mcp.LOOK, {"target": [f"{at:.3f}" for at in seconds]})
        return speedcut_mcp.Content(value["content"], value.get("isError", False))

    def mcp_edit(id: str, revision: Revision, plan: openfilm_assistant.Plan):
        item = studio.open_project(id, register=False)
        return openfilm_mcp.project_tool(item, openfilm_mcp.EDIT, plan.model_dump(), expected=revision)

    def mcp_render(id: str, revision: Revision):
        return studio.render_project(id, revision)

    async def mcp_account(request: Request):
        return getattr(request.state, "user", None)

    T = speedcut_mcp.Tool
    speedcut_mcp.install(app, [
        T("list_ideas", "설정한 주제의 소재와 제작 대기 상태를 읽습니다.", idea_list),
        T("discover_ideas", "카테고리의 새 소재를 조사하는 작업을 시작합니다.", idea_discover, "edit"),
        T("produce_ideas", "기획 소재 또는 경쟁 영상의 새 관점을 선택해 제작 대기열에 넣습니다.", idea_generate, "edit"),
        T("list_competitors", "등록된 경쟁 채널과 최근 영상의 성과를 읽습니다.", competitor_list),
        T("add_competitor", "공개 YouTube 채널을 경쟁 채널로 등록합니다.", competitor_add, "edit"),
        T("refresh_competitors", "등록된 경쟁 채널의 데이터를 갱신합니다.", competitor_refresh, "edit"),
        T("competitor_report", "경쟁 채널의 최근 영상·라이브·댓글 및 내 채널 비교를 읽습니다.", competitor_analysis),
        T("collect_competitor_report", "경쟁 채널과 내 채널의 비교 자료·댓글을 수집합니다.", competitor_analyze, "edit"),
        T("write_competitor_guide", "수집한 경쟁 채널 데이터로 제작 가이드를 생성합니다. 결과는 competitor_report에서 읽습니다.", write_competitor_guide, "edit"),
        T("list_projects", "최근 프로젝트와 작업 상태를 조회합니다.", mcp_projects),
        T("project_status", "프로젝트의 현재 단계, 결과물 경로, 최근 상태를 조회합니다.", mcp_project),
        T("job_status", "작업을 시작한 도구가 반환한 job ID로 진행 기록과 종료 결과를 읽습니다.", job_status),
        T("production_options", "영상 제작의 기본값과 길이 옵션을 읽습니다.", film_options),
        T("film_styles", "영상 스타일과 사용할 수 있는 음성 목록을 읽습니다.", film_styles),
        T("prepare_youtube_source", "사용 권한이 있는 유튜브 영상의 편집 미리보기를 준비합니다.", youtube_preview, "edit"),
        T("youtube_source_info", "미리보기 작업이 끝난 뒤 원본 길이와 프로젝트 입력 정보를 읽습니다.", mcp_source_info),
        T("create_project", "애니메이션·실사 쇼츠·롱폼·자동 제작 프로젝트를 시작합니다. 파일 입력은 /mcp/media가 반환한 upload: 토큰을 사용합니다.", mcp_new_project, "edit"),
        T("approve_film_stage", "대기 중인 제작 단계를 승인해 다음 단계로 진행합니다.", film_approve, "edit"),
        T("redo_film_stage", "자료 조사·대본·음성·보조 화면 중 지정한 단계를 다시 제작합니다.", film_redo, "edit"),
        T("revise_film", "수정 요청으로 영상 제작을 다시 실행합니다.", film_revise, "edit"),
        T("stop_project", "지정한 프로젝트에서 실행 중인 작업을 중단합니다.", stop_project, "edit"),
        T("resume_project", "중단한 프로젝트를 저장된 단계에서 재개합니다.", resume, "edit"),
        T("approve_rough_cut", "롱폼 또는 기존 영상 편집의 가편집을 승인합니다.", approve, "edit"),
        T("plan_shorts_from_longform", "완성한 본편에서 쇼츠 후보를 찾습니다.", plan_shorts, "edit"),
        T("render_shorts_from_longform", "본편에서 선택한 쇼츠 후보를 렌더합니다.", render_shorts, "edit"),
        T("openfilm_timeline", "프로젝트의 OpenFilm 트랙, 자막, 클립 시간과 편집 리비전을 읽습니다.", mcp_timeline),
        T("openfilm_frames", "OpenFilm에서 지정한 시각의 실제 영상 프레임을 봅니다.", mcp_frames),
        T("openfilm_edit", "읽은 리비전을 기준으로 실제 OpenFilm 타임라인을 편집합니다. cut은 전체 구간을 덜어내고 싱크를 맞춥니다.", mcp_edit, "edit"),
        T("openfilm_render", "지정한 리비전의 OpenFilm 편집본을 최종 MP4로 렌더합니다.", mcp_render, "edit"),
        T("upload_queue", "업로드 가능한 영상과 유튜브 업로드 상태를 읽습니다.", publish_list),
        T("save_youtube_draft", "영상 제목과 설명, 태그, 공개 범위 초안을 저장합니다.", youtube_draft, "edit"),
        T("youtube_upload", "승인된 게시 키로 완성 영상을 내 유튜브 채널에 업로드합니다. 기본 공개 범위는 비공개입니다.", youtube_upload, "publish"),
        T("youtube_update", "이미 올린 영상의 제목, 설명 및 공개 범위를 유튜브에 반영합니다.", youtube_update, "publish"),
        T("video_share_status", "완성 영상의 외부 공유 링크 상태를 읽습니다.", video_share),
        T("set_video_share", "완성 영상의 외부 공유 링크를 생성하거나 해제합니다.", set_video_share, "publish"),
        T("channel_analytics", "내 채널의 성과 추이와 저장된 분석 보고서를 읽습니다.", analytics_view),
        T("refresh_analytics", "내 유튜브 채널의 최신 지표를 수집합니다.", analytics_refresh, "edit"),
        T("video_metrics", "업로드된 영상별 조회수, 좋아요, 댓글 수를 읽습니다.", publish_stats),
    ], mcp_account, _same_origin, enabled=login_required, upload=upload)

    if STATIC.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def _edit_preset_catalog(id: str | None, keys, selection: dict, *, recommendations=False) -> dict:
    rows = []
    for key in keys:
        entry = edit_style.PACKS[key].document()
        rows.append({**entry, "key": key, "name": entry["name_ko"], "available": True,
                     "color": entry["tokens"]["border_accent"], "panel": entry["tokens"]["bg_panel"],
                     "preview": f"/api/presets/image/{id}/{key}" if id else None})
    return {"presets": rows, "selection": selection, "recommendations": recommendations,
            "colors": [{"key": key, "name": row[0], "color": row[2]} for key, row in edit_style.COLORS.items()],
            "accents": edit_style.ACCENTS, "fonts": {key: row[0] for key, row in edit_style.FONTS_BY_NAME.items()}}


def _preset(key: str) -> dict:
    palette = PALETTES.get(key)
    return {"key": key, "name": PRESETS[key], "available": palette is not None,
            "color": palette.accent if palette else "#e6b865",
            "panel": palette.panel if palette else "#3d2b1a"}


def _login_page(message: str) -> str:
    from html import escape

    note = f'<p class="err">{escape(message)}</p>' if message else ""
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SpeedCut 로그인</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f5f7;font-family:system-ui,-apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;color:#1d2330}}
form{{background:#fff;padding:32px 28px;border-radius:16px;box-shadow:0 6px 30px rgba(20,30,60,.08);width:min(340px,calc(100vw - 32px));box-sizing:border-box}}
h1{{margin:0 0 4px;font-size:22px}} p{{margin:0 0 20px;color:#6b7280;font-size:14px}}
label{{display:block;font-size:13px;color:#4b5563;margin:12px 0 6px}}
input{{width:100%;box-sizing:border-box;padding:11px 12px;border:1px solid #d6d9e0;border-radius:10px;font-size:15px}}
button{{margin-top:20px;width:100%;padding:12px;border:0;border-radius:10px;background:#d39a12;color:#fff;font-size:15px;font-weight:600;cursor:pointer}}
.err{{color:#c0392b;margin:12px 0 0}}
</style></head><body><form method="post" action="/login">
<h1>SpeedCut</h1><p>스피드컷 대시보드에 로그인합니다.</p>
<label for="user">아이디</label><input id="user" name="user" autocomplete="username" required>
<label for="password">비밀번호</label><input id="password" name="password" type="password" autocomplete="current-password" required>
{note}<button type="submit">로그인</button></form></body></html>"""


def _sse(name: str, payload: dict, offset: int | None = None) -> str:
    pointer = f"id: {offset}\n" if offset is not None else ""
    return f"{pointer}event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def serve(port: int, *, open_browser: bool = True) -> None:
    import uvicorn

    if not 1 <= port <= 65535:
        raise ProjectError("포트는 1–65535 범위로 지정해 주세요.")
    if not (STATIC / "index.html").is_file():
        raise ProjectError("대시보드 빌드가 없습니다. dashboard에서 npm run build를 실행해 주세요.")
    if open_browser:
        Timer(0.6, webbrowser.open, args=(f"http://127.0.0.1:{port}",)).start()
    host = os.environ.get("SPEEDCUT_HOST", "127.0.0.1")
    if host not in {"127.0.0.1", "localhost"} and not db.enabled():
        raise ProjectError("밖에서 접속하게 열려면 로그인 DB(SPEEDCUT_DATABASE_URL)를 설정해 주세요.")
    uvicorn.run(create_app(), host=host, port=port, access_log=False, proxy_headers=False)
