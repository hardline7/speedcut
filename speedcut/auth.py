"""대시보드 로그인: 사용자(argon2 해시)·세션(토큰은 해시로만 저장)·로그인 잠금·감사 기록. 모두 PostgreSQL에 둡니다."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import secrets

from speedcut import db
from speedcut.project import ProjectError

SESSION_DAYS = 30
LOCK_FAILS, LOCK_MINUTES = 5, 15          # 한 아이디로 15분 안에 5번 틀리면 잠금
IP_FAILS = 30                             # 한 IP에서 15분 안에 30번 틀리면 그 IP 잠금
NAME = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD = 10

_hasher = None


def _ph():
    global _hasher
    if _hasher is None:
        from argon2 import PasswordHasher

        _hasher = PasswordHasher()   # argon2id 기본값
    return _hasher


def _token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- 사용자 ------------------------------------------------------------------------

def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ProjectError(f"비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요.")


def add_user(name: str, password: str) -> None:
    if not NAME.match(name):
        raise ProjectError("아이디는 영문 소문자·숫자·_.- 3~32자로 정해 주세요.")
    check_password(password)
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE name = %s", (name,)).fetchone():
            raise ProjectError("이미 있는 아이디입니다.")
        conn.execute("INSERT INTO users(name, pw_hash) VALUES (%s, %s)", (name, _ph().hash(password)))
    audit("user.add", user=name)


def set_password(name: str, password: str) -> None:
    check_password(password)
    with db.connect() as conn:
        row = conn.execute("UPDATE users SET pw_hash = %s, pw_changed_at = now() WHERE name = %s RETURNING id",
                           (_ph().hash(password), name)).fetchone()
        if not row:
            raise ProjectError("없는 아이디입니다.")
        conn.execute("UPDATE sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (row[0],))
    audit("user.password", user=name, detail={"sessions": "revoked"})


def set_disabled(name: str, disabled: bool) -> None:
    with db.connect() as conn:
        row = conn.execute("UPDATE users SET disabled = %s WHERE name = %s RETURNING id", (disabled, name)).fetchone()
        if not row:
            raise ProjectError("없는 아이디입니다.")
        if disabled:
            conn.execute("UPDATE sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (row[0],))
    audit("user.disable" if disabled else "user.enable", user=name)


def users() -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT u.name, u.disabled, u.created_at, "
            "(SELECT count(*) FROM sessions s WHERE s.user_id = u.id AND s.revoked_at IS NULL AND s.expires_at > now()) "
            "FROM users u ORDER BY u.name").fetchall()
    return [{"name": n, "disabled": d, "created_at": c.isoformat(timespec="seconds"), "sessions": s} for n, d, c, s in rows]


# ---- 로그인 ------------------------------------------------------------------------

def locked(name: str, ip: str | None) -> bool:
    with db.connect() as conn:
        since = _now() - timedelta(minutes=LOCK_MINUTES)
        by_name = conn.execute("SELECT count(*) FROM login_attempts WHERE name = %s AND NOT ok AND at > %s AND "
                               "at > coalesce((SELECT max(at) FROM login_attempts WHERE name = %s AND ok), 'epoch')",
                               (name, since, name)).fetchone()[0]
        by_ip = conn.execute("SELECT count(*) FROM login_attempts WHERE ip = %s AND NOT ok AND at > %s",
                             (ip, since)).fetchone()[0] if ip else 0
    return by_name >= LOCK_FAILS or by_ip >= IP_FAILS


def verify(name: str, password: str, ip: str | None) -> int | None:
    """맞으면 사용자 id. 잠겨 있거나 틀리면 None. 모든 시도를 기록합니다."""
    name = (name or "").strip().lower()[:64]
    if locked(name, ip):
        audit("login.locked", user=name, ip=ip)
        return None
    with db.connect() as conn:
        row = conn.execute("SELECT id, pw_hash, disabled FROM users WHERE name = %s", (name,)).fetchone()
    ok, user_id = False, None
    if row:
        from argon2.exceptions import InvalidHashError, VerificationError

        try:
            ok = _ph().verify(row[1], password or "") and not row[2]
        except (VerificationError, InvalidHashError):
            ok = False
        if ok:
            user_id = row[0]
            if _ph().check_needs_rehash(row[1]):
                with db.connect() as conn:
                    conn.execute("UPDATE users SET pw_hash = %s WHERE id = %s", (_ph().hash(password), user_id))
    else:
        _ph().hash(password or "x")   # 없는 아이디도 같은 시간이 걸리게 합니다
    with db.connect() as conn:
        conn.execute("INSERT INTO login_attempts(name, ip, ok) VALUES (%s, %s, %s)", (name, ip, ok))
        conn.execute("DELETE FROM login_attempts WHERE at < now() - interval '30 days'")
    audit("login.ok" if ok else "login.fail", user=name, ip=ip)
    return user_id


def start_session(user_id: int, ip: str | None, user_agent: str | None) -> str:
    token = secrets.token_urlsafe(32)
    with db.connect() as conn:
        conn.execute("INSERT INTO sessions(token_hash, user_id, expires_at, ip, user_agent) VALUES (%s, %s, %s, %s, %s)",
                     (_token_hash(token), user_id, _now() + timedelta(days=SESSION_DAYS), ip, (user_agent or "")[:300]))
        conn.execute("DELETE FROM sessions WHERE expires_at < now() - interval '7 days'")
    return token


def session_user(token: str | None) -> str | None:
    """유효한 세션이면 사용자 이름."""
    if not token or len(token) > 200:
        return None
    with db.connect() as conn:
        row = conn.execute(
            "SELECT u.name, s.last_seen FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now() AND NOT u.disabled",
            (_token_hash(token),)).fetchone()
        if row and _now() - row[1] > timedelta(minutes=5):
            conn.execute("UPDATE sessions SET last_seen = now() WHERE token_hash = %s", (_token_hash(token),))
    return row[0] if row else None


def end_session(token: str | None) -> None:
    if not token:
        return
    with db.connect() as conn:
        conn.execute("UPDATE sessions SET revoked_at = now() WHERE token_hash = %s AND revoked_at IS NULL", (_token_hash(token),))


def revoke_all(name: str | None = None) -> int:
    with db.connect() as conn:
        if name:
            cur = conn.execute("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL AND user_id = "
                               "(SELECT id FROM users WHERE name = %s)", (name,))
        else:
            cur = conn.execute("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL")
        count = cur.rowcount
    audit("sessions.revoke", user=name, detail={"count": count})
    return count


# ---- 감사 기록 ----------------------------------------------------------------------

def audit(action: str, *, user: str | None = None, ip: str | None = None, detail: dict | None = None) -> None:
    try:
        with db.connect() as conn:
            conn.execute("INSERT INTO audit_log(user_name, ip, action, detail) VALUES (%s, %s, %s, %s::jsonb)",
                         (user, ip, action[:80], json.dumps(detail or {}, ensure_ascii=False)[:4000]))
    except Exception:   # 기록 실패가 요청을 막지는 않습니다
        pass


def recent(limit: int = 50) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT at, user_name, ip, action, detail FROM audit_log ORDER BY id DESC LIMIT %s",
                            (limit,)).fetchall()
    return [{"at": at.isoformat(timespec="seconds"), "user": u, "ip": ip, "action": a, "detail": d} for at, u, ip, a, d in rows]
