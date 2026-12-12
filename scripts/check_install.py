"""Exercise the installed package, not the checkout on sys.path."""
import os
from pathlib import Path
import shutil
import json
from urllib.request import urlopen
import subprocess
import sys
from tempfile import TemporaryDirectory

from dashboard import concat_editor, openfilm_studio, server
from speedcut.film import concat_edit, lemo, music, openfilm, site_search, voicestudio
from speedcut.motion.renderer import chromium
from speedcut.project import ENGINE, LOCAL


def require(ok, label):
    if not ok:
        sys.exit(f"설치 확인 실패 · {label}")
    print("정상 ·", label, flush=True)


def check():
    require(ENGINE == Path(__file__).resolve().parents[1], "설치 경로")
    require((server.STATIC / "index.html").is_file() and (server.STATIC / "openfilm-assistant.html").is_file(),
            "대시보드 빌드")
    require(len(concat_editor.windows_bundle()) > 0, "Concat 워커 구성")
    if "--skip-windows" not in sys.argv:
        for name in ("SpeedCutAI.exe", "SpeedCutConcat.exe"):
            require((server.STATIC.parent / "bin" / name).is_file(), name)
    require((openfilm_studio.STUDIO_TOOLS / "openfilm-studio.mjs").is_file() and
            (openfilm.distribution().parent / ".speedcut-openfilm-ko").is_dir(), "OpenFilm Studio 한글화")
    with TemporaryDirectory() as folder:
        clip = Path(folder) / "smoke.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                        "-f", "lavfi", "-i", "anullsrc=r=44100", "-t", "0.5", "-c:v", "libx264",
                        "-c:a", "aac", str(clip)], check=True)
        streams = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                                           "-of", "csv=p=0", str(clip)], text=True).splitlines()
        require("h264" in streams and "aac" in streams, "FFmpeg 영상·음성 인코딩")
        with chromium((320, 180), Path(folder)) as page:
            require(page.evaluate("1+1") == 2, "Chromium 실행")
    models = Path(os.environ.get("SPEEDCUT_MODELS") or LOCAL / "models").expanduser()
    for name in ("small", "large-v3"):
        print("음성 인식", name, "설치됨" if (models / name / "model.bin").is_file() else "미설치")
    print("설치된 AI 명령", ", ".join(k for k in ("claude", "codex", "grok", "agy") if shutil.which(k)) or "없음")
    for msg in lemo.check()["problems"]:
        print("애니메이션 준비 ·", msg)
    for name, ok in [("Concat", concat_edit.executable()), ("ACE-Step", music.available()),
                     ("last30days", site_search.installed())]:
        print(name, "발견" if ok else "미발견")
    try:
        with urlopen(voicestudio.url() + "/profiles", timeout=3) as reply:
            records = json.load(reply)
        if not isinstance(records, list):
            raise ValueError("profile list")
        count = sum(1 for row in records if isinstance(row, dict) and not row.get("is_demo")
                    and voicestudio.PROFILE_ID.fullmatch(str(row.get("id") or "")))
        print("VoiceStudio 연결됨 · 사용 가능한 목소리", count, "개")
    except (OSError, ValueError):
        print("VoiceStudio 연결 대기 · 앱을 열고 목소리를 저장하세요.")
    if exe := concat_edit.executable():
        version = concat_edit.version(exe, mode="window")
        print("Concat 앱 연결됨 · " + version if version else concat_edit.WINDOW_HELP)
    print("기본 실행 점검 완료. 외부 서비스 로그인과 원격 PC 연결은 별도로 확인하세요.")


if __name__ == "__main__":
    check()
