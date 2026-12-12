"""Short-lived, single-project handoff to the browser PC's Concat launcher."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import secrets
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from dashboard import data
from speedcut.film import concat_footage, concat_sync
from speedcut.project import ProjectError, data_hash

PREFIX = "/api/concat-local/"
ROUTES = {PREFIX + name for name in ("claim", "receive", "result", "sync")}
PRIVATE = {"Cache-Control": "private, no-store"}


class Open(BaseModel):
    version: str = Field(pattern=r"^[a-f0-9]{32}$")


class Result(BaseModel):
    sync: bool = False
    status: Literal["opened", "background", "missing", "failed", "cancelled"]


@dataclass
class Launch:
    owner: str
    project: str
    version: str
    key: bytes
    expires: float
    status: str = "waiting"
    sync: bool = False
    previous: str | None = None
    error: str = ""


def digest(token):
    return sha256(token.encode()).digest()


def install(app, project, delivery):
    lock = Lock()
    launches: dict[str, Launch] = {}
    prefix = "/api/projects/{id}/concat/local"

    def clean():
        now = monotonic()
        for handle in [k for k, row in launches.items() if row.expires <= now]:
            del launches[handle]

    def archive(id, version):
        item = project(id)
        path = data.inside_file(item.root, concat_footage.directory(item) / version / "edit.zip")
        if not path:
            raise HTTPException(404, "이 버전의 편집 파일을 찾지 못했습니다.")
        return path

    def find(request, states):
        clean()
        method, _, token = request.headers.get("authorization", "").partition(" ")
        if method.lower() == "bearer" and len(token) == 43:
            key = digest(token)
            for row in launches.values():
                if row.status in states and secrets.compare_digest(row.key, key):
                    return row
        raise HTTPException(401, "연결 시간이 지났습니다. 다시 열어 주세요.")

    @app.get("/api/concat-local/windows")
    def download():
        return FileResponse(Path(__file__).with_name("bin") / "SpeedCutConcat.exe", filename="SpeedCutConcat.exe",
                            media_type="application/octet-stream", headers=PRIVATE)

    @app.post(prefix)
    def begin(id: str, body: Open, request: Request, response: Response):
        if not request.state.user:
            raise HTTPException(403, "로그인한 스피드컷에서 사용할 수 있습니다.")
        archive(id, body.version)
        handle, code = uuid4().hex, secrets.token_urlsafe(32)
        with lock:
            clean()
            for row in launches.values():
                if row.owner == request.state.user and row.project == id and row.status == "waiting":
                    row.status = "cancelled"
            launches[handle] = Launch(request.state.user, id, body.version, digest(code), monotonic()+120)
        response.headers.update(PRIVATE)
        return {"id": handle, "code": code}

    @app.get(prefix + "/{handle}")
    def status(id: str, handle: str, request: Request, response: Response):
        with lock:
            clean()
            row = launches.get(handle)
            if not row or row.project != id or row.owner != request.state.user:
                raise HTTPException(404, "열기 요청이 만료됐습니다. 다시 열어 주세요.")
            response.headers.update(PRIVATE)
            return {"status": row.status, "sync": row.sync}

    @app.post(PREFIX + "claim")
    def claim(request: Request, response: Response):
        with lock:
            row = find(request, {"waiting"})
            secret = secrets.token_urlsafe(32)
            row.key, row.expires, row.status = digest(secret), monotonic()+900, "starting"
            response.headers.update(PRIVATE)
            root = concat_sync.folder(project(row.project), row.version, data_hash(row.owner))
            row.previous = (concat_sync.latest(root) or {}).get("revision")
            return {"project": row.project, "version": row.version, "secret": secret}

    @app.post(PREFIX + "receive")
    def receive(request: Request):
        with lock:
            row = find(request, {"starting"})
            row.status = "downloading"
        return FileResponse(archive(row.project, row.version), media_type="application/zip", headers=PRIVATE)

    @app.post(PREFIX + "result")
    def result(request: Request, body: Result):
        with lock:
            row = find(request, {"starting", "downloading"})
            row.sync = body.sync and body.status in {"opened", "background"}
            row.status, row.expires = body.status, monotonic() + (12 * 3600 if row.sync else 120)
            if row.sync:
                for old in launches.values():
                    if old is not row and (old.owner, old.project, old.version) == (row.owner, row.project, row.version):
                        old.sync = False
        return {"ok": True}

    @app.get(prefix)
    def drafts(id: str, request: Request, response: Response):
        item = project(id)
        response.headers.update(PRIVATE)
        if not request.state.user:
            return {}
        editor = data_hash(request.state.user)
        result = {}
        with lock:
            clean()
            for version in concat_footage.versions(item):
                key = version["version"]
                saved = concat_sync.latest(concat_sync.folder(item, key, editor))
                if saved:
                    result[key] = {**saved, "supported": delivery.supported(version["worker"])}
            for row in launches.values():
                if row.owner == request.state.user and row.project == id and row.sync:
                    result.setdefault(row.version, {}).update(error=row.error)
        return result

    def store(row, raw):
        with lock:
            if not row.sync or row.expires <= monotonic():
                raise HTTPException(401)
            item = project(row.project)
            editor = data_hash(row.owner)
            root = concat_sync.folder(item, row.version, editor)
            try:
                doc = json.loads(raw)
                if doc == {"unsupported": True}:
                    raise ProjectError("새 외부 파일이 있습니다. 원본 파일만 사용한 편집본을 저장해 주세요.")
                worker = json.loads((root.parents[1] / "version.json").read_text())["worker"]
                saved = concat_sync.save(root, doc, row.previous)
            except (ProjectError, ValueError, RecursionError, UnicodeError, OSError) as exc:
                row.error = str(exc) if isinstance(exc, ProjectError) else "편집본을 확인하지 못했습니다."
                raise HTTPException(409, row.error) from exc
            if saved and not saved.get("received"):
                delivery.enqueue(worker, row.project, row.version, editor, saved["revision"])
            row.previous = (saved or {}).get("revision")
            row.error = ""
            return {"revision": row.previous}

    @app.post(PREFIX + "sync")
    async def sync(request: Request):
        with lock:
            row = find(request, {"opened", "background"})
            if not row.sync:
                raise HTTPException(401)
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 32 << 20:
                raise HTTPException(413)
            raw.extend(part)
        return await run_in_threadpool(store, row, raw)
