"""Dashboard controls and a separate, bearer-only interface for personal AI workers."""
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from speedcut import agents, ai_pc, db

router = APIRouter()
Agent = Literal["claude", "codex", "grok", "gemini"]
PREFIX = "/api/ai-pc/worker/"


class Report(BaseModel):
    installed: list[Agent] = Field(max_length=4)


class Pair(Report):
    device: str = Field(min_length=1, max_length=80)


class Inspect(BaseModel):
    previous: str = Field(default="", max_length=100)


class Activate(Pair, Inspect):
    approved: bool = False
    state: Literal["connected", "missing", "failed", "cancelled"]


class Media(BaseModel):
    task: str = Field(pattern=r"^[a-f0-9]{32}$")
    name: str = Field(max_length=80)


class Result(BaseModel):
    answer: str = Field(default="", max_length=500_000)
    error: bool = False


class Connect(BaseModel):
    worker: str
    enabled: bool


def bearer(request):
    method, _, token = request.headers.get("authorization", "").partition(" ")
    if not db.enabled() or method.lower() != "bearer" or not token or len(token) > 100:
        raise HTTPException(401, "개인 AI 워커 인증이 필요합니다.")
    return token


def worker_id(request, installed=None):
    key = ai_pc.authenticate(bearer(request), installed)
    if not key:
        raise HTTPException(401, "개인 AI 워커를 다시 연결해 주세요.")
    return key


@router.post(PREFIX + "pair")
def pair(request: Request, body: Pair, response: Response):
    token = ai_pc.pair(bearer(request), body.device, body.installed)
    if not token:
        raise HTTPException(401, "연결 코드가 만료됐거나 유효하지 않습니다.")
    response.headers["Cache-Control"] = "no-store"
    return {"token": token}


def ticket(response, result):
    response.headers["Cache-Control"] = "no-store"
    if not result:
        raise HTTPException(401, "이 연결 요청을 사용할 수 없습니다. 다시 로그인해 주세요.")
    return result


@router.post(PREFIX + "inspect")
def inspect(request: Request, body: Inspect, response: Response):
    return ticket(response, ai_pc.inspect_login(bearer(request), body.previous))


@router.post(PREFIX + "activate")
def activate(request: Request, body: Activate, response: Response):
    return ticket(response, ai_pc.activate(bearer(request), body.previous, body.device, body.installed, body.approved, body.state))


@router.post(PREFIX + "media")
def media(request: Request, body: Media):
    content = ai_pc.media(worker_id(request), body.task, body.name)
    if content is None:
        raise HTTPException(404)
    return Response(content, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.post(PREFIX + "poll")
def poll(request: Request, body: Report, busy: bool = False):
    worker = worker_id(request, body.installed)
    return {"job": None if busy else ai_pc.claim(worker)}


@router.post(PREFIX + "result/{task}")
def result(request: Request, task: str, body: Result):
    if not ai_pc.finish(worker_id(request), task, body.answer, "failed" if body.error else None):
        raise HTTPException(409, "종료된 요청입니다.")
    return {"ok": True}


def owner(request):
    if not request.state.user or not db.enabled():
        raise HTTPException(403, "로그인한 계정이 필요합니다.")
    return request.state.user


@router.get("/api/ai-pc")
def info(request: Request):
    return {"available": bool(request.state.user), "worker": ai_pc.status(request.state.user),
            "login": ai_pc.login_status(request.state.user)}


@router.get("/api/ai-pc/windows")
def windows(request: Request):
    owner(request)
    path = Path(__file__).with_name("bin") / "SpeedCutAI.exe"
    if not path.is_file():
        raise HTTPException(503, "Windows 연결 앱이 준비되지 않았습니다.")
    return FileResponse(path, filename=path.name, media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store"})


@router.post("/api/ai-pc/login/{name}")
def login(request: Request, name: Agent, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request_id = uuid4().hex
    return {"code": ai_pc.issue(owner(request), name, request_id), "request_id": request_id}


@router.delete("/api/ai-pc/login/{request_id}")
def cancel_login(request: Request, request_id: str):
    ai_pc.cancel_login(owner(request), request_id)
    return {"ok": True}


@router.post("/api/ai-pc/code")
def code(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"code": ai_pc.issue(owner(request))}


@router.delete("/api/ai-pc")
def disconnect(request: Request):
    ai_pc.revoke(owner(request))
    return {"ok": True}


@router.post("/api/ai-pc/providers/{name}")
def connect(request: Request, name: Agent, body: Connect):
    user = owner(request)
    worker = ai_pc.status(user)
    if not worker or worker["id"] != body.worker:
        raise HTTPException(409, "연결된 PC가 변경됐습니다. 새로고침해 주세요.")
    if body.enabled:
        answer = ai_pc.ask(worker, name, '다른 말 없이 JSON {"ok":true} 만 답하세요.', 90, test=True)
        if agents.parse_json(answer).get("ok") is not True:
            raise HTTPException(422, "테스트 답변을 확인하지 못했습니다. 다시 시도해 주세요.")
    ai_pc.enable(user, body.worker, name, body.enabled)
    return info(request)


@router.get("/api/ai-pc/download")
def download(request: Request):
    owner(request)
    host = request.url.netloc
    server = ("http://" if request.url.hostname in ("localhost", "127.0.0.1") else "https://") + host
    archive = BytesIO()
    with ZipFile(archive, "w") as bundle:
        source = Path(__file__).with_name("pc_worker.py").read_text(encoding="utf-8")
        bundle.writestr("speedcut_ai.py", source.replace('SERVER = ""', f"SERVER = {server!r}", 1))
        bundle.writestr("Start-AI.cmd", r"""@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
if exist "%USERPROFILE%\SPEEDCUT\engine\.venv\Scripts\python.exe" (
  "%USERPROFILE%\SPEEDCUT\engine\.venv\Scripts\python.exe" speedcut_ai.py
) else (
  where uv >nul 2>&1
  if not errorlevel 1 (
    uv run --no-project --python 3.12 speedcut_ai.py
  ) else (
    where py >nul 2>&1
    if not errorlevel 1 (py -3 speedcut_ai.py) else (python speedcut_ai.py)
  )
)
pause
""".replace("\n", "\r\n"))
    return Response(archive.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="SpeedCut-AI.zip"', "Cache-Control": "no-store"})
