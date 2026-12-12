"""PC 렌더: 서버는 애니메이션 렌더를 DB 큐에 맡기고, PC의 `speedcut worker`가 받아 렌더한 뒤 결과를 올립니다.

서버에서 SPEEDCUT_RENDER=remote(그리고 DB 켜짐)일 때만 씁니다. 넘기는 단위는 프로젝트의 film 폴더 하나입니다
(BRIEF.md·목소리·코드·자막 등). 다시 만들 수 있는 out/·가상환경·node_modules는 빼서 크기를 줄입니다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import tarfile
import time
import uuid

from speedcut import db, reasoning
from speedcut.project import ProjectError, speedcut_home

SKIP = {".venv", "node_modules", "__pycache__", ".git"}
SKIP_TOP = {"out", "broll"}       # 렌더 중간 산출물과 예전 보조 화면은 작업 묶음에서 제외합니다
STALE = timedelta(minutes=20)     # 이만큼 소식이 없으면 경고
ONLINE_WITHIN = timedelta(minutes=2)
MAX_BYTES = 4 * 1024 ** 3
OPEN_WINDOW = timedelta(seconds=75)


def enabled() -> bool:
    return os.environ.get("SPEEDCUT_RENDER") == "remote" and db.enabled()


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def job_dir(job_id: str) -> Path:
    if not job_id or not all(c.isalnum() or c == "-" for c in job_id):
        raise ProjectError("작업 id가 맞지 않습니다.")
    return speedcut_home() / "cache" / "render-jobs" / job_id


# ---- 폴더 묶기·풀기 -------------------------------------------------------------------

def _keep(rel: PurePosixPath) -> bool:
    parts = rel.parts
    return not (any(part in SKIP for part in parts) or (parts and parts[0] in SKIP_TOP))


def pack(folder: Path, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    # Concat can link the same image into several timeline slots. Send each slot as a regular file.
    with tarfile.open(target, "w:gz", compresslevel=3, dereference=True) as tar:
        for path in sorted(folder.rglob("*")):
            rel = PurePosixPath(path.relative_to(folder).as_posix())
            if path.is_symlink() or not _keep(rel) or not path.is_file():
                continue
            tar.add(path, arcname=str(rel), recursive=False)
    return target.stat().st_size


def unpack(archive: Path, folder: Path) -> None:
    """안전하게 풉니다: 폴더 밖 경로·링크·장치 파일은 거절합니다."""
    folder.mkdir(parents=True, exist_ok=True)
    root = folder.resolve()
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            target = (root / member.name).resolve()
            if not (member.isfile() or member.isdir()) or (target != root and root not in target.parents):
                raise ProjectError(f"받은 묶음에 허용하지 않는 항목이 있습니다: {member.name[:80]}")
        tar.extractall(root, members=members, filter="data")


# ---- 워커 토큰 ---------------------------------------------------------------------

def add_worker(name: str) -> str:
    token = "scw_" + secrets.token_urlsafe(32)
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM render_workers WHERE name = %s", (name,)).fetchone():
            conn.execute("UPDATE render_workers SET token_hash = %s, revoked_at = NULL, created_at = now(), "
                         "concat_seen = NULL, concat_version = NULL WHERE name = %s",
                         (_hash(token), name))
        else:
            conn.execute("INSERT INTO render_workers(name, token_hash) VALUES (%s, %s)", (name, _hash(token)))
    return token


def revoke_worker(name: str) -> bool:
    with db.connect() as conn:
        return conn.execute("UPDATE render_workers SET revoked_at = now() WHERE name = %s AND revoked_at IS NULL",
                            (name,)).rowcount > 0


def workers() -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT name, created_at, last_seen, revoked_at FROM render_workers ORDER BY name").fetchall()
    return [{"name": n, "created_at": c, "last_seen": s, "revoked": r is not None} for n, c, s, r in rows]


def worker_for(token: str | None) -> str | None:
    if not token or len(token) > 200:
        return None
    with db.connect() as conn:
        row = conn.execute("UPDATE render_workers SET last_seen = now() WHERE token_hash = %s AND revoked_at IS NULL "
                           "RETURNING name", (_hash(token),)).fetchone()
    return row[0] if row else None


def online(within: timedelta = ONLINE_WITHIN) -> list[str]:
    with db.connect() as conn:
        rows = conn.execute("SELECT name FROM render_workers WHERE revoked_at IS NULL AND last_seen > %s",
                            (_now() - within,)).fetchall()
    return [row[0] for row in rows]


def connection_status() -> dict:
    if not enabled():
        return {"state": "unconfigured", "online_count": 0, "last_seen": None}
    registered = [worker for worker in workers() if not worker["revoked"]]
    seen = [worker["last_seen"] for worker in registered if worker["last_seen"] is not None]
    cutoff = _now() - ONLINE_WITHIN
    count = sum(at > cutoff for at in seen)
    state = "online" if count else "offline" if registered else "unconfigured"
    return {"state": state, "online_count": count, "last_seen": max(seen, default=None)}


# ---- 큐 (서버 쪽) --------------------------------------------------------------------

def submit(folder: Path, kind: str, lead: str, request: str | None = None, project: str | None = None,
           *, target_worker: str | None = None) -> tuple[str, bool]:
    """(작업 id, 이어붙였는지). 서버가 재시작돼 기다리던 쪽만 죽었다면, PC가 하던 같은 작업에 다시 붙습니다."""
    project = project or folder.parent.name
    if kind in {"concat", "concat-native"}:
        if not target_worker:
            raise ProjectError("Concat 작업을 보낼 PC를 선택해 주세요.")
        return _submit_concat(folder, project, lead, request, target_worker, kind)
    effort = reasoning.current(lead) if kind in ("render", "revise") else None
    with db.connect() as conn:
        row = conn.execute("SELECT id, status FROM render_jobs WHERE project = %s AND kind = %s "
                           "AND request IS NOT DISTINCT FROM %s AND status IN ('queued', 'claimed', 'done') "
                           "AND lead = %s AND reasoning_effort IS NOT DISTINCT FROM %s "
                           "ORDER BY created_at DESC LIMIT 1", (project, kind, request, lead, effort)).fetchone()
        # 아직 하는 중이거나, 끝났는데 결과를 아무도 가져가지 않은 작업(결과 파일이 남아 있음)
        if row and (job_dir(row[0]) / ("result.tar.gz" if row[1] == "done" else "input.tar.gz")).is_file():
            return row[0], True
    job_id = uuid.uuid4().hex
    pack(folder, job_dir(job_id) / "input.tar.gz")
    with db.connect() as conn:
        # 같은 프로젝트·같은 종류의 예전 작업은 취소합니다(BGM은 렌더와 함께 대기열에 있어야 하므로 종류가 다르면 둡니다)
        conn.execute("UPDATE render_jobs SET status = 'cancelled', finished_at = now() "
                     "WHERE project = %s AND kind = %s AND status IN ('queued', 'claimed')", (project, kind))
        conn.execute("INSERT INTO render_jobs(id, project, kind, lead, request, reasoning_effort) "
                     "VALUES (%s, %s, %s, %s, %s, %s)", (job_id, project, kind, lead, request, effort))
    return job_id, False


def concat_workers(*, configured: bool = False, launchable: bool = False) -> list[dict]:
    if not enabled():
        return []
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT name, concat_version, concat_mode, concat_native, concat_scenes, concat_open FROM render_workers "
            "WHERE revoked_at IS NULL AND concat_seen IS NOT NULL AND "
            "(%s OR ((concat_version IS NOT NULL OR (%s AND concat_open AND concat_mode='window')) "
            "AND last_seen > %s AND concat_seen > %s)) ORDER BY name",
            (configured, launchable, _now() - ONLINE_WITHIN, _now() - ONLINE_WITHIN),
        ).fetchall()
    return [{"name": name, "version": version, "mode": mode, "layered": layered, "scenes": scenes, "open": opens}
            for name, version, mode, layered, scenes, opens in rows]


def report_concat(worker: str, version: str | None, mode: str = "headless", layered: bool = False,
                  scenes: bool = False, opens: bool = False) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE render_workers SET concat_version = %s, concat_mode = %s, concat_native = %s, "
                     "concat_scenes = %s, concat_open = %s, concat_seen = now() WHERE name = %s",
                     (version, mode, layered, scenes, opens and mode == "window", worker))


def _submit_concat(folder: Path, project: str, lead: str, request: str | None, worker: str, kind: str) -> tuple[str, bool]:
    job_id = uuid.uuid4().hex
    with db.connect() as conn:
        # 한 프로젝트의 두 요청이 로컬 사본에 동시에 적용되지 않게 합니다.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"concat:{project}",))
        row = conn.execute("SELECT id, kind, request, target_worker FROM render_jobs WHERE project = %s "
                           "AND kind IN ('concat', 'concat-native', 'concat-open') AND status IN ('queued', 'claimed') "
                           "AND (kind <> 'concat-open' OR created_at > %s)",
                           (project, _now() - OPEN_WINDOW)).fetchone()
        if kind == "concat-native" and row and tuple(row[1:]) == (kind, request, worker):
            return row[0], True
        if row:
            raise ProjectError("이 프로젝트의 Concat 작업이 진행 중입니다.")
        try:
            if pack(folder, job_dir(job_id) / "input.tar.gz") > MAX_BYTES:
                raise ProjectError("PC로 보낼 영상 묶음 크기가 4GB를 넘습니다.")
            conn.execute("INSERT INTO render_jobs(id, project, kind, lead, request, target_worker) "
                         "VALUES (%s, %s, %s, %s, %s, %s)", (job_id, project, kind, lead, request, worker))
        except BaseException:
            shutil.rmtree(job_dir(job_id), ignore_errors=True)
            raise
    return job_id, False


def concat_jobs(project: str) -> list[dict]:
    if not enabled():
        return []
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, status, target_worker, request, error, concat_result FROM render_jobs "
            "WHERE project = %s AND kind = 'concat' ORDER BY created_at DESC LIMIT 8", (project,),
        ).fetchall()
    return [dict(zip(("id", "status", "worker", "request", "error", "result"), row)) for row in rows]


def cancel_concat(project: str, job_id: str) -> bool:
    with db.connect() as conn:
        # 맡은 작업은 PC의 저장 결과를 확인할 수 있도록 완료 응답을 받습니다.
        changed = conn.execute("UPDATE render_jobs SET status = 'cancelled', finished_at = now() "
                               "WHERE project = %s AND id = %s AND kind = 'concat' AND status = 'queued'",
                               (project, job_id)).rowcount
    if changed:
        shutil.rmtree(job_dir(job_id), ignore_errors=True)
    return bool(changed)


def open_concat(project: str, worker: str, folder: str) -> str:
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"concat:{project}",))
        row = conn.execute(
            "SELECT id, kind, target_worker, request FROM render_jobs WHERE project = %s "
            "AND kind IN ('concat', 'concat-native', 'concat-open') AND status IN ('queued', 'claimed') "
            "AND (kind <> 'concat-open' OR created_at > %s)", (project, _now() - OPEN_WINDOW),
        ).fetchone()
        if row:
            if tuple(row[1:]) == ("concat-open", worker, folder):
                return row[0]
            raise ProjectError("현재 Concat 작업이 끝난 뒤 프로젝트를 열어 주세요.")
        job_id = uuid.uuid4().hex
        conn.execute("INSERT INTO render_jobs(id, project, kind, lead, request, target_worker) "
                     "VALUES (%s, %s, 'concat-open', 'codex', %s, %s)", (job_id, project, folder, worker))
    return job_id


def concat_open_status(project: str, job_id: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT status, error, created_at FROM render_jobs "
                           "WHERE id = %s AND project = %s AND kind = 'concat-open'", (job_id, project)).fetchone()
    if not row:
        return None
    status, error, created = row
    if status in {"queued", "claimed"} and created <= _now() - OPEN_WINDOW:
        return {"status": "failed", "error": "PC가 열기 요청에 응답하지 않았습니다. 다시 시도해 주세요."}
    return {"status": status, "error": error}


def finish_concat_open(job_id: str, worker: str) -> bool:
    with db.connect() as conn:
        return bool(conn.execute("UPDATE render_jobs SET status = 'done', finished_at = now() WHERE id = %s "
                                 "AND worker = %s AND kind = 'concat-open' AND status IN ('claimed', 'done')",
                                 (job_id, worker)).rowcount)


def claim(worker: str, *, concat: bool = False, concat_only: bool = False, layered: bool = False,
          scenes: bool = False, opens: bool = False) -> dict | None:
    """이 워커가 맡던 작업이 있으면 그것(재시작 뒤 이어하기), 없으면 가장 오래 기다린 작업을 맡깁니다."""
    with db.connect() as conn:
        qualifies = "(kind NOT IN ('concat', 'concat-native', 'concat-open') AND NOT %s OR " \
                    "target_worker = %s AND (kind = 'concat' AND %s OR kind = 'concat-native' AND %s " \
                    "AND (%s OR left(coalesce(request, ''), 6) <> 'scene:') " \
                    "OR kind = 'concat-open' AND %s AND created_at > %s))"
        capabilities = (concat_only, worker, concat, concat and layered, scenes, concat_only and opens, _now() - OPEN_WINDOW)
        row = conn.execute(f"SELECT id FROM render_jobs WHERE status = 'claimed' AND worker = %s AND {qualifies} "
                           "ORDER BY claimed_at LIMIT 1", (worker, *capabilities)).fetchone()
        if not row:
            row = conn.execute(f"SELECT id FROM render_jobs WHERE status = 'queued' AND {qualifies} ORDER BY created_at "
                               "LIMIT 1 FOR UPDATE SKIP LOCKED", capabilities).fetchone()
            if not row:
                return None
            conn.execute("UPDATE render_jobs SET status = 'claimed', worker = %s, claimed_at = now(), heartbeat_at = now() "
                         "WHERE id = %s", (worker, row[0]))
        job = conn.execute("SELECT id, project, kind, lead, request, reasoning_effort FROM render_jobs WHERE id = %s", (row[0],)).fetchone()
    return dict(zip(("id", "project", "kind", "lead", "request", "effort"), job))


def cancel_project(project: str) -> bool:
    with db.connect() as conn:
        rows = conn.execute(
            "UPDATE render_jobs SET status = 'cancelled', finished_at = now() "
            "WHERE project = %s AND status IN ('queued', 'claimed') RETURNING id, kind",
            (project,),
        ).fetchall()
    for job_id, kind in rows:
        if kind in {"concat", "concat-native"}:
            (job_dir(job_id) / "input.tar.gz").unlink(missing_ok=True)
    return bool(rows)


def project_pending(project: str) -> bool:
    with db.connect() as conn:
        return conn.execute(
            "SELECT 1 FROM render_jobs WHERE project = %s AND status IN ('queued', 'claimed') "
            "AND (kind <> 'concat-open' OR created_at > %s) LIMIT 1",
            (project, _now() - OPEN_WINDOW),
        ).fetchone() is not None


def owned(job_id: str, worker: str) -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM render_jobs WHERE id = %s AND worker = %s AND status = 'claimed'",
                            (job_id, worker)).fetchone() is not None


def add_log(job_id: str, worker: str, lines: list[str]) -> bool:
    """로그를 붙이고 살아 있다는 신호를 갱신합니다. 이미 취소된 작업이면 False(워커가 멈춥니다)."""
    with db.connect() as conn:
        changed = conn.execute("UPDATE render_jobs SET heartbeat_at = now() WHERE id = %s AND worker = %s AND status = 'claimed' "
                               "RETURNING kind", (job_id, worker)).fetchone()
        if not changed:
            return False
        if changed[0] in {"concat", "concat-native", "concat-open"}:
            conn.execute("UPDATE render_workers SET concat_seen = now() WHERE name = %s", (worker,))
        for line in lines[:200]:
            conn.execute("INSERT INTO render_logs(job_id, line) VALUES (%s, %s)", (job_id, str(line)[:500]))
    return True


def finish(job_id: str, worker: str, error: str | None = None) -> None:
    with db.connect() as conn:
        changed = conn.execute("UPDATE render_jobs SET status = %s, error = %s, finished_at = now() "
                               "WHERE id = %s AND worker = %s AND status = 'claimed' AND (kind NOT IN ('concat', 'concat-open') OR %s) "
                               "RETURNING kind",
                               ("failed" if error else "done", (error or None) and error[:2000], job_id, worker, bool(error))).fetchone()
    if changed and changed[0] == "concat":
        (job_dir(job_id) / "input.tar.gz").unlink(missing_ok=True)


def finish_concat(job_id: str, worker: str, result: dict) -> bool:
    from psycopg.types.json import Jsonb

    with db.connect() as conn:
        changed = conn.execute(
            "UPDATE render_jobs SET status = 'done', concat_result = %s, finished_at = now() "
            "WHERE id = %s AND worker = %s AND kind = 'concat' AND status = 'claimed'",
            (Jsonb(result), job_id, worker),
        ).rowcount
        if not changed:
            return bool(conn.execute(
                "SELECT 1 FROM render_jobs WHERE id = %s AND worker = %s AND kind = 'concat' "
                "AND status = 'done' AND concat_result = %s", (job_id, worker, Jsonb(result)),
            ).fetchone())
    (job_dir(job_id) / "input.tar.gz").unlink(missing_ok=True)
    return True


def jobs(limit: int = 20) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT id, project, kind, status, worker, created_at, finished_at, error FROM render_jobs "
                            "ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()
    keys = ("id", "project", "kind", "status", "worker", "created_at", "finished_at", "error")
    return [dict(zip(keys, row)) for row in rows]


def wait(folder: Path, kind: str, lead: str, request: str | None, *, log=print, poll: float = 3.0,
         project: str | None = None, expect: str = "final.mp4", what: str = "렌더", queued: bool = False,
         target_worker: str | None = None) -> Path:
    """폴더(렌더는 film, 음성은 film/voice)를 PC에 맡기고 끝날 때까지 기다린 뒤, 받은 결과를 폴더에 풀고
    expect 파일을 돌려줍니다."""
    job_id, attached = submit(folder, kind, lead, request, project, target_worker=target_worker)
    last_log, last_note, warned, claimed = 0, time.monotonic(), False, False
    if attached:
        with db.connect() as conn:   # 이미 보여 준 로그는 건너뜁니다
            last_log = conn.execute("SELECT coalesce(max(id), 0) FROM render_logs WHERE job_id = %s", (job_id,)).fetchone()[0]
        if not queued:   # 미리 넣어 둔 작업(BGM)이면 이어붙는 게 정상이라 알리지 않습니다
            log(f"PC에서 하던 {what} 작업에 다시 붙었습니다. 이어서 기다립니다.")
    else:
        log(f"PC 워커에 {what} 작업을 맡겼습니다." + ("" if online() else " PC 워커가 꺼져 있어, 켜지면 바로 시작합니다."))
    try:
        while True:
            time.sleep(poll)
            with db.connect() as conn:
                status, worker, error, beat = conn.execute(
                    "SELECT status, worker, error, heartbeat_at FROM render_jobs WHERE id = %s", (job_id,)).fetchone()
                lines = conn.execute("SELECT id, line FROM render_logs WHERE job_id = %s AND id > %s ORDER BY id",
                                     (job_id, last_log)).fetchall()
            for row_id, line in lines:
                log(line)
                last_log = row_id
            if status == "claimed" and not claimed:
                claimed = True
                log(f"PC 워커({worker})가 {what} 작업을 시작했습니다.")
            if status == "done":
                result = job_dir(job_id) / "result.tar.gz"
                if not result.is_file():
                    raise ProjectError("PC 워커가 끝났다고 했지만 결과 파일이 없습니다.")
                unpack(result, folder)
                final = folder / expect
                if not final.is_file() or (expect == "final.mp4" and final.stat().st_size < 10_000):
                    raise ProjectError(f"PC에서 받은 결과에 {expect}가 없습니다.")
                log(f"PC에서 만든 {what} 결과를 받았습니다.")
                return final
            if status == "failed":
                raise ProjectError(f"PC {what} 작업이 실패했습니다: {error or '이유 모름'}")
            if status == "cancelled":
                raise ProjectError(f"PC {what} 작업이 취소됐습니다.")
            if status == "queued" and time.monotonic() - last_note > 600:
                if kind == "concat-native":
                    log(f"{target_worker}의 Concat 앱 연결을 기다립니다. 연결되면 합성을 자동으로 시작합니다.")
                else:
                    log("아직 PC 워커를 기다리는 중입니다. PC에서 `speedcut worker`가 켜져 있는지 확인해 주세요.")
                last_note = time.monotonic()
            if status == "claimed" and beat and _now() - beat > STALE and not warned:
                log("PC 워커에서 20분째 소식이 없습니다. PC가 꺼졌거나 잠들었는지 확인해 주세요(다시 켜면 이어서 합니다).")
                warned = True
    except BaseException:
        with db.connect() as conn:   # 기다리던 쪽이 멈추면(대시보드 재시작 등) 작업을 취소해 워커도 멈추게 합니다
            conn.execute("UPDATE render_jobs SET status = 'cancelled', finished_at = now() "
                         "WHERE id = %s AND status IN ('queued', 'claimed')", (job_id,))
        raise
    finally:
        shutil.rmtree(job_dir(job_id), ignore_errors=True)


# ---- 워커 감시: 연락이 끊기면 텔레그램으로 한 번 알리고, 다시 붙으면 또 알립니다 -----------------

OFFLINE_AFTER = timedelta(minutes=5)   # 워커는 쉴 때도 1분마다 서버에 묻고, 렌더 중엔 3초마다 로그를 보냅니다


def _local(at: datetime | None) -> str:
    return at.astimezone().strftime("%m/%d %H:%M") if at else "없음"


def check_workers(alerted: dict, send, now: datetime | None = None) -> dict:
    """alerted: {"workers": {이름: True}, "jobs": {작업 id: True}} — 이미 알린 것. 바뀐 상태를 돌려줍니다."""
    now = now or _now()
    seen_workers, seen_jobs = dict(alerted.get("workers") or {}), dict(alerted.get("jobs") or {})
    with db.connect() as conn:
        rows = conn.execute("SELECT name, last_seen FROM render_workers WHERE revoked_at IS NULL").fetchall()
        waiting = conn.execute("SELECT count(*) FROM render_jobs WHERE status = 'queued'").fetchone()[0]
        stuck = conn.execute("SELECT id, project, worker, heartbeat_at FROM render_jobs WHERE status = 'claimed' "
                             "AND heartbeat_at < %s", (now - STALE,)).fetchall()
    for name, last in rows:
        offline = last is None or now - last > OFFLINE_AFTER
        if offline and not seen_workers.get(name):
            send(f"⚠️ PC 렌더 워커 '{name}'와 연락이 끊겼습니다.\n마지막 연락 {_local(last)}"
                 + (f" · 기다리는 렌더 {waiting}개" if waiting else "")
                 + "\nPC가 켜져 있는지, `speedcut worker run`이 돌고 있는지 확인해 주세요.")
            seen_workers[name] = True
        elif not offline and seen_workers.get(name):
            send(f"✅ PC 렌더 워커 '{name}'가 다시 연결됐습니다." + (f" 기다리던 렌더 {waiting}개를 처리합니다." if waiting else ""))
            seen_workers.pop(name)
    for job_id, project, worker, beat in stuck:
        if not seen_jobs.get(job_id):
            send(f"⚠️ {project} 렌더가 PC({worker})에서 20분째 소식이 없습니다. 마지막 소식 {_local(beat)}")
            seen_jobs[job_id] = True
    live = {row[0] for row in stuck}
    return {"workers": seen_workers, "jobs": {key: True for key in seen_jobs if key in live}}
