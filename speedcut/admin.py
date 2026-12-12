"""`speedcut admin …` — 서버 관리 명령. 비밀번호·비밀값은 화면에 보이지 않게 입력받고, 출력하지 않습니다."""

from __future__ import annotations

import getpass
import json
from pathlib import Path
import sys

from speedcut import auth, db, vault
from speedcut.project import ENGINE, ProjectError, atomic_text, speedcut_home

ENV_KEYS = {  # .env 이름(대소문자 무시) → DB 이름
    "elevenlabs_api_key": "ELEVENLABS_API_KEY",
    "telegram_token": "telegram_token", "telegram_bot_token": "telegram_token",
    "telegram_channel": "telegram_channel", "telegram_chat_id": "telegram_channel",
}


def _secret(prompt: str, confirm: bool = False) -> str:
    if not sys.stdin.isatty():   # 스크립트에서 파이프로 넘길 때(한 줄)
        return sys.stdin.readline().rstrip("\n")
    value = getpass.getpass(prompt)
    if confirm and getpass.getpass("한 번 더: ") != value:
        raise ProjectError("두 번 입력한 값이 다릅니다.")
    return value


def _env_files() -> list[Path]:
    return [Path(ENGINE) / ".env", speedcut_home() / ".env"]


def _read_env(path: Path) -> dict[str, str]:
    found = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return found
    for line in lines:
        key, _, value = line.partition("=")
        name = ENV_KEYS.get(key.strip().lower())
        if name and value.strip():
            found[name] = value.strip().strip('"').strip("'")
    return found


def _strip_env(path: Path) -> None:
    """옮긴 키만 지우고 나머지 줄은 남깁니다. 남는 게 없으면 파일을 지웁니다."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    rest = [line for line in lines if line.partition("=")[0].strip().lower() not in ENV_KEYS]
    if any(line.strip() and not line.strip().startswith("#") for line in rest):
        atomic_text(path, "\n".join(rest) + "\n")
    else:
        path.unlink(missing_ok=True)


def import_secrets(delete_files: bool) -> list[str]:
    if not db.enabled():
        raise ProjectError("DB 설정(SPEEDCUT_DATABASE_URL)이 없습니다.")
    moved, sources = {}, []
    for path in _env_files():
        values = _read_env(path)
        if values:
            moved.update(values)
            sources.append(path)
    home = speedcut_home()
    for kind, name in (("client", "youtube_client"), ("token", "youtube_token")):
        path = home / f"youtube_{kind}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data:
            moved[name] = json.dumps(data, ensure_ascii=False)
            sources.append(path)
    for name, value in moved.items():
        vault.put(name, value)
    for name, value in moved.items():   # 다시 읽어 똑같이 풀리는지 확인한 뒤에만 원본을 지웁니다
        if vault.get(name) != value:
            raise ProjectError(f"{name}을 DB에서 다시 읽은 값이 다릅니다. 원본 파일은 그대로 둡니다.")
    if delete_files:
        for path in sources:
            if path.suffix == ".json":
                path.unlink(missing_ok=True)
            else:
                _strip_env(path)
    auth.audit("secrets.import", detail={"names": sorted(moved), "deleted_files": delete_files})
    return sorted(moved)


def run(args) -> None:
    command = args.command
    if command == "user-add":
        auth.add_user(args.name, _secret("새 비밀번호: ", confirm=True))
        print(f"사용자 {args.name}을 만들었습니다.")
    elif command == "passwd":
        auth.set_password(args.name, _secret("새 비밀번호: ", confirm=True))
        print(f"{args.name}의 비밀번호를 바꾸고 기존 로그인을 모두 풀었습니다.")
    elif command in {"user-disable", "user-enable"}:
        auth.set_disabled(args.name, command == "user-disable")
        print("바꿨습니다.")
    elif command == "users":
        for row in auth.users():
            print(f"{row['name']:<20} {'막힘' if row['disabled'] else '사용'}  세션 {row['sessions']}  만든 날 {row['created_at']}")
    elif command == "logout-all":
        print(f"세션 {auth.revoke_all(args.name)}개를 끝냈습니다.")
    elif command == "secrets":
        for name, at in vault.names():
            print(f"{name:<24} {vault.KNOWN.get(name, ''):<32} {at}")
    elif command == "secret-set":
        value = _secret(f"{args.name} 값: ")
        vault.put(args.name, value or None)
        auth.audit("secret.set", detail={"name": args.name})
        print("저장했습니다." if value else "지웠습니다.")
    elif command == "secrets-import":
        names = import_secrets(args.delete_files)
        print("DB로 옮긴 비밀값:", ", ".join(names) or "없음")
        if args.delete_files:
            print("원본 파일에서 옮긴 값을 지웠습니다.")
    elif command == "worker-add":
        from speedcut import renderq

        value = renderq.add_worker(args.name)
        auth.audit("worker.add", detail={"name": args.name})
        if sys.stdout.isatty():
            print("PC에서 `speedcut worker login --server <주소>`에 아래 토큰을 넣으세요. 다시 보여 주지 않습니다.")
        print(value)
    elif command == "worker-revoke":
        from speedcut import renderq

        print("끊었습니다." if renderq.revoke_worker(args.name) else "없거나 이미 끊긴 워커입니다.")
        auth.audit("worker.revoke", detail={"name": args.name})
    elif command == "workers":
        from speedcut import renderq

        for row in renderq.workers():
            seen = row["last_seen"].isoformat(timespec="seconds") if row["last_seen"] else "-"
            print(f"{row['name']:<20} {'끊김' if row['revoked'] else '사용'}  마지막 접속 {seen}")
    elif command == "render-jobs":
        from speedcut import renderq

        for row in renderq.jobs():
            print(row["created_at"].isoformat(timespec="seconds"), row["status"], row["kind"], row["project"],
                  row["worker"] or "-", (row["error"] or "")[:80])
    elif command == "audit":
        for row in reversed(auth.recent(args.limit)):
            print(row["at"], row["user"] or "-", row["ip"] or "-", row["action"], json.dumps(row["detail"], ensure_ascii=False))
