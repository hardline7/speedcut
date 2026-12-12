"""Resolve immutable local materials and import example storyboard media."""
from pathlib import Path
import json

from speedcut.project import ENGINE, Project, ProjectError, Storyboard, file_hash, speedcut_home

LIBRARY_CATEGORIES = ("images", "video", "screen", "bgm", "sfx")
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif"}
VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AUDIO_TYPES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}


def library_root(home: Path | None = None) -> Path:
    return (home or speedcut_home()) / "user_memory" / "library"


def resolve_asset(project: Project, name: str, home: Path | None = None) -> Path:
    if name.startswith("library:"):
        root = library_root(home)
        relative = Path(name.removeprefix("library:"))
        resolved = (root / relative).resolve()
        if (len(relative.parts) < 2 or relative.parts[0] not in LIBRARY_CATEGORIES or ".." in relative.parts
                or not resolved.is_relative_to(root.resolve()) or root.is_symlink()):
            raise ProjectError(f"공용 소재 경로를 확인해 주세요. {name}")
    else:
        expected = project.asset(name)
        resolved = expected.resolve()
        if not resolved.is_relative_to(project.original.resolve()):
            raise ProjectError(f"원본 폴더 아래의 소재 경로가 필요합니다. {name}")
    if not resolved.is_file():
        raise ProjectError(f"소재 파일을 찾을 수 없습니다. {name}")
    return resolved


def initialize_from(project: Project, storyboard_file: Path, title: str | None) -> None:
    document = json.loads(storyboard_file.read_text(encoding="utf-8"))
    checked = Storyboard.model_validate(document)
    if (project.original / "storyboard.json").exists():
        raise ProjectError("스토리보드가 이미 있는 프로젝트입니다.")
    root = storyboard_file.resolve().parent
    copied: dict[str, Path] = {}

    def import_path(name: str) -> str:
        if name.startswith("library:"):
            return name
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ProjectError(f"스토리보드에 상대 소재 경로가 필요합니다. {name}")
        if relative.parts[:2] == ("assets", "examples"):
            source_root = ENGINE / "assets" / "examples"
            source = (ENGINE / relative).resolve()
        else:
            source_root = root
            source = (root / relative).resolve()
            if not source.is_file() and relative.parts[:2] == ("raw", "media"):
                source = (root / Path(*relative.parts[1:])).resolve()
        if not source.is_relative_to(source_root.resolve()) or not source.is_file():
            raise ProjectError(f"스토리보드 옆 소재를 찾을 수 없습니다. {name}")
        destination = f"raw/media/{file_hash(source)[:12]}-{source.name}"
        copied[destination] = source
        return destination

    for scene in checked.scenes:
        for media in [scene.media, *(beat.media for beat in scene.beats)]:
            if media:
                media.path = import_path(media.path)
    if checked.bgm:
        checked.bgm.path = import_path(checked.bgm.path)
    if title:
        checked.topic = title
    project.initialize(checked, copied)
