"""배경 음악(BGM): 사용자가 모아 둔 실제 음원을 분위기별로 골라 완성 영상의 내레이션 아래에 깝니다.

- 라이브러리: ~/SPEEDCUT/user_memory/library/bgm/<분위기>/*.mp3|wav|m4a (YouTube 오디오 보관함 음원 권장)
- 대본 AI가 영상 분위기(mood)를 고르고, 그 폴더에서 가장 오래 안 쓴 곡을 씁니다(같은 곡 반복을 줄임).
- 애니메이션 AI는 음악을 만들지 않고 효과음만 넣습니다. BGM은 SpeedCut이 렌더 뒤에 덕킹(말할 때 살짝 줄임)해서 섞습니다.
- 곡이 없으면 BGM 없이 둡니다(효과음만).
"""

from __future__ import annotations

import json
from pathlib import Path
import random
import subprocess
import time

from speedcut.project import ProjectError, atomic_text, json_text, speedcut_home

MOODS = {
    "긴박": "속보·폭락·폭등·경고처럼 긴장감 있는 주제",
    "테크": "IT·AI·반도체·신제품처럼 미래적인 주제",
    "뉴스": "토막 뉴스·경제 지표·정책 발표",
    "밝음": "생활 꿀팁·좋은 소식·가벼운 정보",
    "미스터리": "정체·숨은 이유·의혹처럼 궁금증을 끄는 주제",
    "감성": "사람 이야기·추억·잔잔한 주제",
}
SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
LEVEL = -24.0     # 음원을 먼저 이 라우드니스(LUFS)로 맞춤 → 목소리(약 -14~-16)보다 약 10dB 아래, 말할 때는 덕킹으로 조금 더 내려감
FINAL = -14.0     # 완성 영상 목표 라우드니스(쇼츠 권장)


def folder() -> Path:
    return speedcut_home() / "user_memory" / "library" / "bgm"


def ensure_folders() -> Path:
    """분위기별 폴더와 안내 파일을 만들어 둡니다."""
    root = folder()
    for mood, note in MOODS.items():
        (root / mood).mkdir(parents=True, exist_ok=True)
    readme = root / "README.txt"
    if not readme.is_file():
        readme.write_text(
            "SpeedCut 배경 음악 라이브러리\n\n"
            "분위기 폴더마다 음원(mp3·wav·m4a)을 3~5곡씩 넣어 주세요. 영상마다 대본 AI가 분위기를 고르고,\n"
            "그 폴더에서 가장 오래 안 쓴 곡을 골라 내레이션 아래에 깔아 줍니다.\n"
            "YouTube 스튜디오 → 오디오 보관함의 무료 음원을 권장합니다(저작자 표시가 필요 없는 곡).\n\n"
            + "\n".join(f"- {mood}: {note}" for mood, note in MOODS.items()) + "\n", encoding="utf-8")
    return root


def tracks(mood: str | None = None) -> dict[str, list[Path]]:
    root = folder()
    result = {}
    for name in ([mood] if mood else MOODS):
        directory = root / name
        result[name] = sorted(path for path in directory.glob("*") if path.suffix.lower() in SUFFIXES) if directory.is_dir() else []
    return result


def _history() -> dict:
    try:
        return json.loads((folder() / ".used.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pick(mood: str | None, fallback: str = "테크") -> Path | None:
    """분위기 폴더에서 가장 오래 안 쓴 곡. 그 폴더가 비었으면 다른 폴더에서라도 고릅니다."""
    mood = mood if mood in MOODS else fallback
    order = [mood, fallback, *[name for name in MOODS if name not in (mood, fallback)]]
    library = tracks()
    used = _history()
    for name in order:
        rows = library.get(name) or []
        if rows:
            oldest = min(used.get(str(path), 0) for path in rows)
            choice = random.choice([path for path in rows if used.get(str(path), 0) == oldest])
            used[str(choice)] = time.time()
            folder().mkdir(parents=True, exist_ok=True)
            atomic_text(folder() / ".used.json", json_text(used))
            return choice
    return None


def mix(video: Path, track: Path, target: Path, *, music_only: bool = False, keep_video_length: bool = False) -> Path:
    """완성 영상(목소리+효과음) 아래에 BGM을 깔아 target으로 씁니다. 영상은 다시 인코딩하지 않습니다."""
    from speedcut.media import ffmpeg, probe

    duration = float(probe(video)["format"]["duration"])
    fade = max(0.0, duration - 1.5)
    level = FINAL if music_only else LEVEL
    graph = (f"[1:a]loudnorm=I={level}:TP=-6:LRA=11,atrim=0:{duration:.3f},asetpts=PTS-STARTPTS,"
             f"afade=t=in:d=0.4,afade=t=out:st={fade:.3f}:d=1.5[bed];"
             "[0:a]asplit=2[voice][key];"
             "[bed][key]sidechaincompress=threshold=0.05:ratio=4:attack=20:release=400[ducked];"
             f"[voice][ducked]amix=inputs=2:normalize=0:duration=first,loudnorm=I={FINAL}:TP=-1.5:LRA=11[out]")
    if music_only:
        graph = graph.split("[bed];", 1)[0] + "[out]"
    part = target.with_name(target.stem + ".mixing.mp4")
    ffmpeg("-i", video, "-stream_loop", "-1", "-i", track, "-filter_complex", graph, "-map", "0:v", "-map", "[out]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
           *([] if keep_video_length else ["-shortest"]), part)
    part.replace(target)
    return target


def apply(source: Path, target: Path, mood: str | None, *, fallback: str = "테크", track: str | None = None, log=print,
          music_only: bool = False, keep_video_length: bool = False) -> dict:
    """source(BGM 없는 완성본)에 곡을 골라 섞어 target에 씁니다. 곡이 없으면 source를 그대로 복사합니다."""
    import shutil

    chosen = Path(track) if track and Path(track).is_file() else pick(mood, fallback)
    if chosen is None:
        if music_only:
            raise ProjectError("배경 음악을 준비하지 못했습니다. BGM 라이브러리나 음악 생성 워커를 확인해 주세요.")
        ensure_folders()
        log(f"배경 음악 라이브러리가 비어 있어 BGM 없이 둡니다({folder()} 에 분위기별 음원을 넣어 주세요).")
        shutil.copyfile(source, target)
        return {"mood": mood, "track": None}
    try:
        if keep_video_length or music_only:
            mix(source, chosen, target, music_only=music_only, keep_video_length=keep_video_length)
        else:
            mix(source, chosen, target)
    except (ProjectError, subprocess.SubprocessError, OSError, KeyError, ValueError) as exc:
        if music_only:
            raise ProjectError("배경 음악을 영상에 넣지 못했습니다.") from exc
        log(f"BGM을 섞지 못해 BGM 없이 둡니다: {str(exc)[:160]}")
        shutil.copyfile(source, target)
        return {"mood": mood, "track": None}
    log(f"BGM: {chosen.parent.name} · {chosen.stem}")
    return {"mood": mood, "track": str(chosen), "name": chosen.stem}
