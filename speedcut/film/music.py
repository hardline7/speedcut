"""영상 맞춤 배경 음악: 대본 AI의 음악 지시서와 음성 길이(기·승·전·결 시점)로 ACE-Step 1.5가 연주곡을 만듭니다.

- 언제: 음성을 만든 뒤 렌더와 함께 대기열에 넣고(서버면 PC 워커가 만듦), 렌더가 끝나면 받아서 덕킹해 섞습니다.
- 어디서: ACE-Step이 설치된 PC(SPEEDCUT_ACESTEP_DIR, 기본 C:\\Project\\yue2\\ssokMusic\\engines\\ace-step).
  모델은 처음 한 번 올리고(약 2분 30초) 30분 동안 안 쓰면 내려 GPU를 비웁니다. 곡 하나는 약 10초.
- 직접 넣은 음원(bgm 라이브러리)이 있으면 그걸 먼저 씁니다. 만들기에 실패하면 BGM 없이 둡니다.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from speedcut.project import ProjectError, atomic_text, json_text, speedcut_home

GAP = 0.25          # 렌더에서 줄 사이 간격(초, direct.py의 짧은 간격과 맞춤)
TAIL = 1.5          # 끝 여유
MARGIN = 3.0        # 곡은 조금 길게 만들고 섞을 때 영상 길이에 맞춰 자르고 페이드아웃
IDLE = 30 * 60      # 이만큼 안 쓰면 모델을 내립니다
SEED = 7
STRUCTURE = "[Intro]\n\n[Verse]\n\n[Bridge]\n\n[Outro]"

MOOD_CAPTIONS = {   # 대본에 음악 지시서가 없을 때(예전 대본)
    "긴박": "tense cinematic underscore, pulsing low synth bass, ticking hi-hat, staccato strings, rising suspense",
    "테크": "modern tech background music, clean electronic production, arpeggiated synths, light glitchy beat, optimistic",
    "뉴스": "news broadcast background bed, steady corporate percussion, soft synth pads, subtle piano, neutral and informative",
    "밝음": "bright upbeat lifestyle background music, ukulele, hand claps, glockenspiel, light bass, cheerful",
    "미스터리": "mysterious documentary underscore, sparse dark piano motif, ambient pads, soft pizzicato strings, intriguing",
    "감성": "warm emotional storytelling background music, soft felt piano, gentle strings, light pad, heartfelt and calm",
}
DEFAULT_ARC = {"intro": "a short hook motif", "build": "layers gradually added", "turn": "a clear change in energy",
               "outro": "resolves and fades"}


def root() -> Path:
    return Path(os.environ.get("SPEEDCUT_ACESTEP_DIR") or r"C:\Project\yue2\ssokMusic\engines\ace-step")


def _python() -> Path:
    venv = root() / "venv"
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def available() -> bool:
    return (root() / "src" / "acestep").is_dir() and _python().is_file() and (root() / "src" / "checkpoints").is_dir()


# ---- 대본·음성으로 만드는 요청 -------------------------------------------------------------

def plan(script: dict, voice: dict, fallback_mood: str = "테크", *, video_seconds: float | None = None,
         instrumental_only: bool = False) -> dict:
    """곡 길이와 기·승·전·결 시점을 음성 길이로 계산하고, ACE-Step에 넘길 설명을 만듭니다."""
    lines = script.get("lines") or []
    durations = voice.get("durations") or {}
    starts, clock = [], 0.0
    for row in lines:
        starts.append(clock)
        clock += float(durations.get(str(row["id"]), 0)) + GAP
    spoken = max(clock - GAP, 0.0)
    clock = spoken + TAIL if video_seconds is None else video_seconds
    length = min(600, max(15, math.ceil(clock + MARGIN)))
    story = script.get("story") or {}
    turn_line = story.get("turn_line") if isinstance(story.get("turn_line"), int) else None
    turn_at = starts[turn_line - 1] if turn_line and 1 <= turn_line <= len(starts) else spoken * .6
    outro_at = starts[-1] if starts else spoken * .85
    if video_seconds is not None:
        cues = voice.get("cues", [])
        turn_at = cues[turn_line - 1]["start_frame"] / 30 if turn_line and 1 <= turn_line <= len(cues) else clock * .6
        outro_at = cues[-1]["start_frame"] / 30 if cues else clock * .85
    brief = script.get("music") or {}
    mood = script.get("mood") if script.get("mood") in MOOD_CAPTIONS else fallback_mood
    arc = {**DEFAULT_ARC, **(brief.get("arc") or {})}
    suffix = (" Instrumental only, no lead vocals or spoken words." if instrumental_only else
              " Instrumental bed under a voice-over, no vocals, steady level.")
    body = (f"{brief.get('caption') or MOOD_CAPTIONS.get(mood, MOOD_CAPTIONS['테크'])}. "
            f"Form over {length} seconds: intro {arc['intro']}; build {arc['build']}; "
            f"turn around {turn_at:.0f}s {arc['turn']}; outro from {outro_at:.0f}s {arc['outro']}.")
    room = 500 - len(suffix)
    if len(body) > room:   # ACE-Step 설명은 512자 미만: 단어 중간에서 자르지 않습니다
        body = body[:room].rsplit(" ", 1)[0].rstrip(",;") + "."
    caption = body + suffix
    return {"caption": caption, "lyrics": STRUCTURE, "bpm": brief.get("bpm"), "key": brief.get("key") or "",
            "duration": length, "seed": SEED, "mood": mood, "turn_at": round(turn_at, 1), "spoken": round(spoken, 1)}


# ---- 이 PC에서 만들기(모델을 올려 둔 실행기) -------------------------------------------------

class _Engine:
    def __init__(self):
        self.proc, self.used, self.lock = None, 0.0, threading.Lock()

    def _start(self, log) -> None:
        if not available():
            raise ProjectError(f"ACE-Step이 이 PC에 없습니다({root()}).")
        log("ACE-Step 모델을 올립니다(처음 한 번, 2~3분).")
        errors = speedcut_home() / "worker" / "acestep.log"
        errors.parent.mkdir(parents=True, exist_ok=True)
        env = {key: value for key, value in os.environ.items() if key.lower() not in {"http_proxy", "https_proxy", "all_proxy"}}
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen([str(_python()), "-I", str(Path(__file__).with_name("acestep_runner.py")), str(root() / "src")],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(errors, "ab"),
                                     text=True, encoding="utf-8", env=env,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        first = self._read()
        if not first.get("ready"):
            self.stop()
            raise ProjectError("ACE-Step을 올리지 못했습니다: " + str(first.get("error") or "응답 없음"))
        log(f"ACE-Step 준비 완료({first.get('load')}초).")

    def _read(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise ProjectError("ACE-Step 실행기가 멈췄습니다(acestep.log를 확인해 주세요).")
        return json.loads(line)

    def generate(self, ask: dict, log) -> dict:
        with self.lock:
            for attempt in (1, 2):
                if self.proc is None or self.proc.poll() is not None:
                    self._start(log)
                try:
                    self.proc.stdin.write(json.dumps(ask, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                    answer = self._read()
                    break
                except (OSError, ProjectError, ValueError):
                    self.stop()
                    if attempt == 2:
                        raise
            self.used = time.monotonic()
        if not answer.get("ok"):
            raise ProjectError("ACE-Step이 곡을 만들지 못했습니다: " + str(answer.get("error")))
        return answer

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None

    def idle(self) -> None:
        if self.proc is not None and not self.lock.locked() and time.monotonic() - self.used > IDLE:
            self.stop()


ENGINE = _Engine()


def generate_here(ask: dict, folder: Path, log=print) -> dict:
    """요청 하나로 folder/track.wav를 만들고 result.json을 씁니다."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "track.wav"
    target.unlink(missing_ok=True)
    log(f"ACE-Step · {ask.get('mood')} · {ask['duration']}초 곡을 만듭니다(전환 {ask.get('turn_at')}초).")
    answer = ENGINE.generate({key: ask.get(key) for key in ("caption", "lyrics", "bpm", "key", "duration", "seed")}
                             | {"out": str(target)}, log)
    if not target.is_file() or target.stat().st_size < 50_000:
        raise ProjectError("ACE-Step이 만든 곡 파일이 없습니다.")
    made = {"seconds": answer.get("seconds"), "duration": ask["duration"], "mood": ask.get("mood")}
    atomic_text(folder / "result.json", json_text(made))
    log(f"BGM 생성 완료({answer.get('seconds')}초 걸림).")
    return made


# ---- 서버·PC 공통: 대기열에 넣고 나중에 받기 ------------------------------------------------

def _remote() -> bool:
    from speedcut import renderq

    return renderq.enabled()


def start(folder: Path, ask: dict, project: str, log=print) -> str:
    """요청을 저장하고, 서버면 PC 워커 대기열에 넣습니다(렌더보다 먼저 처리됨). 돌려준 값으로 finish에서 받습니다."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("track.wav", "result.json"):
        (folder / name).unlink(missing_ok=True)
    text = json_text(ask)
    atomic_text(folder / "request.json", text)
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
    if _remote():
        from speedcut import renderq

        renderq.submit(folder, "music", "acestep", digest, project)
        log("배경 음악(ACE-Step)을 PC 워커 대기열에 넣었습니다.")
    return digest


def finish(folder: Path, digest: str, project: str, log=print) -> Path | None:
    """만든 곡(folder/track.wav). 실패하면 None(BGM 없이 진행)."""
    try:
        if not _remote() and not available():
            log(f"ACE-Step이 없어 BGM을 만들지 않습니다({root()}).")
            return None
        if _remote():
            from speedcut import renderq

            renderq.wait(folder, "music", "acestep", digest, log=log, project=project, expect="track.wav", what="배경 음악",
                         queued=True)
        else:
            generate_here(json.loads((folder / "request.json").read_text(encoding="utf-8")), folder, log)
        track = folder / "track.wav"
        return track if track.is_file() else None
    except (ProjectError, OSError, ValueError) as exc:
        log(f"배경 음악을 만들지 못했습니다: {str(exc)[:200]}")
        return None
