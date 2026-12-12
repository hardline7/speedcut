"""Create or refresh a local SpeedCut checkout. Do not touch production data or credentials."""
from argparse import ArgumentParser
import os
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin")
PYTHON = BIN / ("python.exe" if os.name == "nt" else "python")


def run(program, *args, cwd=ROOT, **env):
    print(">", program, *args, flush=True)
    subprocess.run([shutil.which(str(program)) or program, *args], cwd=cwd, check=True,
                   env={**os.environ, **env})


def connector_origin():
    """Pin Windows helper requests to the operator's site, never to a deep link."""
    raw = os.environ.get("SPEEDCUT_PUBLIC_URL", "http://127.0.0.1:8430").strip()
    if re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?", raw):
        url = urlsplit(raw)
        host = url.hostname
        try:
            port = url.port
        except ValueError:
            port = 0
        if port != 0 and host and (url.scheme == "https" or host in {"localhost", "127.0.0.1"}):
            if url.scheme == "http" and host == "localhost":
                host = "127.0.0.1"
            default = 443 if url.scheme == "https" else 80
            return f"{url.scheme}://{host}" + (f":{port}" if port and port != default else "")
    raise SystemExit("SPEEDCUT_PUBLIC_URL에는 경로가 없는 HTTPS 주소 또는 로컬 주소를 지정하세요.")


def setup():
    parser = ArgumentParser(description="SpeedCut 설치 및 점검")
    parser.add_argument("--full", action="store_true", help="모델과 추가 앱 설치도 진행")
    parser.add_argument("--apps", action="store_true", help="VoiceStudio와 Concat 설치 화면 열기")
    parser.add_argument("--launch", action="store_true", help="검사 후 대시보드 열기")
    parser.add_argument("--check", action="store_true", help="설치 상태만 확인")
    parser.add_argument("--models", action="store_true", help="음성 인식, 화면 인식, 번역 모델 추가")
    parser.add_argument("--skip-windows", action="store_true", help="Windows 연결 프로그램 빌드 생략")
    args = parser.parse_args()
    if args.check and (args.full or args.models or args.apps):
        parser.error("--check는 설치 옵션과 함께 사용할 수 없습니다.")
    origin = connector_origin() if not args.skip_windows else None
    needed = ["node", "ffmpeg", "ffprobe"]
    if not args.check:
        needed += ["git", "uv", "npm"] + ([] if args.skip_windows else ["go"])
    missing = [p for p in needed if not shutil.which(p)]
    if missing:
        sys.exit("설치 또는 PATH 설정이 필요합니다. " + ", ".join(missing))
    version = subprocess.check_output(["node", "-p", "process.versions.node"], text=True)
    if tuple(map(int, version.strip().split(".")[:2])) < (22, 12):
        sys.exit("Node.js 22.12 이상이 필요합니다. 24 LTS를 권장합니다.")
    if not args.check:
        (ROOT / ".local/setup-ok").unlink(missing_ok=True)
        dash = ROOT / "dashboard"
        run("npm", "ci", "--include=dev", "--no-audit", "--no-fund", cwd=dash)
        run("npm", "run", "build", cwd=dash)
        if not args.skip_windows:
            (dash / "bin").mkdir(exist_ok=True)
            for module, name, flags in (("ai-connector", "SpeedCutAI.exe", "-s -w"),
                                        ("concat-launcher", "SpeedCutConcat.exe", "-s -w -H windowsgui")):
                flags += f" -X speedcut/connectororigin.Pinned={origin}"
                run("go", "build", "-mod=readonly", "-trimpath", "-ldflags", flags, "-o", dash / "bin" / name,
                    ".", cwd=ROOT / "scripts" / module, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0")
        run("uv", "sync", "--locked", "--python", "3.12", UV_PROJECT_ENVIRONMENT=str(ROOT / ".venv"))
        run(PYTHON, "-m", "playwright", "install", "--only-shell", "chromium",
            PLAYWRIGHT_BROWSERS_PATH=os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(ROOT / ".local/chromium"))
    if not PYTHON.is_file():
        sys.exit("가상 환경이 없습니다. --check 없이 먼저 설치하세요.")
    run(PYTHON, "-I", ROOT / "scripts/check_install.py", *(["--skip-windows"] if args.skip_windows else []))
    if not args.check and not args.skip_windows:
        (ROOT / ".local").mkdir(exist_ok=True)
        (ROOT / ".local/setup-ok").touch()
    optional = []
    if args.full or args.apps:
        optional.append(("추가 앱", ("scripts/desktop_apps.py", "voice", "concat")))
    if args.full or args.models:
        optional.extend([
            ("화면 글자 인식", ("-m", "speedcut.cli", "edit", "install-ocr")),
            ("영어 번역", ("-m", "speedcut.cli", "edit", "install-translation")),
            ("받아쓰기", ("-I", "scripts/download_speech.py")),
        ])
    failed = []
    for label, command in optional:
        try:
            run(PYTHON, *command, HF_HUB_DISABLE_XET=os.environ.get("HF_HUB_DISABLE_XET", "1"))
        except subprocess.CalledProcessError:
            failed.append(label)
    if failed:
        print("기본 설치 완료. 다시 확인할 기능 ·", ", ".join(failed), flush=True)
    if args.launch:
        run(BIN / ("speedcut.exe" if os.name == "nt" else "speedcut"), "dash")
    if failed:
        sys.exit(2)


if __name__ == "__main__":
    try:
        setup()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"설치 단계 실패 ({exc.returncode}) · {exc.cmd[0]}. 위 오류와 README의 설치 요건을 확인하세요.")
