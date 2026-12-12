"""Fetch pinned desktop installers from their official releases and verify before opening."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

CACHE = Path(__file__).resolve().parents[1] / ".local" / "installers"
RELEASES = {
    "voice": ("debpalash/VoiceStudio", "0.6.0", {
        "Windows-x64": ("win-x64.exe", "72051699ef31298fcd46ec36555875c4612c3c8fd86c410234231374c9bb86ec"),
        "Windows-arm64": ("win-arm64.exe", "dc086492764f338b8bc5c787ad98fdd1a84115c7b8b2a2d5afbd355986ac15af"),
        "Darwin-arm64": ("mac-arm64.dmg", "9c5fd9e0fd53a7009f85e052fde6e9cb013494b2c73bb96f698ff38f45c039a7"),
        "Linux-x64": ("linux-x64.deb", "2ea82b0cb0b630b29b033e1bfc590e4e1934aff4249752e180533eacca0fc819"),
    }),
    "concat": ("jub0t/Concat", "0.2.14", {
        "Windows-x64": ("windows-x86_64-setup.exe", "a176fe87b03011f09637bdcd5507b7c024e9415f622c2efbc2a7c8459ff809bb"),
        "Darwin-arm64": ("macos-arm64.dmg", "528de446a27c7933ab1109072c708a9cbcb66bcc93cc6f6a518e2e049ae84948"),
        "Darwin-x64": ("macos-x86_64.dmg", "d7f8751ad238ad785f429d6a7213d39112826fd4358d627bc01b825dc7ca6e80"),
        "Linux-x64": ("linux-x86_64.deb", "919f78b2defc31f43ccf665010990ccb5f136836c2ef58bff02e657c62e7f9d2"),
        "Linux-arm64": ("linux-aarch64.deb", "2cc5e563df82a11422e38e88724df01130cb211a4d24f1f2a8b08e4da780557d"),
    }),
}


def target():
    machine = platform.machine().lower()
    cpu = {"aarch64": "arm64", "amd64": "x64", "x86_64": "x64"}.get(machine, machine)
    return f"{platform.system()}-{cpu}"


def present(app):
    name = RELEASES[app][0].split("/")[1]
    if shutil.which(name.lower()) or (Path("/Applications") / (name + ".app")).exists():
        return True
    if os.name == "nt":
        for key in ("LOCALAPPDATA", "ProgramFiles"):
            if folder := os.getenv(key):
                base = Path(folder) / "Programs" if key == "LOCALAPPDATA" else Path(folder)
                if (base / name / (name + ".exe")).is_file():
                    return True
    return False


def checksum(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(app, system):
    repo, version, builds = RELEASES[app]
    if system not in builds:
        raise ValueError(f"{system}용 자동 설치 파일이 없습니다. https://github.com/{repo}/releases/tag/v{version}")
    suffix, expected = builds[system]
    name = repo.split("/")[1] + "-" + version + "-" + suffix
    path = CACHE / name
    CACHE.mkdir(exist_ok=True, parents=True)
    if not path.is_symlink() and path.is_file() and checksum(path) == expected:
        return path
    print("공식 설치 파일 받는 중 ·", name, flush=True)
    with NamedTemporaryFile(dir=CACHE, delete=False) as f:
        tmp = Path(f.name)
    try:
        with urlopen(f"https://github.com/{repo}/releases/download/v{version}/{name}", timeout=90) as response:
            with tmp.open("wb") as stream:
                shutil.copyfileobj(response, stream)
        if checksum(tmp) != expected:
            raise ValueError("공식 파일과 일치하지 않아 설치를 중단했습니다.")
        tmp.replace(path)
        return path
    finally:
        tmp.unlink(missing_ok=True)


def open_installer(path):
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=True)
    elif (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")) and shutil.which("xdg-open"):
        subprocess.run(["xdg-open", str(path)], check=True)
    else:
        print("그래픽 화면에서 이 설치 파일을 열어 주세요.", path)


def main():
    parser = argparse.ArgumentParser(description="VoiceStudio와 Concat 설치 도우미")
    parser.add_argument("apps", nargs="+", choices=RELEASES)
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args()
    failed = False
    for app in dict.fromkeys(args.apps):
        try:
            if present(app) and not args.download_only:
                print("기존 설치를 유지합니다.", app)
                continue
            path = download(app, target())
            print("파일 검증 완료 ·", path, flush=True)
            if not args.download_only:
                open_installer(path)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"{app} 설치 준비 실패 · {exc}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
