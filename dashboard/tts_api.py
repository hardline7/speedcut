"""External TTS and BGM APIs backed by the SpeedCut worker queue and shared keys."""

from __future__ import annotations

import asyncio
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import secrets
import shutil
import tarfile
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask

from speedcut import auth, db, renderq
from speedcut.film import music, voicestudio
from speedcut.project import atomic_text, json_text

BASE = "/api/tts/v1"
BGM_BASE = "/api/bgm/v1"
KEYS = "/api/tts/keys"
PUBLIC_PATH = re.compile(r"/api/(?:tts/v1/voices|(?:tts|bgm)/v1/jobs(?:/[^/]+(?:/audio)?)?)/?")
TOKEN = re.compile(r"sctts_[A-Za-z0-9_-]{43}")
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
MAX_TEXT = 1000
MAX_BODY = 16 * 1024
MAX_AUDIO = 24 * 1024 * 1024
MAX_PENDING = 5
MAX_DAILY = 120
BGM_MAX_AUDIO = 256 * 1024 * 1024
BGM_MAX_PENDING = 1
BGM_MAX_DAILY = 12
INSTRUMENTAL = ". Instrumental background music only. No singing or spoken words."
LIFETIME = "interval '24 hours'"
router = APIRouter()


class JobInput(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    voice: str | None = Field(default=None, max_length=67)


class KeyInput(BaseModel):
    label: str = Field(min_length=1, max_length=60)


class BgmInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prompt: str = Field(min_length=1, max_length=500 - len(INSTRUMENTAL))
    duration: int = Field(default=30, ge=15, le=600)
    bpm: int | None = Field(default=None, ge=30, le=300)
    seed: int = Field(default=-1, ge=-1, le=2**32 - 1)


def _digest(token: str) -> bytes:
    return sha256(token.encode("ascii")).digest()


def _key_for(header: str) -> str | None:
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not TOKEN.fullmatch(token):
        return None
    with db.connect() as conn:
        row = conn.execute(
            "SELECT k.id FROM tts_api_keys k JOIN users u ON u.id = k.user_id "
            "WHERE k.token_hash = %s AND k.revoked_at IS NULL AND NOT u.disabled",
            (_digest(token),),
        ).fetchone()
    return row[0] if row else None


async def authorize(request: Request, call_next):
    if not renderq.enabled():
        return JSONResponse({"detail": "SpeedCut 오디오 API를 사용할 수 없습니다."}, 503, headers=HEADERS)
    key = await asyncio.to_thread(_key_for, request.headers.get("authorization", ""))
    if not key:
        return JSONResponse({"detail": "유효한 TTS API 키가 필요합니다."}, 401,
                            headers={**HEADERS, "WWW-Authenticate": 'Bearer realm="SpeedCut TTS"'})
    request.state.tts_key = key
    response = await call_next(request)
    response.headers.update(HEADERS)
    return response


@router.get(KEYS)
def list_keys(request: Request):
    if not renderq.enabled():
        return JSONResponse({"enabled": False, "keys": []}, headers=HEADERS)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT k.id, k.label, k.created_at FROM tts_api_keys k JOIN users u ON u.id = k.user_id "
            "WHERE u.name = %s AND k.revoked_at IS NULL ORDER BY k.created_at DESC",
            (request.state.user,),
        ).fetchall()
    return JSONResponse({"enabled": True, "keys": [
        {"id": id_, "label": label, "created_at": created.isoformat()} for id_, label, created in rows
    ]}, headers=HEADERS)


def issue_key(user: str, label: str) -> dict:
    if not renderq.enabled():
        raise HTTPException(503, "Voice Studio API를 사용할 수 없습니다.")
    label = label.strip()
    if not label or "\x00" in label:
        raise HTTPException(422, "연결 이름을 입력해 주세요.")
    id_, token = uuid4().hex, "sctts_" + secrets.token_urlsafe(32)
    with db.connect() as conn:
        row = conn.execute(
            "INSERT INTO tts_api_keys (id, token_hash, user_id, label) "
            "SELECT %s, %s, id, %s FROM users WHERE name = %s AND NOT disabled RETURNING id",
            (id_, _digest(token), label, user),
        ).fetchone()
    if not row:
        raise HTTPException(403, "키를 만들 수 없습니다.")
    auth.audit("tts.key.issue", user=user, detail={"id": id_})
    return {"id": id_, "token": token, "label": label}


@router.post(KEYS, status_code=201)
def create_key(request: Request, body: KeyInput):
    return JSONResponse(issue_key(request.state.user, body.label), 201, headers=HEADERS)


@router.post(KEYS + "/{key_id}/revoke")
def revoke_key(request: Request, key_id: str):
    if not renderq.enabled():
        raise HTTPException(503, "Voice Studio API를 사용할 수 없습니다.")
    user = request.state.user
    with db.connect() as conn:
        row = conn.execute(
            "UPDATE tts_api_keys k SET revoked_at = now() FROM users u "
            "WHERE k.user_id = u.id AND u.name = %s AND k.id = %s AND k.revoked_at IS NULL RETURNING k.id",
            (user, key_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "키를 찾을 수 없습니다.")
        conn.execute(
            "UPDATE render_jobs SET status = 'cancelled', finished_at = now() "
            "WHERE tts_key_id = %s AND status = 'queued'", (key_id,),
        )
    auth.audit("tts.key.revoke", user=user, detail={"id": key_id})
    return {"ok": True}


@router.get(BASE + "/voices")
def voices():
    return {"voices": [{"id": row["id"], "name": row["name"], "default": bool(row.get("default"))}
                       for row in voicestudio.catalog()]}


def _voice_request(body: JobInput) -> dict:
    text = body.text.strip()
    if not text or "\x00" in text:
        raise HTTPException(422, "읽을 문장을 입력해 주세요.")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise HTTPException(422, "지원하는 유니코드 문자를 입력해 주세요.") from exc
    profiles = voicestudio.catalog()
    if not profiles:
        raise HTTPException(503, "Voice Studio 목소리 목록을 아직 받지 못했습니다.")
    voice = body.voice or profiles[0]["id"]
    if not voice.startswith(voicestudio.PREFIX):
        voice = voicestudio.PREFIX + voice
    profile = next((item for item in profiles if item["id"] == voice), None)
    if not profile:
        raise HTTPException(422, "등록된 Voice Studio 목소리를 선택해 주세요.")
    script = {"voice_name": profile["name"], "lines": [{"id": 1, "caption": text, "narration": text}]}
    return voicestudio.worker_request(script, voice, 1.0)


def _bgm_request(body: BgmInput) -> dict:
    try:
        body.prompt.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise HTTPException(422, "지원하는 유니코드 문자를 입력해 주세요.") from exc
    if "\x00" in body.prompt:
        raise HTTPException(422, "음악 설명을 확인해 주세요.")
    return {"caption": body.prompt.rstrip(". ") + INSTRUMENTAL, "lyrics": music.STRUCTURE,
            "duration": body.duration, "bpm": body.bpm, "seed": body.seed, "mood": "API",
            "turn_at": round(body.duration * .6, 1)}


def _enqueue(key: str, kind: str, payload: dict) -> str:
    music_job = kind == "music"
    max_daily = BGM_MAX_DAILY if music_job else MAX_DAILY
    max_pending = BGM_MAX_PENDING if music_job else MAX_PENDING
    id_ = uuid4().hex
    output = renderq.job_dir(id_)
    try:
        with db.connect() as conn:
            # Serialize submissions for the same key, including simultaneous calls from multiple servers.
            if not conn.execute("SELECT id FROM tts_api_keys WHERE id = %s AND revoked_at IS NULL FOR UPDATE",
                                (key,)).fetchone():
                raise HTTPException(401, "유효한 TTS API 키가 필요합니다.")
            recent, pending = conn.execute(
                "SELECT count(*), count(*) FILTER (WHERE status IN ('queued', 'claimed')) FROM render_jobs "
                f"WHERE tts_key_id = %s AND kind = %s AND created_at > now() - {LIFETIME}", (key, kind),
            ).fetchone()
            if recent >= max_daily or pending >= max_pending:
                raise HTTPException(429, f"이 키의 {'BGM' if music_job else '음성'} 요청 한도에 도달했습니다.",
                                    headers={"Retry-After": "60"})
            with TemporaryDirectory(prefix="speedcut-audio-") as folder:
                source = Path(folder)
                atomic_text(source / "request.json", json_text(payload))
                renderq.pack(source, output / "input.tar.gz")
            conn.execute(
                "INSERT INTO render_jobs (id, project, kind, lead, tts_key_id) VALUES (%s, %s, %s, %s, %s)",
                (id_, ("bgm-" if music_job else "tts-") + id_, kind, "acestep" if music_job else "voicestudio", key),
            )
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise
    return id_


async def _json_input(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "application/json 요청이 필요합니다.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "요청이 너무 큽니다.")
        raw.extend(chunk)
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "올바른 JSON이 필요합니다.") from exc


def _submitted(base: str, id_: str):
    path = f"{base}/jobs/{id_}"
    return JSONResponse({"id": id_, "status": "queued", "status_url": path, "audio_url": path + "/audio"},
                        202, headers={"Location": path, "Retry-After": "3"})


@router.post(BASE + "/jobs", status_code=202)
async def create_job(request: Request):
    raw = await _json_input(request)
    try:
        body = JobInput.model_validate(raw)
    except ValueError as exc:
        raise HTTPException(422, f"text는 {MAX_TEXT}자 이하여야 합니다.") from exc
    id_ = await asyncio.to_thread(lambda: _enqueue(request.state.tts_key, "voice", _voice_request(body)))
    return _submitted(BASE, id_)


@router.post(BGM_BASE + "/jobs", status_code=202)
async def create_bgm_job(request: Request):
    raw = await _json_input(request)
    try:
        body = BgmInput.model_validate(raw)
    except ValueError as exc:
        raise HTTPException(422, "음악 설명(prompt), 길이(duration 15~600초), BPM 또는 seed를 확인해 주세요.") from exc
    id_ = await asyncio.to_thread(_enqueue, request.state.tts_key, "music", _bgm_request(body))
    return _submitted(BGM_BASE, id_)


def _lookup(key: str, id_: str, kind: str, base: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT status, created_at, finished_at FROM render_jobs "
            f"WHERE tts_key_id = %s AND id = %s AND kind = %s AND created_at > now() - {LIFETIME}", (key, id_, kind),
        ).fetchone()
    if not row:
        raise HTTPException(404, "오디오 작업을 찾을 수 없습니다.")
    status, created, finished = row
    result = {"id": id_, "status": status, "created_at": created.isoformat(),
              "finished_at": finished.isoformat() if finished else None,
              "audio_url": f"{base}/jobs/{id_}/audio" if status == "done" else None}
    if status == "failed":
        result["error"] = ("ACE-Step에서 배경 음악을 만들지 못했습니다." if kind == "music"
                           else "Voice Studio에서 음성을 만들지 못했습니다.")
    return result


def _status(job):
    headers = {"Retry-After": "3"} if job["status"] in {"queued", "claimed"} else None
    return JSONResponse(job, headers=headers)


@router.get(BASE + "/jobs/{id_}")
def job_status(request: Request, id_: str):
    return _status(_lookup(request.state.tts_key, id_, "voice", BASE))


@router.get(BGM_BASE + "/jobs/{id_}")
def bgm_status(request: Request, id_: str):
    return _status(_lookup(request.state.tts_key, id_, "music", BGM_BASE))


@router.get(BASE + "/jobs/{id_}/audio")
def audio(request: Request, id_: str):
    job = _lookup(request.state.tts_key, id_, "voice", BASE)
    if job["status"] != "done":
        raise HTTPException(409, "다운로드할 음성이 준비되지 않았습니다.")
    try:
        with tarfile.open(renderq.job_dir(id_) / "result.tar.gz", "r:gz") as result:
            member = result.getmember("1.wav")
            if not member.isfile() or not 12 <= member.size <= MAX_AUDIO:
                raise ValueError("Invalid WAV archive member")
            with result.extractfile(member) as source:
                wav = source.read()
            if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
                raise ValueError("Invalid WAV header")
    except (OSError, EOFError, tarfile.TarError, KeyError, ValueError) as exc:
        raise HTTPException(502, "음성 결과 파일을 읽을 수 없습니다.") from exc
    return Response(wav, media_type="audio/wav",
                    headers={"Content-Disposition": 'attachment; filename="speedcut-tts.wav"'})


@router.get(BGM_BASE + "/jobs/{id_}/audio")
def bgm_audio(request: Request, id_: str):
    job = _lookup(request.state.tts_key, id_, "music", BGM_BASE)
    if job["status"] != "done":
        raise HTTPException(409, "다운로드할 배경 음악이 준비되지 않았습니다.")
    archive = None
    try:
        archive = tarfile.open(renderq.job_dir(id_) / "result.tar.gz", "r|gz")
        member = next((entry for entry in archive if entry.name == "track.wav"), None)
        if not member or not member.isfile() or not 12 <= member.size <= BGM_MAX_AUDIO:
            raise ValueError("Invalid BGM archive member")
        source = archive.extractfile(member)
        header = source.read(12)
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            raise ValueError("Invalid WAV header")
    except (OSError, EOFError, tarfile.TarError, ValueError) as exc:
        if archive is not None:
            archive.close()
        raise HTTPException(502, "배경 음악 결과 파일을 읽을 수 없습니다.") from exc

    def chunks():
        try:
            yield header
            while chunk := source.read(128 * 1024):
                yield chunk
        finally:
            archive.close()

    return StreamingResponse(chunks(), media_type="audio/wav", background=BackgroundTask(archive.close),
                             headers={"Content-Length": str(member.size),
                                      "Content-Disposition": 'attachment; filename="speedcut-bgm.wav"'})


def reap_expired(stop):
    while not stop.is_set():
        try:
            with db.connect() as conn:
                expired = conn.execute(
                    "DELETE FROM render_jobs WHERE tts_key_id IS NOT NULL "
                    f"AND created_at <= now() - {LIFETIME} AND "
                    "(status <> 'claimed' OR heartbeat_at < now() - interval '30 minutes') RETURNING id",
                ).fetchall()
            for (id_,) in expired:
                shutil.rmtree(renderq.job_dir(id_), ignore_errors=True)
        except Exception:
            logging.getLogger(__name__).exception("TTS 작업 정리 실패")
        stop.wait(900)
