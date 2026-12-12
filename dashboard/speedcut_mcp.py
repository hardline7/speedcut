"""The authenticated SpeedCut tool catalog over stateless MCP Streamable HTTP."""
from __future__ import annotations

from dataclasses import dataclass, field
from inspect import Parameter, signature
import json
import logging
import re
import secrets
from typing import Annotated, Callable, Literal, get_type_hints
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model
from starlette.concurrency import run_in_threadpool

from speedcut import ai_pc, auth, db
from speedcut.project import ProjectError

Permission = Literal["read", "edit", "publish"]
PERMISSIONS = {"read": 0, "edit": 1, "publish": 2}
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26")
TOKEN = re.compile(r"scm_[A-Za-z0-9_-]{43}")
KEY_ID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
LOG = logging.getLogger(__name__)
MEDIA_LIMIT = 2 * 1024 ** 3


class KeyRequest(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    permission: Permission = "read"


@dataclass(frozen=True)
class Content:
    parts: list[dict]
    error: bool = False


@dataclass
class Tool:
    name: str
    description: str
    handle: Callable
    permission: Permission = "read"
    args: type[BaseModel] = field(init=False)

    def __post_init__(self):
        hints = get_type_hints(self.handle, include_extras=True)
        params = {name: (hints[name], ... if param.default is Parameter.empty else param.default)
                  for name, param in signature(self.handle).parameters.items()}
        self.args = create_model(self.name, __config__=ConfigDict(extra="forbid"), **params)

    def manifest(self):
        return {"name": self.name, "description": self.description, "inputSchema": self.args.model_json_schema(),
                "annotations": {"readOnlyHint": self.permission == "read",
                                "destructiveHint": self.permission != "read", "openWorldHint": self.permission == "publish"}}


def lookup(secret: str):
    if not TOKEN.fullmatch(secret):
        return None
    with db.connect() as conn:
        return conn.execute(
            "SELECT u.name, k.permission FROM mcp_tokens k JOIN users u ON u.id = k.user_id "
            "WHERE k.token_hash = %s AND k.revoked_at IS NULL AND k.expires_at > now() "
            "AND NOT u.disabled AND u.pw_changed_at <= k.created_at", (auth._token_hash(secret),)
        ).fetchone()


def _key_rows(user):
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT k.id, k.label, k.permission, k.expires_at FROM mcp_tokens k JOIN users u ON u.id = k.user_id "
            "WHERE u.name = %s AND k.revoked_at IS NULL AND k.expires_at > now() AND u.pw_changed_at <= k.created_at "
            "ORDER BY k.created_at DESC", (user,)
        ).fetchall()
    return [{"id": key, "label": label, "permission": permission, "expires_at": expires.isoformat()}
            for key, label, permission, expires in rows]


def _new_key(user, label, permission):
    secret = "scm_" + secrets.token_urlsafe(32)
    with db.connect() as conn:
        row = conn.execute(
            "INSERT INTO mcp_tokens (id, token_hash, user_id, label, permission, expires_at) "
            "SELECT %s, %s, id, %s, %s, now() + interval '90 days' FROM users WHERE name = %s AND NOT disabled "
            "RETURNING id, expires_at", (uuid4().hex, auth._token_hash(secret), label, permission, user),
        ).fetchone()
    if not row:
        raise HTTPException(401, "로그인이 필요합니다.")
    auth.audit("mcp.key.create", user=user, detail={"key": row[0], "permission": permission})
    return {"id": row[0], "token": secret, "expires_at": row[1].isoformat()}


def _revoke_key(user, key):
    with db.connect() as conn:
        conn.execute(
            "UPDATE mcp_tokens k SET revoked_at = now() FROM users u "
            "WHERE k.user_id = u.id AND u.name = %s AND k.id = %s AND k.revoked_at IS NULL", (user, key),
        )
    auth.audit("mcp.key.revoke", user=user, detail={"key": key})


def _text_result(value, *, error=False):
    if isinstance(value, Content):
        return {"content": value.parts, "isError": value.error}
    if isinstance(value, JSONResponse):
        value = json.loads(value.body)
    value = jsonable_encoder(value)
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    result = {"content": [{"type": "text", "text": text}], "isError": error}
    if isinstance(value, dict) and not error:
        result["structuredContent"] = value
    return result


def install(app, tools, session_user, same_origin, *, enabled, upload):
    catalog = {tool.name: tool for tool in tools}
    private = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

    async def account(request):
        user = await session_user(request) if enabled else None
        if not user:
            raise HTTPException(401, "스튜디오에 로그인한 뒤 MCP 연결 키를 만드세요.")
        return user

    @app.get("/api/mcp/keys", include_in_schema=False)
    async def keys(request: Request):
        if not enabled:
            return {"enabled": False, "keys": []}
        user = await account(request)
        return JSONResponse({"enabled": True, "keys": await run_in_threadpool(_key_rows, user)}, headers=private)

    @app.post("/api/mcp/keys", status_code=201, include_in_schema=False)
    async def create_key(request: Request, body: KeyRequest):
        user = await account(request)
        label = body.label.strip()
        if not label:
            raise HTTPException(422, "연결 이름을 적어 주세요.")
        value = await run_in_threadpool(_new_key, user, label, body.permission)
        return JSONResponse(value, status_code=201, headers=private)

    @app.post("/api/mcp/keys/{key}/revoke", include_in_schema=False)
    async def revoke_key(request: Request, key: KEY_ID):
        await run_in_threadpool(_revoke_key, await account(request), key)
        return {"revoked": True}

    async def authorize(request):
        if not same_origin(request):
            raise HTTPException(403, headers=private)
        scheme, _, secret = request.headers.get("authorization", "").partition(" ")
        identity = await run_in_threadpool(lookup, secret) if enabled and scheme.lower() == "bearer" else None
        if not identity:
            raise HTTPException(401, headers={**private, "WWW-Authenticate": 'Bearer realm="SpeedCut"'})
        return identity

    @app.post("/mcp/media", include_in_schema=False)
    async def media(request: Request, filename: str = ""):
        user, permission = await authorize(request)
        if permission == "read":
            raise HTTPException(403, "제작·편집 권한이 있는 연결 키가 필요합니다.")
        if request.headers.get("content-type", "").lower() != "application/octet-stream":
            raise HTTPException(415, "파일 형식은 application/octet-stream을 사용하세요.")
        length = request.headers.get("content-length", "")
        if not re.fullmatch(r"[0-9]{1,12}", length):
            raise HTTPException(411, "파일 크기(Content-Length)를 보내 주세요.")
        if not 0 < int(length) <= MEDIA_LIMIT:
            raise HTTPException(413, "파일은 2GB 이하여야 합니다.")
        if not filename or len(filename) > 200:
            raise HTTPException(422, "파일명을 확인해 주세요.")
        value = await upload(request, filename)
        await run_in_threadpool(auth.audit, "mcp.media.upload", user=user, detail={"bytes": int(length)})
        return JSONResponse(value, status_code=201, headers=private)

    @app.api_route("/mcp", methods=["GET", "POST", "DELETE"], include_in_schema=False)
    async def mcp(request: Request):
        identity = await authorize(request)
        if request.method != "POST":
            return Response(status_code=405, headers={**private, "Allow": "POST"})
        version = request.headers.get("mcp-protocol-version")
        if version is not None and version not in PROTOCOLS:
            return Response(status_code=400, headers=private)
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            return Response(status_code=415, headers=private)

        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > 256 * 1024:
                return Response(status_code=413, headers=private)
            payload.extend(chunk)
        try:
            message = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            message = None
            parse_error = True
        else:
            parse_error = False

        def reply(*, result=None, error=None, msg_id=None, status=200):
            content = {"error": {"code": error[0], "message": error[1]}} if error else {"result": result}
            return JSONResponse({"jsonrpc": "2.0", "id": msg_id, **content}, status_code=status, headers=private)

        if parse_error:
            return reply(error=(-32700, "잘못된 JSON입니다."), status=400)
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)):
            return reply(error=(-32600, "잘못된 MCP 요청입니다."), status=400)
        method, msg_id = message["method"], message.get("id")
        if "id" not in message:
            return Response(status_code=202, headers=private)
        if type(msg_id) not in (int, str):
            return reply(error=(-32600, "요청 ID를 확인해 주세요."), status=400)
        params = message.get("params", {})
        if not isinstance(params, dict):
            return reply(error=(-32602, "도구 입력을 확인해 주세요."), msg_id=msg_id)

        def allowed(tool):
            return PERMISSIONS[identity[1]] >= PERMISSIONS[tool.permission]

        if method == "initialize":
            requested = params.get("protocolVersion")
            return reply(result={"protocolVersion": requested if requested in PROTOCOLS else PROTOCOLS[0],
                                 "serverInfo": {"name": "speedcut", "version": "1.0.0"},
                                 "capabilities": {"tools": {}},
                                 "instructions": "작업을 시작하면 반환된 job ID를 job_status로 확인하세요. "
                                                 "OpenFilm 편집이나 렌더 전에 현재 프로젝트의 타임라인과 revision을 확인하세요."},
                         msg_id=msg_id)
        if method == "ping":
            return reply(result={}, msg_id=msg_id)
        if method == "tools/list":
            return reply(result={"tools": [tool.manifest() for tool in tools if allowed(tool)]}, msg_id=msg_id)
        if method != "tools/call":
            return reply(error=(-32601, "지원하지 않는 MCP 메서드입니다."), msg_id=msg_id)
        name = params.get("name")
        tool = catalog.get(name) if isinstance(name, str) else None
        if tool is None or not allowed(tool):
            return reply(error=(-32602, "이 연결 키로 사용할 수 없는 도구입니다."), msg_id=msg_id)

        try:
            args = tool.args.model_validate(params.get("arguments", {}))
            actor = ai_pc.ACTOR.set(identity[0])
            try:
                value = await run_in_threadpool(tool.handle, **dict(args))
            finally:
                ai_pc.ACTOR.reset(actor)
            result = _text_result(value)
        except ValidationError as error:
            fields = [".".join(map(str, row["loc"])) for row in error.errors()[:5]]
            result = _text_result({"error": "입력값을 확인해 주세요.", "fields": fields}, error=True)
        except (HTTPException, ProjectError) as error:
            result = _text_result({"error": error.detail if isinstance(error, HTTPException) else str(error)}, error=True)
        except Exception:
            LOG.exception("SpeedCut MCP tool failed: %s", tool.name)
            result = _text_result({"error": "스피드컷에서 도구 실행을 완료하지 못했습니다."}, error=True)
        if tool.permission != "read":
            await run_in_threadpool(auth.audit, "mcp.tool", user=identity[0],
                                    detail={"tool": tool.name, "ok": not result.get("isError")})
        return reply(result=result, msg_id=msg_id)
