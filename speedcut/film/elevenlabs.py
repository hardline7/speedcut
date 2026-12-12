"""ElevenLabs 음성: 한국어 목소리 목록(최근 1년 사용량 순), 미리 듣기, 줄별 내레이션.

API 키는 환경 변수 ELEVENLABS_API_KEY 또는 엔진 폴더나 데이터 폴더(~/SPEEDCUT)의 .env에서 읽습니다.
키는 화면이나 기록에 남기지 않습니다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from speedcut.project import ENGINE, ProjectError, atomic_text, json_text, speedcut_home

API = "https://api.elevenlabs.io"
MODEL = "eleven_v4"                # 오디오 태그([confident] 등)와 … 강조를 알아듣는 모델
FALLBACK = "eleven_multilingual_v2"  # v4가 실패하면 태그를 뗀 원고로 다시 만듭니다
PER_GENDER = 10
CATALOG_TTL = 24 * 60 * 60
VOICE_ID = re.compile(r"^[A-Za-z0-9]{16,40}$")
# 사용자가 고른 기본 목소리(이름 기준). 각 성별 목록 맨 위에 두고, 새 프로젝트는 여성 기본으로 시작합니다.
DEFAULTS = {"female": "Han", "male": "Yohan Koo"}
NEWS = "Jisoo"   # 토막 뉴스(금융·생활의 보도성 아이템) 목소리


def api_key() -> str | None:
    from speedcut import vault

    if vault.enabled():   # 서버: DB에 암호화해 둔 값만 씁니다(파일·환경 변수는 보지 않음)
        return (vault.get("ELEVENLABS_API_KEY") or "").strip() or None
    key = os.environ.get("ELEVENLABS_API_KEY")
    if key:
        return key.strip()
    for folder in (ENGINE, speedcut_home()):
        env = Path(folder) / ".env"
        try:
            for line in env.read_text(encoding="utf-8").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "ELEVENLABS_API_KEY" and value.strip():
                    return value.strip().strip('"').strip("'")
        except OSError:
            continue
    return None


def _request(path: str, *, body: dict | None = None, query: dict | None = None, timeout: int = 60) -> bytes:
    key = api_key()
    if not key:
        raise ProjectError("ElevenLabs API 키(ELEVENLABS_API_KEY)가 없습니다.")
    url = API + path + (("?" + urlencode(query)) if query else "")
    headers = {"xi-api-key": key, **({"Content-Type": "application/json"} if body is not None else {})}
    try:
        with urlopen(Request(url, headers=headers, data=json.dumps(body).encode("utf-8") if body is not None else None),
                     timeout=timeout) as response:
            return response.read()
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        if exc.code == 401:
            raise ProjectError("ElevenLabs API 키가 맞지 않습니다.") from exc
        if exc.code in (402, 429) or "quota" in detail.lower():
            raise ProjectError("ElevenLabs 사용량 한도에 걸렸습니다. 요금제나 남은 글자 수를 확인해 주세요.") from exc
        raise ProjectError(f"ElevenLabs 요청이 실패했습니다({exc.code}): {detail}") from exc
    except URLError as exc:
        raise ProjectError("ElevenLabs에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from exc


def usage() -> dict:
    data = json.loads(_request("/v1/user/subscription", timeout=30))
    used, limit = data.get("character_count") or 0, data.get("character_limit") or 0
    return {"tier": data.get("tier"), "used": used, "limit": limit, "left": max(0, limit - used)}


def _tone(voice: dict) -> str:
    name = voice.get("name") or ""
    described = name.split(" - ", 1)[1] if " - " in name else ""
    parts = [described or voice.get("descriptive") or "", (voice.get("use_case") or "").replace("_", " ")]
    return " · ".join(part for part in parts if part)[:60]


def catalog(cache: Path | None = None, *, refresh: bool = False) -> list[dict]:
    """ElevenLabs 라이브러리의 한국어 목소리를 성별마다 최근 1년 사용량 순으로 10개씩. 하루 동안 저장해 두고 씁니다."""
    path = cache or speedcut_home() / "cache" / "elevenlabs_voices.json"
    if not refresh:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if time.time() - saved.get("at", 0) < CATALOG_TTL and saved.get("voices"):
                return saved["voices"]
        except (OSError, ValueError):
            pass
    rows = []
    for gender in ("female", "male"):
        data = json.loads(_request("/v1/shared-voices", query={
            "language": "ko", "gender": gender, "page_size": PER_GENDER, "sort": "usage_character_count_1y"}, timeout=30))
        for rank, voice in enumerate(data.get("voices") or [], 1):
            rows.append({"id": voice["voice_id"], "name": (voice.get("name") or "").split(" - ")[0].strip()[:30],
                         "gender": gender, "kind": f"ElevenLabs · 사용량 {rank}위", "tone": _tone(voice),
                         "preview_url": voice.get("preview_url")})
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, json_text({"at": time.time(), "voices": rows}))
    return rows


def ordered(rows: list[dict]) -> list[dict]:
    """성별마다 기본 목소리를 맨 위로 올리고 "기본" 표시를 붙입니다(나머지는 사용량 순 그대로)."""
    out = []
    for gender in ("female", "male"):
        group = [dict(row) for row in rows if row["gender"] == gender]
        wanted = DEFAULTS.get(gender, "").casefold()
        group.sort(key=lambda row: row["name"].casefold() != wanted)
        for row in group:
            row["default"] = row["name"].casefold() == wanted
        out.extend(group)
    return out


def preview(voice: dict, target: Path) -> Path:
    """라이브러리가 주는 미리 듣기 파일을 받아 둡니다(글자 사용량이 들지 않음)."""
    url = voice.get("preview_url")
    if not url or not url.startswith("https://"):
        raise ProjectError("이 목소리는 미리 듣기 파일이 없습니다.")
    part = target.with_suffix(".part")
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as response:
        part.write_bytes(response.read())
    part.replace(target)
    return target


STABILITY = 0.8   # 높을수록 줄마다 톤이 덜 흔들립니다(0.5였을 때 줄마다 말투가 달라졌음)
SEED = 20261204   # 같은 목소리·설정이면 매번 비슷한 결이 나오게 고정


def _speech(voice_id: str, body: dict) -> tuple[bytes, str | None]:
    """음성 한 줄을 받고, 다음 줄을 이어 붙일 때 쓸 request-id를 함께 돌려줍니다."""
    key = api_key()
    if not key:
        raise ProjectError("ElevenLabs API 키(ELEVENLABS_API_KEY)가 없습니다.")
    url = f"{API}/v1/text-to-speech/{voice_id}?" + urlencode({"output_format": "mp3_44100_128"})
    try:
        with urlopen(Request(url, data=json.dumps(body).encode("utf-8"),
                             headers={"xi-api-key": key, "Content-Type": "application/json"}), timeout=120) as response:
            return response.read(), response.headers.get("request-id")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        if exc.code == 401:
            raise ProjectError("ElevenLabs API 키가 맞지 않습니다.") from exc
        if exc.code in (402, 429) or "quota" in detail.lower():
            raise ProjectError("ElevenLabs 사용량 한도에 걸렸습니다. 요금제나 남은 글자 수를 확인해 주세요.") from exc
        raise ProjectError(f"ElevenLabs 요청이 실패했습니다({exc.code}): {detail}") from exc
    except URLError as exc:
        raise ProjectError("ElevenLabs에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from exc


def speak(voice_id: str, text: str, target: Path, *, previous: str | None = None, following: str | None = None,
          previous_ids: list[str] | None = None) -> str | None:
    """한 줄을 mp3로 만들고 request-id를 돌려줍니다. text 맨 앞의 오디오 태그는 영상 전체에 같은 것 하나만 씁니다.
    앞 줄들의 request-id(previous_ids)를 넘겨 이어 말하듯 톤을 맞추고, 없으면 앞뒤 문장을 문맥으로 넘깁니다."""
    if not VOICE_ID.fullmatch(voice_id):
        raise ProjectError("ElevenLabs 목소리 ID를 확인해 주세요.")
    body = {"text": text, "model_id": MODEL, "seed": SEED,
            "voice_settings": {"stability": STABILITY, "similarity_boost": 0.8}}
    if previous_ids:
        body["previous_request_ids"] = previous_ids[-3:]
    elif previous:
        body["previous_text"] = plain(previous)
    if following:
        body["next_text"] = plain(following)
    try:
        audio, request_id = _speech(voice_id, body)
    except ProjectError as exc:
        if "한도" in str(exc) or "키" in str(exc):
            raise
        body = {"text": plain(text), "model_id": FALLBACK, "seed": SEED, "previous_text": plain(previous or ""),
                "voice_settings": {"stability": STABILITY, "similarity_boost": 0.8, "style": 0.0, "use_speaker_boost": True}}
        audio, request_id = _speech(voice_id, body)
    target.write_bytes(audio)
    return request_id


def plain(text: str) -> str:
    """오디오 태그를 뺀 글(앞뒤 문맥용, 예전 모델용)."""
    return " ".join(re.sub(r"\[[^\[\]]{1,60}\]", "", text).split())
