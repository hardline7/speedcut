"""Private rich-text notes and the isolated editing surface."""

import asyncio
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from speedcut import db

MAX_CONTENT = 8 * 1024 * 1024
MAX_REQUEST = MAX_CONTENT + 64 * 1024
NOT_FOUND = "메모를 찾을 수 없습니다."
TOO_LARGE = "메모 한 개에 8MB까지 저장할 수 있습니다."
SUMMARY = "id, title, updated_at, revision"
EDITOR = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  @font-face { font-family: Pretendard; src: url('/api/font') format('woff2'); font-weight: 100 900; }
  html { min-height: 100%; }
  body { margin: 0; color: #151b27; background: #fff; font: 15px/1.6 Pretendard, system-ui, sans-serif; }
  #note-editor { box-sizing: border-box; min-height: 100vh; padding: 24px clamp(16px, 4vw, 40px) 80px; outline: 0; }
  #note-editor:empty::before { content: attr(data-placeholder); color: #626d7e; pointer-events: none; }
  :where(img) { max-width: 100%; object-fit: contain; vertical-align: middle; }
  :where(table) { border-collapse: collapse; }
  :where(td,th) { min-width: 2em; padding: .35em .65em; border: 1px solid #d9dee7; }
  :where(blockquote) { margin-inline: 0; padding-inline-start: 1em; border-inline-start: 3px solid #d9dee7; }
  :where(pre) { white-space: pre-wrap; overflow-wrap: anywhere; }
  :where(a) { color: #1b61ad; }
</style>
</head>
<body>
<main id="note-editor" role="textbox" aria-label="메모 내용" aria-multiline="true"
      contenteditable="true" data-placeholder="여기에 웹에서 복사한 내용을 붙여넣거나 글을 입력하세요."></main>
</body></html>"""


class NoteContent(BaseModel):
    title: str = Field(default="", max_length=120)
    html: str = Field(default="", max_length=MAX_CONTENT)


class NoteUpdate(NoteContent):
    revision: int = Field(ge=1)


@contextmanager
def _store(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE IF NOT EXISTS notes (
            owner INTEGER NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, html TEXT NOT NULL,
            updated_at TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY (owner, id)
        )""")
        yield conn


def _owner(request: Request) -> int:
    if not db.enabled():
        return 0
    name = getattr(request.state, "user", None)
    if not name:
        raise HTTPException(401, "로그인이 필요합니다.")
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM users WHERE name = %s AND NOT disabled", (name,)).fetchone()
    if row is None:
        raise HTTPException(401, "로그인이 필요합니다.")
    return row[0]


def _now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _response(value, status=200):
    return JSONResponse(value, status_code=status, headers={"Cache-Control": "no-store"})


async def _content(request, schema):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_REQUEST:
            raise HTTPException(413, TOO_LARGE)
        data.extend(chunk)
    try:
        model = schema.model_validate(json.loads(data))
        if len(model.html.encode("utf-8")) > MAX_CONTENT:
            raise HTTPException(413, TOO_LARGE)
    except (ValidationError, ValueError) as error:
        raise HTTPException(422, "메모 내용을 확인해 주세요.") from error
    return model


def install(app: FastAPI, home: Path):
    path = home / "user_memory" / "notes" / "ideas.sqlite3"

    @app.get("/notes/editor", include_in_schema=False)
    def editor():
        return HTMLResponse(EDITOR, headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'none'; img-src https: http: data:; style-src 'unsafe-inline'; font-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-same-origin"
            ),
        })

    @app.get("/api/notes")
    def note_list(request: Request):
        owner = _owner(request)
        with _store(path) as conn:
            rows = conn.execute(f"SELECT {SUMMARY} FROM notes WHERE owner=? ORDER BY updated_at DESC, id", (owner,))
            return _response({"notes": [dict(row) for row in rows]})

    @app.get("/api/notes/{note_id}")
    def note_detail(request: Request, note_id: str):
        owner = _owner(request)
        with _store(path) as conn:
            row = conn.execute(f"SELECT {SUMMARY}, html FROM notes WHERE owner=? AND id=?", (owner, note_id)).fetchone()
            if row is None:
                raise HTTPException(404, NOT_FOUND)
            return _response(dict(row))

    def insert(owner, note):
        result = {"id": uuid4().hex, "title": note.title, "html": note.html, "updated_at": _now(), "revision": 1}
        with _store(path) as conn:
            conn.execute(
                "INSERT INTO notes(owner, id, title, html, updated_at, revision) "
                "VALUES (:owner, :id, :title, :html, :updated_at, :revision)", {"owner": owner, **result},
            )
        return result

    @app.post("/api/notes", status_code=201)
    async def create_note(request: Request):
        note = await _content(request, NoteContent)
        owner = await asyncio.to_thread(_owner, request)
        return _response(await asyncio.to_thread(insert, owner, note), status=201)

    def update(owner, note_id, note):
        with _store(path) as conn:
            row = conn.execute(
                "UPDATE notes SET title=?, html=?, updated_at=?, revision=revision+1 "
                f"WHERE owner=? AND id=? AND revision=? RETURNING {SUMMARY}",
                (note.title, note.html, _now(), owner, note_id, note.revision),
            ).fetchone()
            if row is not None:
                return dict(row)
            if conn.execute("SELECT 1 FROM notes WHERE owner=? AND id=?", (owner, note_id)).fetchone():
                raise HTTPException(409, "다른 탭에서 먼저 저장한 변경이 있습니다.")
            raise HTTPException(404, NOT_FOUND)

    @app.put("/api/notes/{note_id}")
    async def save_note(request: Request, note_id: str):
        note = await _content(request, NoteUpdate)
        owner = await asyncio.to_thread(_owner, request)
        return _response(await asyncio.to_thread(update, owner, note_id, note))
