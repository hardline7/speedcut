"""비밀값 보관: DB가 켜져 있으면 AES-256-GCM으로 암호화해 secrets 테이블에, 아니면 None(호출한 쪽이 예전 파일 방식으로).

마스터 키(32바이트)는 systemd 자격증명으로 서비스에만 넘깁니다:
  $CREDENTIALS_DIRECTORY/speedcut-master-key  (LoadCredentialEncrypted=speedcut-master-key)
테스트·수동 실행용으로 SPEEDCUT_MASTER_KEY_FILE로 파일 경로를 줄 수도 있습니다.
키 파일 내용은 base64(44자) 또는 hex(64자) 또는 32바이트 그대로입니다.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from pathlib import Path

from speedcut import db
from speedcut.project import ProjectError

KEY_NAME = "speedcut-master-key"

# 저장하는 이름 (설명은 관리 명령 목록에 보입니다)
KNOWN = {
    "ELEVENLABS_API_KEY": "ElevenLabs API 키",
    "telegram_token": "텔레그램 봇 토큰",
    "telegram_channel": "텔레그램 채팅방 id",
    "youtube_client": "YouTube OAuth 클라이언트(JSON)",
    "youtube_token": "YouTube 갱신 토큰(JSON)",
    "youtube_oauth_pending": "YouTube 로그인 진행 중 정보(JSON, 잠깐만 씀)",
}


def enabled() -> bool:
    return db.enabled()


def _key_path() -> Path | None:
    if os.environ.get("SPEEDCUT_MASTER_KEY_FILE"):
        return Path(os.environ["SPEEDCUT_MASTER_KEY_FILE"])
    if os.environ.get("CREDENTIALS_DIRECTORY"):
        return Path(os.environ["CREDENTIALS_DIRECTORY"]) / KEY_NAME
    return None


def parse_key(raw: bytes) -> bytes:
    if len(raw) == 32:
        return raw
    text = raw.strip()
    try:
        if len(text) == 64:
            return binascii.unhexlify(text)
        key = base64.b64decode(text, validate=True)
        if len(key) == 32:
            return key
    except (binascii.Error, ValueError):
        pass
    raise ProjectError("마스터 키 형식이 맞지 않습니다(32바이트: base64 또는 hex).")


def _key() -> bytes:
    path = _key_path()
    if not path:
        raise ProjectError("마스터 키가 없습니다. 서비스(systemd 자격증명)로 실행하거나 SPEEDCUT_MASTER_KEY_FILE을 주세요.")
    try:
        return parse_key(path.read_bytes())
    except OSError as exc:
        raise ProjectError("마스터 키를 읽지 못했습니다.") from exc


def seal(key: bytes, name: str, value: str) -> tuple[bytes, bytes]:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    return nonce, AESGCM(key).encrypt(nonce, value.encode("utf-8"), name.encode("utf-8"))   # 이름을 AAD로 묶어 행 바꿔치기를 막습니다


def unseal(key: bytes, name: str, nonce: bytes, ciphertext: bytes) -> str:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        return AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), name.encode("utf-8")).decode("utf-8")
    except InvalidTag as exc:
        raise ProjectError(f"비밀값 {name}을 풀지 못했습니다(마스터 키가 다르거나 값이 바뀌었습니다).") from exc


def get(name: str) -> str | None:
    if not enabled():
        return None
    key = _key()
    with db.connect() as conn:
        row = conn.execute("SELECT nonce, ciphertext FROM secrets WHERE name = %s", (name,)).fetchone()
    return unseal(key, name, *row) if row else None


def put(name: str, value: str | None) -> None:
    if not enabled():
        raise ProjectError("DB가 꺼져 있어 비밀값을 저장할 수 없습니다.")
    with db.connect() as conn:
        if value is None:
            conn.execute("DELETE FROM secrets WHERE name = %s", (name,))
            return
        nonce, ciphertext = seal(_key(), name, value)
        conn.execute("INSERT INTO secrets(name, nonce, ciphertext) VALUES (%s, %s, %s) "
                     "ON CONFLICT (name) DO UPDATE SET nonce = EXCLUDED.nonce, ciphertext = EXCLUDED.ciphertext, updated_at = now()",
                     (name, nonce, ciphertext))


def get_json(name: str) -> dict:
    text = get(name)
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def put_json(name: str, data: dict | None) -> None:
    put(name, None if data is None else json.dumps(data, ensure_ascii=False))


def names() -> list[tuple[str, str]]:
    """저장된 이름과 바뀐 시각(값은 보여 주지 않습니다)."""
    with db.connect() as conn:
        rows = conn.execute("SELECT name, updated_at FROM secrets ORDER BY name").fetchall()
    return [(name, at.isoformat(timespec="seconds")) for name, at in rows]
