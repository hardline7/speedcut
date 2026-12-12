"""음성: Voice Studio(기본, PC의 로컬 엔진) · ElevenLabs(API 키가 있으면) · edge-tts로 한국어 내레이션을 줄마다 만듭니다.

Voice Studio: speedcut/film/voicestudio.py (목소리 id "vs:…"). 영상마다 고른 목소리가 곧 엔진입니다.
ElevenLabs: speedcut/film/elevenlabs.py. 키가 없거나 연결에 실패하면 아래 edge-tts 목록을 씁니다.

Microsoft의 온라인 음성 서비스라 인터넷이 필요합니다. 상업적으로 쓰기 전에 Microsoft 약관을 확인해 주세요.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from speedcut.film import elevenlabs, lemo, voicestudio
from speedcut.project import ProjectError, atomic_text, data_hash, file_hash, json_text

# edge-tts에서 한국어를 읽을 수 있는 목소리 전부입니다(한국어 전용 3개 + 한국어도 읽는 다국어 7개).
# 다국어 목소리는 억양이 조금 섞일 수 있어 미리 듣기로 골라 주세요.
EDGE_CATALOG = [
    {"id": "ko-KR-SunHiNeural", "name": "선히", "gender": "female", "kind": "한국어", "tone": "밝고 또렷함"},
    {"id": "en-US-AvaMultilingualNeural", "name": "에이바", "gender": "female", "kind": "다국어", "tone": "표현력 있고 친근함"},
    {"id": "en-US-EmmaMultilingualNeural", "name": "엠마", "gender": "female", "kind": "다국어", "tone": "쾌활하고 대화체"},
    {"id": "pt-BR-ThalitaMultilingualNeural", "name": "탈리타", "gender": "female", "kind": "다국어", "tone": "부드럽고 친근함"},
    {"id": "ko-KR-InJoonNeural", "name": "인준", "gender": "male", "kind": "한국어", "tone": "차분하고 신뢰감"},
    {"id": "ko-KR-HyunsuMultilingualNeural", "name": "현수", "gender": "male", "kind": "한국어·다국어", "tone": "친근하고 밝음"},
    {"id": "en-US-AndrewMultilingualNeural", "name": "앤드루", "gender": "male", "kind": "다국어", "tone": "따뜻하고 자신감"},
    {"id": "en-US-BrianMultilingualNeural", "name": "브라이언", "gender": "male", "kind": "다국어", "tone": "편안하고 캐주얼"},
    {"id": "en-AU-WilliamMultilingualNeural", "name": "윌리엄", "gender": "male", "kind": "다국어", "tone": "친근하고 긍정적"},
    {"id": "it-IT-GiuseppeMultilingualNeural", "name": "주세페", "gender": "male", "kind": "다국어", "tone": "친근하고 긍정적"},
]
EDGE_VOICES = {row["id"]: f"{row['name']} ({'여성' if row['gender'] == 'female' else '남성'}, {row['kind']})" for row in EDGE_CATALOG}
DEFAULT_VOICE = "ko-KR-SunHiNeural"
# 내레이션 재생 속도(1.15 = 115%). 음높이는 그대로 두고 빠르게 합니다. SPEEDCUT_VOICE_SPEED로 바꿀 수 있습니다.
SPEED = min(1.5, max(0.8, float(os.environ.get("SPEEDCUT_VOICE_SPEED") or 1.15)))
CATALOG, VOICES = EDGE_CATALOG, EDGE_VOICES   # 예전 이름(edge-tts 목록)
SAMPLE_TEXT = "안녕하세요. 이 목소리로 영상의 내레이션을 읽어 드릴게요. 핵심만 쉽고 분명하게 전해 드립니다."


def provider() -> str:
    return "elevenlabs" if elevenlabs.api_key() else "edge"


def catalog() -> tuple[str, list[dict]]:
    """(사용 중인 음성 서비스, 목소리 목록). ElevenLabs 목록을 못 받으면 edge-tts 목록으로 돌아갑니다."""
    if provider() == "elevenlabs":
        try:
            return "elevenlabs", elevenlabs.ordered(elevenlabs.catalog())
        except ProjectError:
            pass
    return "edge", EDGE_CATALOG


ENGINES = ("voicestudio", "elevenlabs")   # 영상 만들 때 고르는 음성 엔진. 기본은 Voice Studio


def engine_of(voice: str) -> str:
    return "voicestudio" if voice.startswith(voicestudio.PREFIX) else "elevenlabs"


def engines() -> dict:
    """대시보드용: 엔진마다 목소리 목록과 기본 목소리. 두 번째 엔진은 ElevenLabs(키가 없으면 edge-tts)."""
    other, rows = catalog()
    studio = voicestudio.catalog()
    return {"voicestudio": {"provider": "voicestudio", "catalog": studio, "default_voice": studio[0]["id"] if studio else None},
            "elevenlabs": {"provider": other, "catalog": rows, "default_voice": _default_of(other, rows)}}


def _default_of(name: str, rows: list[dict]) -> str:
    if name != "elevenlabs" or not rows:
        return DEFAULT_VOICE
    return next((row["id"] for row in rows if row.get("default") and row["gender"] == "female"), rows[0]["id"])


def default_voice(engine: str = "elevenlabs") -> str:
    """engine="voicestudio"면 Voice Studio 기본 목소리, 목록이 비었으면 ElevenLabs 쪽 기본 목소리."""
    if engine == "voicestudio" and (found := voicestudio.default_voice()):
        return found
    name, rows = catalog()
    return _default_of(name, rows)


def news_voice(engine: str = "elevenlabs") -> str:
    """토막 뉴스 목소리. Voice Studio면 기본 목소리, ElevenLabs면 Jisoo(없으면 기본 목소리)."""
    if engine == "voicestudio" and (found := voicestudio.default_voice()):
        return found
    name, rows = catalog()
    if name == "elevenlabs":
        wanted = elevenlabs.NEWS.casefold()
        found = next((row["id"] for row in rows if row["name"].casefold() == wanted), None)
        if found:
            return found
    return default_voice()


def _eleven_row(voice: str) -> dict | None:
    if voice in EDGE_VOICES or not elevenlabs.api_key():
        return None
    try:
        return next((row for row in elevenlabs.catalog() if row["id"] == voice), None)
    except ProjectError:
        return None


def known(voice: str) -> bool:
    if voice.startswith(voicestudio.PREFIX):
        return voicestudio.find(voice) is not None
    return voice in EDGE_VOICES or _eleven_row(voice) is not None


def label(voice: str) -> str:
    if voice in EDGE_VOICES:
        return EDGE_VOICES[voice]
    if voice.startswith(voicestudio.PREFIX):
        found = voicestudio.find(voice)
        return f"{found['name']} (Voice Studio)" if found else voice
    row = _eleven_row(voice)
    return f"{row['name']} ({'여성' if row['gender'] == 'female' else '남성'}, ElevenLabs)" if row else voice


def sample(voice: str, cache: Path) -> Path:
    """미리 듣기용 짧은 샘플을 만들어 저장해 두고, 다음부터는 저장한 것을 돌려줍니다."""
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{voice}.mp3"
    if target.is_file() and target.stat().st_size > 1000:
        return target
    if voice.startswith(voicestudio.PREFIX):
        return voicestudio.sample(voice, cache)
    if voice not in EDGE_VOICES:
        row = _eleven_row(voice)
        if row is None:
            raise ProjectError("목소리를 다시 골라 주세요.")
        return elevenlabs.preview(row, target)
    part = target.with_suffix(".part.mp3")
    result = subprocess.run([str(lemo.python()), "-m", "edge_tts", "--voice", voice, "--text", SAMPLE_TEXT,
                             "--write-media", str(part)], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=120, env={**os.environ, "PYTHONUTF8": "1"})
    if result.returncode != 0 or not part.is_file():
        part.unlink(missing_ok=True)
        raise ProjectError("미리 듣기 샘플을 만들지 못했습니다. 인터넷 연결을 확인해 주세요.")
    part.replace(target)
    return target


TONES = {"news": "calm, confident news anchor", "explainer": "confident, upbeat explainer"}
PAUSES = re.compile(r"\s*(?:\.{2,}|[…—–,，、·])\s*")
NUMBER_NAMES = "영일이삼사오육칠팔구"
FRACTION_NAMES = NUMBER_NAMES + "공"
INTEGER_NAMES = FRACTION_NAMES + "십백천만억조경"
DECIMAL_UNITS = r"킬로미터|센티미터|도|배|초|원"
WRITTEN_DECIMAL = re.compile(
    r"(?<![A-Za-z0-9_.,])([0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,20})\.([0-9]+)[ \t]*"
    rf"(퍼센트(?:[ \t]*포인트)?|[%％][Pp]?|{DECIMAL_UNITS})"
)
SPOKEN_DECIMAL = re.compile(
    rf"(?<!\w)([{INTEGER_NAMES}]+(?:[ \t]+[{INTEGER_NAMES}]+)*)[ \t]*[점쩜][ \t]*"
    rf"([{FRACTION_NAMES}]+(?:[ \t]+[{FRACTION_NAMES}]+)*)"
    rf"(?:[ \t]*(퍼센트(?:[ \t]*포인트)?|프로)|(?=$|\W|(?:{DECIMAL_UNITS}|입니다)))"
)


def _integer_spelling(digits: str) -> str:
    groups = []
    for index, end in enumerate(range(len(digits), 0, -4)):
        group = digits[max(0, end - 4):end]
        words = []
        for offset, digit in enumerate(reversed(group)):
            if digit != "0":
                name = "" if digit == "1" and offset else NUMBER_NAMES[int(digit)]
                words.append(name + ("", "십", "백", "천")[offset])
        if words:
            groups.append("".join(reversed(words)) + ("", "만", "억", "조", "경")[index])
    return "".join(reversed(groups)) or "영"


def decimal_pronunciation(text: str) -> str:
    """숫자 발음만 TTS에 맞춥니다. 자막은 이 함수를 거치지 않습니다."""
    def written(match):
        whole, fraction, unit = match.groups()
        suffix = {"%": "퍼센트", "%p": "퍼센트포인트"}.get(unit.replace("％", "%").lower(), "".join(unit.split()))
        spoken_fraction = "".join(NUMBER_NAMES[int(digit)] for digit in fraction)
        return f"{_integer_spelling(whole.replace(',', ''))}쩜 {spoken_fraction}{suffix}"

    def spoken(match):
        whole, fraction, unit = match.groups(default="")
        return f"{''.join(whole.split())}쩜 {''.join(fraction.split())}{''.join(unit.split())}"

    return WRITTEN_DECIMAL.sub(written, SPOKEN_DECIMAL.sub(spoken, text))


def smooth(text: str) -> str:
    """녹음 원고에서 문장 중간 쉼을 만드는 기호(쉼표·말줄임표·줄표)를 뺍니다. '또, …이 년' 같은 어색한 끊김을 막습니다."""
    return " ".join(PAUSES.sub(" ", decimal_pronunciation(elevenlabs.plain(text))).split())


def tone_of(script: dict) -> str:
    """영상 전체에 쓸 말투 태그 하나(대본 AI가 정한 tone, 없으면 형식에 맞는 기본값)."""
    tone = " ".join(str(script.get("tone") or "").split())
    if tone and len(tone) <= 50 and all(ch.isascii() and (ch.isalpha() or ch in " ,-") for ch in tone):
        return tone
    return TONES["news" if script.get("format") == "news" else "explainer"]


def _synthesize_eleven(script: dict, folder: Path, voice: str, log) -> dict:
    """ElevenLabs로 줄마다 mp3를 만들고, 앞뒤 무음을 잘라 24kHz 모노 wav와 dur.json으로 맞춥니다."""
    import hashlib
    import wave

    from speedcut.media import ffmpeg

    rows = script["lines"]
    context = script.get("voice_context", rows)
    positions = {row["id"]: index for index, row in enumerate(context)}
    cache = folder / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    lines, durations, spent, ids = [], {}, 0, []
    last = -1
    tone = tone_of(script)
    log(f"ElevenLabs · {label(voice)} 목소리로 {len(rows)}줄을 만듭니다(톤 고정: {tone}).")
    for row in rows:
        index = positions[row["id"]]
        if index != last + 1:
            ids.clear()
        last = index
        # 줄마다 말투 태그를 바꾸면 톤이 들쭉날쭉해집니다. 영상 전체에 같은 태그 하나만 붙이고, 줄 안의 강조(…, —)만 살립니다.
        text = f"[{tone}] " + smooth(row.get("tts") or row["narration"])
        settings = [elevenlabs.MODEL, elevenlabs.STABILITY, elevenlabs.SEED]
        key = hashlib.sha1(json.dumps([voice, settings, text, ids[-3:]], ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        mp3 = cache / f"{row['id']}-{key}.mp3"
        stored = mp3.with_suffix(".id")
        if not mp3.is_file():
            request_id = elevenlabs.speak(voice, text, mp3, previous=context[index - 1]["narration"] if index else None,
                                          following=context[index + 1]["narration"] if index + 1 < len(context) else None,
                                          previous_ids=ids)
            if request_id:
                stored.write_text(request_id, encoding="utf-8")
            spent += len(elevenlabs.plain(text))
        if stored.is_file():
            ids.append(stored.read_text(encoding="utf-8").strip())
        wav = folder / f"{row['id']}.wav"
        trim = "silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse"
        ffmpeg("-i", mp3, "-af", f"{trim},atempo={SPEED}", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", wav)
        with wave.open(str(wav), "rb") as handle:
            durations[str(row["id"])] = round(handle.getnframes() / handle.getframerate(), 3)
        lines.append({"id": row["id"], "text": row["caption"], "say": row["narration"], "voice": voice})
    atomic_text(folder / "lines.json", json_text(lines))
    atomic_text(folder / "dur.json", json_text(durations))
    total = round(sum(durations.values()), 2)
    log(f"음성 {len(lines)}줄, 합계 {total}초 (ElevenLabs 이번에 {spent}자 사용)")
    return {"voice": voice, "provider": "elevenlabs", "durations": durations, "total_sec": total}


def _speed_up(folder: Path, ids: list) -> dict:
    """edge-tts로 만든 줄을 SPEED 배속으로 바꾸고(음높이 유지) 길이를 다시 잽니다."""
    import wave

    from speedcut.media import ffmpeg

    durations = {}
    for line_id in ids:
        wav = folder / f"{line_id}.wav"
        fast = folder / f"{line_id}.fast.wav"
        ffmpeg("-i", wav, "-af", f"atempo={SPEED}", "-c:a", "pcm_s16le", fast)
        fast.replace(wav)
        with wave.open(str(wav), "rb") as handle:
            durations[str(line_id)] = round(handle.getnframes() / handle.getframerate(), 3)
    atomic_text(folder / "dur.json", json_text(durations))
    return durations


def _synthesize(script: dict, folder: Path, voice: str, *, log=print) -> dict:
    if not known(voice):
        raise ProjectError("목소리를 다시 골라 주세요." + (" Voice Studio 목록에 없는 목소리입니다(PC 워커·Voice Studio가 켜져 있는지 확인해 주세요)."
                                                    if voice.startswith(voicestudio.PREFIX) else ""))
    if voice.startswith(voicestudio.PREFIX):
        folder.mkdir(parents=True, exist_ok=True)
        return voicestudio.synthesize(script, folder, voice, SPEED, log=log)
    if voice not in EDGE_VOICES:
        folder.mkdir(parents=True, exist_ok=True)
        return _synthesize_eleven(script, folder, voice, log)
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"id": row["id"], "text": row["caption"], "say": _edge_line(row), "voice": voice}
             for row in script["lines"]]
    atomic_text(folder / "lines.json", json_text(lines))
    lib = lemo.library()
    log(f"edge-tts · {EDGE_VOICES[voice]} 목소리로 {len(lines)}줄을 만듭니다.")
    result = subprocess.run([str(lemo.python()), str(lib / "core" / "tts" / "tts_zh.py"), str(folder / "lines.json"),
                             str(folder), "--voice", voice], cwd=lib, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900, env={**os.environ, "PYTHONUTF8": "1"})
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()[-3:]
        raise ProjectError("음성을 만들지 못했습니다" + (" (인터넷 연결을 확인해 주세요)" if result.returncode == 2 else "")
                           + ": " + " / ".join(detail)[:400])
    missing = [row["id"] for row in lines if not (folder / f"{row['id']}.wav").is_file()]
    if missing:
        raise ProjectError(f"음성 파일이 빠졌습니다: {missing}")
    durations = _speed_up(folder, [row["id"] for row in lines]) if SPEED != 1 else         json.loads((folder / "dur.json").read_text(encoding="utf-8"))
    total = round(sum(float(value) for value in durations.values()), 2)
    log(f"음성 {len(lines)}줄, 합계 {total}초")
    return {"voice": voice, "durations": durations, "total_sec": total}


def _keys(script: dict, voice: str) -> dict:
    settings = [voice, SPEED]
    if voice.startswith(voicestudio.PREFIX):
        settings.extend([voicestudio.SEED, voicestudio.profile_version(voice)])
    elif voice not in EDGE_VOICES:
        settings.extend([elevenlabs.MODEL, elevenlabs.STABILITY, elevenlabs.SEED, tone_of(script)])
    return {row["id"]: data_hash([settings, _edge_line(row) if voice in EDGE_VOICES
                                  else smooth(row.get("tts") or row["narration"])])
            for row in script["lines"]}


def _edge_line(row: dict) -> str:
    return smooth(row.get("tts") or row["narration"]) if row.get("tts_override") else decimal_pronunciation(row["narration"])


def _inventory(folder: Path, keys: dict, durations: dict) -> list[dict]:
    return [{"id": line_id, "key": key, "seconds": durations[str(line_id)],
             "sha256": file_hash(folder / f"{line_id}.wav")}
            for line_id, key in keys.items()]


def remember(script: dict, folder: Path, voice: str, take: dict) -> None:
    """Record reusable audio from a verified checkpoint created before per-line caching."""
    path = folder / "reuse.json"
    if path.is_file() or take.get("voice") != voice:
        return
    try:
        keys = _keys(script, voice)
        for row in script["lines"]:
            text = (row["narration"] if voice in EDGE_VOICES and not row.get("tts_override")
                    else row.get("tts") or row["narration"])
            if decimal_pronunciation(text) != text:
                keys.pop(row["id"])
        rows = _inventory(folder, keys, take["durations"])
    except (OSError, KeyError):
        return
    atomic_text(path, json_text(rows))


def remember_worker_take(folder: Path, voice: str) -> None:
    """Recover the last worker take if a draft was already saved before the upgrade."""
    if not voice.startswith(voicestudio.PREFIX) or (folder / "reuse.json").is_file():
        return
    try:
        request = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        lines = json.loads((folder / "lines.json").read_text(encoding="utf-8"))
        durations = json.loads((folder / "dur.json").read_text(encoding="utf-8"))
        if request["voice"] != voice or request["speed"] != SPEED or result["durations"] != durations:
            return
        if [(line["id"], line["narration"]) for line in request["script"]["lines"]] != [
                (line["id"], line["say"]) for line in lines if line["voice"] == voice]:
            return
        remember(request["script"], folder, voice, result)
    except (OSError, KeyError, ValueError):
        return


def synthesize(script: dict, folder: Path, voice: str, *, log=print) -> dict:
    keys = _keys(script, voice)
    inventory = folder / "reuse.json"
    try:
        previous = json.loads(inventory.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = []
    reusable = {}
    wanted = set(keys.values())
    for row in previous:
        path = folder / f"{row['id']}.wav"
        if row["key"] in wanted and row["seconds"] > 0 and path.is_file() and file_hash(path) == row["sha256"]:
            reusable.setdefault(row["key"], {})[row["id"]] = row
    copies = {line_id: reusable[key].get(line_id) or next(iter(reusable[key].values()))
              for line_id, key in keys.items() if key in reusable}
    missing = [row for row in script["lines"] if row["id"] not in copies]
    log(f"음성 갱신 · {len(copies)}줄 유지 · {len(missing)}줄 생성")

    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".voice-update-", dir=folder.parent) as temporary:
        staged = Path(temporary)
        made = _synthesize({**script, "lines": missing, "voice_context": script["lines"]},
                           staged, voice, log=log) if missing else {}
        durations = {str(line_id): (copies[line_id]["seconds"] if line_id in copies
                                    else made.get("durations", {}).get(str(line_id))) for line_id in keys}
        for line_id, row in copies.items():
            shutil.copyfile(folder / f"{row['id']}.wav", staged / f"{line_id}.wav")
        if any(not seconds or seconds <= 0 or not (staged / f"{line_id}.wav").is_file()
               for line_id, seconds in durations.items()):
            raise ProjectError("새 대본의 음성 파일 또는 재생 길이가 빠졌습니다.")
        lines = [{"id": row["id"], "text": row["caption"], "say": row["narration"], "voice": voice}
                 for row in script["lines"]]
        atomic_text(staged / "lines.json", json_text(lines))
        atomic_text(staged / "dur.json", json_text(durations))
        atomic_text(staged / inventory.name, json_text(_inventory(staged, keys, durations)))
        for line_id in keys:
            name = f"{line_id}.wav"
            (staged / name).replace(folder / name)
        for path in folder.glob("*.wav"):
            if path.stem.isdigit() and path.stem not in durations:
                path.unlink()
        for name in ("lines.json", "dur.json", inventory.name):
            (staged / name).replace(folder / name)
        for name in ("request.json", "result.json"):
            (folder / name).unlink(missing_ok=True)
    total = round(sum(durations.values()), 2)
    log(f"음성 {len(lines)}줄, 합계 {total}초")
    result = {"voice": voice, "durations": durations, "total_sec": total}
    if voice not in EDGE_VOICES:
        result["provider"] = engine_of(voice)
    return result
