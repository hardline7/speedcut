"""Voice Studio: 이 PC에서 도는 로컬 음성 엔진(http://127.0.0.1:3900)으로 내레이션을 만듭니다.

목소리 id는 "vs:<Voice Studio 프로필 id>"입니다. 기본값은 첫 번째 프로필입니다.
SPEEDCUT_VOICESTUDIO_VOICE에 원하는 프로필 이름을 지정할 수 있습니다.

서버(SPEEDCUT_RENDER=remote)에서는 Voice Studio에 직접 닿지 않습니다. 그래서
- PC 워커가 목소리 목록과 미리 듣기 샘플을 서버에 올려 두고(서버는 그 목록을 씁니다),
- 음성 만들기도 렌더처럼 PC 워커에 맡깁니다(renderq 작업 종류 "voice").
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from speedcut.project import ProjectError, atomic_text, json_text, speedcut_home

PREFIX = "vs:"
SEED = 42                 # 같은 문장은 같은 억양으로(다시 만들어도 들쭉날쭉하지 않게)
PROFILE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SAMPLE_TEXT = "안녕하세요. 이 목소리로 영상의 내레이션을 읽어 드릴게요. 핵심만 쉽고 분명하게 전해 드립니다."


def url() -> str:
    return (os.environ.get("SPEEDCUT_VOICESTUDIO_URL") or "http://127.0.0.1:3900").rstrip("/")


def default_name() -> str:
    return (os.environ.get("SPEEDCUT_VOICESTUDIO_VOICE") or "").strip().casefold()


def remote() -> bool:
    from speedcut import renderq

    return renderq.enabled()


# ---- 이 PC의 Voice Studio API --------------------------------------------------------

def _open(path: str, *, data: bytes | None = None, headers: dict | None = None, timeout: float = 10):
    try:
        return urlopen(Request(url() + path, data=data, method="POST" if data is not None else "GET",
                               headers=headers or {}), timeout=timeout)
    except HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise ProjectError(f"Voice Studio가 거절했습니다({exc.code}): {detail}") from exc
    except (URLError, OSError) as exc:
        raise ProjectError(f"Voice Studio({url()})에 연결하지 못했습니다. 이 PC에서 Voice Studio를 켜 주세요.") from exc


def local_profiles() -> list[dict]:
    """Voice Studio에 저장된 목소리(프로필) 목록. version은 참고 음성이 바뀌면 달라집니다."""
    with _open("/profiles") as response:
        rows = json.loads(response.read())
    found = []
    for row in rows if isinstance(rows, list) else []:
        profile = str(row.get("id") or "")
        if not PROFILE_ID.fullmatch(profile) or row.get("is_demo"):
            continue
        version = hashlib.sha1(json.dumps([row.get("audio_url"), row.get("ref_text"), row.get("ref_audio_path")],
                                          ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
        found.append({"profile": profile, "name": str(row.get("name") or profile)[:40],
                      "kind": str(row.get("kind") or "")[:20], "version": version})
    return found


def _multipart(fields: dict) -> tuple[bytes, str]:
    boundary = "speedcut" + uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        if value is None:
            continue
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8"))
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def speak(profile: str, text: str, target: Path) -> Path:
    """한 문장을 wav로 만듭니다(Voice Studio /generate)."""
    if not PROFILE_ID.fullmatch(profile):
        raise ProjectError("Voice Studio 목소리 id가 맞지 않습니다.")
    body, kind = _multipart({"text": text, "language": "ko", "profile_id": profile, "seed": SEED})
    part = target.with_suffix(".part.wav")
    target.parent.mkdir(parents=True, exist_ok=True)
    with _open("/generate", data=body, headers={"Content-Type": kind}, timeout=600) as response:
        if "audio" not in (response.headers.get("Content-Type") or ""):
            raise ProjectError("Voice Studio가 음성 대신 다른 응답을 보냈습니다: " + response.read()[:200].decode("utf-8", "replace"))
        part.write_bytes(response.read())
    if part.stat().st_size < 1000:
        part.unlink(missing_ok=True)
        raise ProjectError("Voice Studio가 빈 음성을 돌려줬습니다.")
    part.replace(target)
    return target


# ---- 목소리 목록(서버는 워커가 올려 둔 목록, PC는 바로 물어봄) ----------------------------------

def store() -> Path:
    return speedcut_home() / "cache" / "voicestudio"


def save_catalog(rows: list[dict], worker: str) -> list[str]:
    """워커가 알려 준 목록을 저장하고, 샘플이 없거나 낡은 프로필 id를 돌려줍니다."""
    clean = []
    for row in rows[:100]:
        profile, version = str(row.get("profile") or ""), str(row.get("version") or "")
        if PROFILE_ID.fullmatch(profile) and re.fullmatch(r"[0-9a-f]{1,40}", version):
            clean.append({"profile": profile, "name": str(row.get("name") or profile)[:40],
                          "kind": str(row.get("kind") or "")[:20], "version": version})
    folder = store()
    folder.mkdir(parents=True, exist_ok=True)
    atomic_text(folder / "catalog.json", json_text({"worker": worker, "voices": clean}))
    return [row["profile"] for row in clean if _sample_version(row["profile"]) != row["version"]]


def _sample_version(profile: str) -> str | None:
    try:
        return (store() / f"{profile}.version").read_text(encoding="utf-8").strip()
    except OSError:
        return None


def save_sample(profile: str, version: str, source: Path) -> None:
    if not PROFILE_ID.fullmatch(profile) or not re.fullmatch(r"[0-9a-f]{1,40}", version):
        raise ProjectError("목소리 id가 맞지 않습니다.")
    source.replace(store() / f"{profile}.wav")
    atomic_text(store() / f"{profile}.version", version)


def _rows() -> list[dict]:
    if remote():
        try:
            return json.loads((store() / "catalog.json").read_text(encoding="utf-8")).get("voices") or []
        except (OSError, ValueError):
            return []
    try:
        return local_profiles()
    except ProjectError:
        return []


def catalog() -> list[dict]:
    """대시보드용 목록: 기본 목소리가 맨 앞, default 표시."""
    rows = [{"id": PREFIX + row["profile"], "name": row["name"], "gender": "other", "kind": "Voice Studio",
             "tone": "설계 목소리" if row.get("kind") == "design" else "클론 목소리" if row.get("kind") == "clone" else ""}
            for row in _rows()]
    wanted = default_name()
    if wanted:
        rows.sort(key=lambda row: row["name"].casefold() != wanted)
    if rows:
        rows[0]["default"] = True
    return rows


def default_voice() -> str | None:
    rows = catalog()
    return rows[0]["id"] if rows else None


def profile_version(voice: str) -> str | None:
    profile = voice.removeprefix(PREFIX)
    return next((row.get("version") for row in _rows() if row["profile"] == profile), None)


def find(voice: str) -> dict | None:
    if not voice.startswith(PREFIX):
        return None
    return next((row for row in catalog() if row["id"] == voice), None)


def sample(voice: str, cache: Path) -> Path:
    row = find(voice)
    if row is None:
        raise ProjectError("목소리를 다시 골라 주세요.")
    profile = voice[len(PREFIX):]
    if remote():
        found = store() / f"{profile}.wav"
        if not found.is_file():
            raise ProjectError("PC 워커가 아직 이 목소리의 미리 듣기를 올리지 않았습니다. 잠시 뒤 다시 눌러 주세요.")
        return found
    target = cache / f"vs-{profile}.wav"
    if target.is_file() and target.stat().st_size > 1000:
        return target
    return speak(profile, SAMPLE_TEXT, target)


# ---- 내레이션 -----------------------------------------------------------------------

def synthesize_here(script: dict, folder: Path, voice: str, speed: float, log=print) -> dict:
    """이 PC의 Voice Studio로 줄마다 만들고, 앞뒤 무음을 잘라 24kHz 모노 wav와 dur.json으로 맞춥니다."""
    import wave

    from speedcut.film.voice import smooth
    from speedcut.media import ffmpeg

    profile = voice[len(PREFIX):]
    if not voice.startswith(PREFIX) or not PROFILE_ID.fullmatch(profile):
        raise ProjectError("Voice Studio 목소리 id가 맞지 않습니다.")
    rows = script["lines"]
    cache = folder / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    lines, durations = [], {}
    log(f"Voice Studio · {script.get('voice_name') or profile} 목소리로 {len(rows)}줄을 만듭니다.")
    for row in rows:
        text = smooth(row.get("tts") or row["narration"])
        key = hashlib.sha1(json.dumps([profile, SEED, text], ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        raw = cache / f"{row['id']}-{key}.wav"
        if not raw.is_file():
            speak(profile, text, raw)
        wav = folder / f"{row['id']}.wav"
        trim = "silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse"
        ffmpeg("-i", raw, "-af", f"{trim},atempo={speed}", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", wav)
        with wave.open(str(wav), "rb") as handle:
            durations[str(row["id"])] = round(handle.getnframes() / handle.getframerate(), 3)
        lines.append({"id": row["id"], "text": row["caption"], "say": row["narration"], "voice": voice})
    atomic_text(folder / "lines.json", json_text(lines))
    atomic_text(folder / "dur.json", json_text(durations))
    total = round(sum(durations.values()), 2)
    log(f"음성 {len(lines)}줄, 합계 {total}초 (Voice Studio)")
    return {"voice": voice, "provider": "voicestudio", "durations": durations, "total_sec": total}


def worker_request(script: dict, voice: str, speed: float) -> dict:
    from speedcut.film.voice import decimal_pronunciation

    lines = [{key: row.get(key) for key in ("id", "caption", "narration", "tts")} for row in script["lines"]]
    for line in lines:
        text = line["tts"] or line["narration"]
        if (spoken := decimal_pronunciation(text)) != text:
            line["tts"] = spoken
    return {"script": {"lines": lines, "voice_name": script.get("voice_name")}, "voice": voice, "speed": speed}


def synthesize(script: dict, folder: Path, voice: str, speed: float, log=print) -> dict:
    """서버면 PC 워커에 맡기고, PC면 바로 만듭니다."""
    row = find(voice)
    script = {**script, "voice_name": row["name"] if row else None}
    if not remote():
        return synthesize_here(script, folder, voice, speed, log)
    from speedcut import renderq

    folder.mkdir(parents=True, exist_ok=True)
    text = json_text(worker_request(script, voice, speed))
    atomic_text(folder / "request.json", text)
    (folder / "result.json").unlink(missing_ok=True)
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
    renderq.wait(folder, "voice", "voicestudio", digest, log=log, project=folder.parent.parent.name,
                 expect="result.json", what="음성")
    return json.loads((folder / "result.json").read_text(encoding="utf-8"))
