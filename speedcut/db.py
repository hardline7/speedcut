"""PostgreSQL 저장소: 사용자·세션·로그인 시도·감사 기록·암호화한 비밀값.

SPEEDCUT_DATABASE_URL이 있을 때만 씁니다(예: postgresql:///example_db — 서버 안 유닉스 소켓, peer 인증이라 DB 비밀번호가 없습니다).
없으면(로컬 PC 개발) 예전처럼 파일을 씁니다.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import threading

from speedcut.project import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    pw_hash     TEXT NOT NULL,
    disabled    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    pw_changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  BYTEA PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    last_seen   TIMESTAMPTZ NOT NULL DEFAULT now(),
    ip          TEXT,
    user_agent  TEXT,
    revoked_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS ai_pairings (
    user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    code_hash BYTEA UNIQUE NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_workers (
    id TEXT PRIMARY KEY,
    user_id BIGINT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash BYTEA UNIQUE NOT NULL,
    device TEXT NOT NULL,
    installed TEXT[] NOT NULL,
    enabled TEXT[] NOT NULL DEFAULT '{}',
    seen TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE ai_pairings ADD COLUMN IF NOT EXISTS provider TEXT;
ALTER TABLE ai_pairings ADD COLUMN IF NOT EXISTS request_id TEXT;
ALTER TABLE ai_pairings ADD COLUMN IF NOT EXISTS state TEXT;
CREATE TABLE IF NOT EXISTS ai_tasks (
    id TEXT PRIMARY KEY,
    worker TEXT NOT NULL REFERENCES ai_workers(id) ON DELETE CASCADE,
    agent TEXT NOT NULL,
    search BOOLEAN NOT NULL,
    prompt TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    claimed BOOLEAN NOT NULL DEFAULT false,
    answer TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS ai_task_files (
    task TEXT NOT NULL REFERENCES ai_tasks(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    content BYTEA NOT NULL,
    PRIMARY KEY (task, name)
);
ALTER TABLE ai_tasks ADD COLUMN IF NOT EXISTS reasoning_effort TEXT;
CREATE INDEX IF NOT EXISTS ai_tasks_worker ON ai_tasks(worker, created_at);
CREATE TABLE IF NOT EXISTS mcp_tokens (
    id          TEXT PRIMARY KEY,
    token_hash  BYTEA NOT NULL UNIQUE,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label       TEXT NOT NULL,
    permission  TEXT NOT NULL CHECK (permission IN ('read', 'edit', 'publish')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    revoked_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS mcp_tokens_user ON mcp_tokens(user_id);
CREATE TABLE IF NOT EXISTS tts_api_keys (
    id          TEXT PRIMARY KEY,
    token_hash  BYTEA NOT NULL UNIQUE,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label       TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    ip          TEXT,
    ok          BOOLEAN NOT NULL,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS login_attempts_recent ON login_attempts(name, at);
CREATE INDEX IF NOT EXISTS login_attempts_ip ON login_attempts(ip, at);
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_name   TEXT,
    ip          TEXT,
    action      TEXT NOT NULL,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS audit_log_at ON audit_log(at);
CREATE TABLE IF NOT EXISTS render_workers (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    token_hash  BYTEA NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen   TIMESTAMPTZ,
    revoked_at  TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS render_jobs (
    id          TEXT PRIMARY KEY,
    project     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    lead        TEXT NOT NULL,
    request     TEXT,
    status      TEXT NOT NULL DEFAULT 'queued',
    worker      TEXT,
    error       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_at  TIMESTAMPTZ,
    heartbeat_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS render_jobs_status ON render_jobs(status, created_at);
ALTER TABLE render_workers ADD COLUMN IF NOT EXISTS concat_version TEXT;
ALTER TABLE render_workers ADD COLUMN IF NOT EXISTS concat_mode TEXT NOT NULL DEFAULT 'headless';
ALTER TABLE render_workers ADD COLUMN IF NOT EXISTS concat_native BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE render_workers ADD COLUMN IF NOT EXISTS concat_scenes BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE render_workers ADD COLUMN IF NOT EXISTS concat_open BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE render_workers ADD COLUMN IF NOT EXISTS concat_seen TIMESTAMPTZ;
ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS reasoning_effort TEXT;
ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS target_worker TEXT;
ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS concat_result JSONB;
ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS tts_key_id TEXT REFERENCES tts_api_keys(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS render_jobs_tts_key ON render_jobs(tts_key_id, created_at) WHERE tts_key_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS render_logs (
    id          BIGSERIAL PRIMARY KEY,
    job_id      TEXT NOT NULL REFERENCES render_jobs(id) ON DELETE CASCADE,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    line        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS render_logs_job ON render_logs(job_id, id);
CREATE TABLE IF NOT EXISTS secrets (
    name        TEXT PRIMARY KEY,
    nonce       BYTEA NOT NULL,
    ciphertext  BYTEA NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS app_settings (
    name        TEXT PRIMARY KEY,
    value       JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

_ready: set[str] = set()
_lock = threading.Lock()


def url() -> str | None:
    return os.environ.get("SPEEDCUT_DATABASE_URL") or None


def enabled() -> bool:
    return url() is not None


@contextmanager
def connect():
    """한 번 쓰고 닫는 연결(트래픽이 적어 풀 없이 충분합니다). 처음 한 번 스키마를 만듭니다."""
    target = url()
    if not target:
        raise ProjectError("DB 설정(SPEEDCUT_DATABASE_URL)이 없습니다.")
    import psycopg

    try:
        conn = psycopg.connect(target, connect_timeout=5, autocommit=False)
    except psycopg.Error as exc:
        raise ProjectError(f"DB에 연결하지 못했습니다: {exc.__class__.__name__}") from exc
    try:
        with _lock:
            if target not in _ready:
                conn.execute(SCHEMA)
                conn.commit()
                _ready.add(target)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
