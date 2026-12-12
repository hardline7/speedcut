"""개인 PC의 AI에 작업 요청을 보낸다. 렌더 워커와 권한 및 작업 큐를 공유하지 않는다."""
from contextvars import ContextVar
from datetime import timedelta
import hashlib
import os
import re
import secrets
import time
from uuid import uuid4

from speedcut import db, reasoning
from speedcut.project import ProjectError

PROVIDERS = ("claude", "codex", "grok", "gemini")
ACTOR = ContextVar("speedcut_ai_user", default=os.getenv("SPEEDCUT_AI_USER", ""))
OFFLINE = "개인 AI 워커가 오프라인입니다. 설정 → AI 연결에서 다시 연결하거나 사용을 해제해 주세요."
ONLINE_WINDOW = timedelta(seconds=45)


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def issue(user, provider=None, request_id=None):
    code = secrets.token_urlsafe(18)
    with db.connect() as conn:
        conn.execute("""INSERT INTO ai_pairings(user_id, code_hash, expires_at, provider, request_id)
            SELECT id, %s, now() + interval '10 minutes', %s, %s FROM users WHERE name=%s AND NOT disabled
            ON CONFLICT (user_id) DO UPDATE SET code_hash=excluded.code_hash,expires_at=excluded.expires_at,
            provider=excluded.provider,request_id=excluded.request_id,state=NULL""",
                     (digest(code), provider, request_id, user))
    return code


def pair(code, device, installed):
    token = "scai_" + secrets.token_urlsafe(32)
    with db.connect() as conn:
        row = conn.execute("""DELETE FROM ai_pairings p USING users u WHERE p.user_id=u.id AND NOT u.disabled
            AND code_hash=%s AND provider IS NULL AND expires_at>now() RETURNING p.user_id""", (digest(code),)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM ai_workers WHERE user_id=%s", row)
        conn.execute("INSERT INTO ai_workers(id,user_id,token_hash,device,installed) VALUES (%s,%s,%s,%s,%s)",
                     (uuid4().hex, row[0], digest(token), device, installed))
    return token


def login_status(user):
    if not user or not db.enabled():
        return None
    with db.connect() as conn:
        row = conn.execute("""SELECT request_id,provider,coalesce(state,'opening')
            FROM ai_pairings p JOIN users u ON u.id=p.user_id WHERE u.name=%s AND NOT u.disabled
            AND provider IS NOT NULL AND expires_at>now()""", (user,)).fetchone()
    return dict(zip(("request_id", "provider", "state"), row)) if row else None


def cancel_login(user, request_id):
    with db.connect() as conn:
        conn.execute("""DELETE FROM ai_pairings WHERE request_id=%s AND (state IS NULL OR state='waiting')
            AND user_id=(SELECT id FROM users WHERE name=%s)""", (request_id, user))


def inspect_login(code, previous):
    # Consume the browser URI once. Only the app receives the key to finish the login.
    secret = secrets.token_urlsafe(32)
    with db.connect() as conn:
        row = conn.execute("""UPDATE ai_pairings p SET state='waiting',code_hash=%s,
            expires_at=now()+interval '10 minutes' FROM users u LEFT JOIN ai_workers w ON w.user_id=u.id
            WHERE p.user_id=u.id AND code_hash=%s AND provider IS NOT NULL AND state IS NULL
            AND expires_at>now() AND NOT u.disabled
            RETURNING u.name,p.provider,coalesce(w.token_hash=%s,false),w.id IS NOT NULL""",
                           (digest(secret), digest(code), digest(previous))).fetchone()
    if row:
        return {"account": row[0], "provider": row[1], "paired": row[2], "replace": row[3], "secret": secret}


def activate(secret, previous, device, installed, approved, state):
    with db.connect() as conn:
        row = conn.execute("""SELECT u.id,p.provider FROM ai_pairings p JOIN users u ON u.id=p.user_id
            WHERE code_hash=%s AND state='waiting' AND expires_at>now() AND NOT u.disabled FOR UPDATE""",
                           (digest(secret),)).fetchone()
        if not row:
            return None
        user_id, provider = row
        if state != "connected":
            conn.execute("UPDATE ai_pairings SET state=%s WHERE user_id=%s", (state, user_id))
            return {"ok": True}
        if provider not in installed:
            return None
        current = conn.execute("SELECT id, token_hash FROM ai_workers WHERE user_id=%s FOR UPDATE", (user_id,)).fetchone()
        if current and current[1] == digest(previous):
            worker, token = current[0], previous
        elif approved:
            worker, token = uuid4().hex, "scai_" + secrets.token_urlsafe(32)
            conn.execute("DELETE FROM ai_workers WHERE user_id=%s", (user_id,))
            conn.execute("INSERT INTO ai_workers(id,user_id,token_hash,device,installed) VALUES (%s,%s,%s,%s,%s)",
                         (worker, user_id, digest(token), device, installed))
        else:
            return None
        conn.execute("""UPDATE ai_workers SET enabled=array_append(array_remove(enabled,%s),%s),
                        seen=now(),installed=%s WHERE id=%s""", (provider, provider, installed, worker))
        conn.execute("UPDATE ai_pairings SET state='connected' WHERE user_id=%s", (user_id,))
    return {"token": token, "provider": provider}


def revoke(user):
    with db.connect() as conn:
        conn.execute("DELETE FROM ai_pairings WHERE user_id=(SELECT id FROM users WHERE name=%s)", (user,))
        conn.execute("DELETE FROM ai_workers WHERE user_id=(SELECT id FROM users WHERE name=%s)", (user,))


def status(user):
    if not user or not db.enabled():
        return None
    with db.connect() as conn:
        row = conn.execute("""SELECT w.id,device,installed,enabled,seen,seen>now()-%s
            FROM ai_workers w JOIN users u ON u.id=w.user_id WHERE u.name=%s AND NOT u.disabled""",
                           (ONLINE_WINDOW, user)).fetchone()
    return dict(zip(("id", "device", "installed", "enabled", "seen", "online"), row)) if row else None


def target(name):
    if name not in PROVIDERS or not ACTOR.get():
        return None
    worker = status(ACTOR.get())
    return worker if worker and name in worker["enabled"] else None


def enable(user, worker, name, on):
    with db.connect() as conn:
        changed = conn.execute("""UPDATE ai_workers SET enabled=CASE WHEN %s THEN array_append(array_remove(enabled,%s),%s)
            ELSE array_remove(enabled,%s) END WHERE id=%s AND user_id=(SELECT id FROM users WHERE name=%s AND NOT disabled)
            AND (NOT %s OR %s=ANY(installed))""", (on, name, name, name, worker, user, on, name)).rowcount
        if not changed:
            raise ProjectError("연결된 PC가 변경됐습니다. 새로고침해 주세요.")
        if not on:
            conn.execute("DELETE FROM ai_tasks WHERE worker=%s AND agent=%s", (worker, name))


def authenticate(token, installed=None):
    if not token.startswith("scai_") or len(token) > 100:
        return None
    with db.connect() as conn:
        row = conn.execute("""UPDATE ai_workers w SET seen=now(),installed=coalesce(%s::text[],installed)
            FROM users u WHERE u.id=w.user_id AND NOT u.disabled AND token_hash=%s RETURNING w.id""",
                           (installed, digest(token))).fetchone()
    return row[0] if row else None


def claim(worker):
    with db.connect() as conn:
        conn.execute("DELETE FROM ai_tasks WHERE worker=%s AND expires_at<=now()", (worker,))
        row = conn.execute("""UPDATE ai_tasks SET claimed=true WHERE id=(
            SELECT id FROM ai_tasks WHERE worker=%s AND NOT claimed AND expires_at>now()
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id,agent,prompt,search,extract(epoch from expires_at-now()),reasoning_effort""", (worker,)).fetchone()
        if row:
            files = [f[0] for f in conn.execute("SELECT name FROM ai_task_files WHERE task=%s", (row[0],))]
            return {"id": row[0], "agent": row[1], "prompt": row[2], "search": row[3], "timeout": max(1, int(row[4])),
                    "files": files, "effort": row[5]}


def media(worker, task, name):
    with db.connect() as conn:
        row = conn.execute("""SELECT f.content FROM ai_task_files f JOIN ai_tasks t ON t.id=f.task
            WHERE t.worker=%s AND t.id=%s AND f.name=%s AND t.claimed AND t.answer IS NULL AND t.expires_at>now()""",
                           (worker, task, name)).fetchone()
    return row[0] if row else None


def finish(worker, task, answer, error):
    with db.connect() as conn:
        return bool(conn.execute("""UPDATE ai_tasks SET answer=%s,error=%s,prompt=''
            WHERE worker=%s AND id=%s AND claimed AND expires_at>now() AND answer IS NULL""",
                                 (answer, error, worker, task)).rowcount)


def ask(worker, name, prompt, timeout, *, search=False, test=False, files=None):
    if not worker or not worker["online"]:
        raise ProjectError(OFFLINE)
    if name not in worker["installed"]:
        raise ProjectError(f"내 PC에서 {name} CLI를 찾지 못했습니다.")
    if len(prompt) > 500_000:
        raise ProjectError("개인 PC로 보낼 요청이 너무 큽니다.")
    if files and (name != "gemini" or len(files) > 10 or
                  any(not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}\.(?:mp4|webm|mkv|mov)", f.name) for f in files)
                  or sum(f.stat().st_size for f in files) > 128 * 1024**2):
        raise ProjectError("개인 Gemini의 영상 입력은 최대 10개, 합계 128MB까지 가능합니다.")
    key = uuid4().hex
    with db.connect() as conn:
        conn.execute("DELETE FROM ai_tasks WHERE expires_at<=now()")
        count = conn.execute("""INSERT INTO ai_tasks(id,worker,agent,prompt,search,reasoning_effort,expires_at)
            SELECT %s,w.id,%s,%s,%s,%s,now()+%s FROM ai_workers w JOIN users u ON u.id=w.user_id
            WHERE w.id=%s AND u.name=%s AND NOT u.disabled AND (%s OR %s=ANY(w.enabled))""",
                             (key, name, prompt, search, reasoning.current(name), timedelta(seconds=timeout), worker["id"],
                              ACTOR.get(), test, name)).rowcount
        if not count:
            raise ProjectError("개인 AI 연결이 변경됐습니다.")
        for file in files or ():
            conn.execute("INSERT INTO ai_task_files(task,name,content) VALUES (%s,%s,%s)", (key, file.name, file.read_bytes()))
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.6)
            with db.connect() as conn:
                row = conn.execute("""SELECT t.answer,t.error,w.seen>now()-%s FROM ai_tasks t
                    JOIN ai_workers w ON w.id=t.worker WHERE t.id=%s""", (ONLINE_WINDOW, key)).fetchone()
            if not row or not row[2]:
                raise ProjectError(OFFLINE)
            if row[1]:
                raise ProjectError(f"내 PC의 {name} 실행에 실패했습니다. 워커 창에서 로그인과 사용 한도를 확인해 주세요.")
            if row[0] is not None:
                if not row[0].strip():
                    raise ProjectError("개인 AI가 빈 답을 보냈습니다.")
                return row[0].strip()
        raise ProjectError(f"내 PC에서 {name} 응답이 {timeout}초 안에 오지 않았습니다.")
    finally:
        with db.connect() as conn:
            conn.execute("DELETE FROM ai_tasks WHERE id=%s", (key,))
