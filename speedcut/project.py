"""Project configuration and filesystem rules shared by the CLI."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import file_digest, sha256
import json
import os
import re
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, Field, StringConstraints, ValidationInfo, field_validator, model_validator
from speedcut import filelock

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "assets" / "fonts"
ENGINE = next((parent for parent in ROOT.parents
               if (parent / "build_backend.py").is_file() and (parent / "pyproject.toml").is_file()),
              ROOT.parent)
LOCAL = ENGINE / ".local"
AUDIO_EXTENSIONS = (".wav", ".mp3", ".m4a")
DELIVERABLES = ("final.mp4", "final.srt", "metadata.md", "qa.json", "review_list.md")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Style = Literal["A", "B", "C", "D", "E", "F"]
Profile = Literal["shorts", "reels", "longform"]
CaptionStyle = Literal["sentence", "word_highlight", "pop"]
MotionTemplate = Literal["title", "bullets", "number", "quote", "hook", "kinetic", "rank", "compare", "checklist",
                         "chart_bar", "chart_line", "timeline", "steps", "media", "screen_focus", "split",
                         "icon_burst", "cta", "loop_end"]


class ProjectError(Exception):
    pass


class Settings(BaseModel):
    kind: Literal["gen", "edit"] = "gen"
    width: int = Field(default=1920, ge=240, le=3840, multiple_of=2)
    height: int = Field(default=1080, ge=240, le=3840, multiple_of=2)
    fps: int = Field(default=30, ge=1, le=60)
    style: Style = "A"
    vertical: bool = False
    model: Text = "large-v3"
    hint: str | None = None
    no_period: bool = False
    fillers: list[Text] = Field(default_factory=list)
    voice: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    style_pack: str | None = None
    subtitle_font: str | None = None
    thumbnail_accent: str | None = None
    sfx_gain_db: float = Field(default=-3, ge=-60, le=6)
    bgm_duck_db: float = Field(default=-16, ge=-60, le=6)

    @property
    def size(self) -> tuple[int, int]:
        if self.vertical and self.width >= self.height:
            return (1080, 1920)
        return (self.width, self.height)


class Title(BaseModel):
    headline: Text
    sub: str = ""


class Bullets(BaseModel):
    heading: Text
    items: list[Text] = Field(min_length=1)


class Number(BaseModel):
    value: Text
    label: Text


class Quote(BaseModel):
    text: Text
    by: str = ""


class VoiceProfile(BaseModel):
    provider: str = "google_ai_studio"
    voice_name: Text
    speaking_rate: float = Field(default=1.0, gt=0, allow_inf_nan=False)


class SceneAssets(BaseModel):
    image: str | None = None
    video: str | None = None
    tts: str | None = None
    motion: str | None = None


class MediaInput(BaseModel):
    path: Text
    start: float = Field(default=0, ge=0, allow_inf_nan=False, validation_alias=AliasChoices("in", "start"))
    end: float | None = Field(default=None, gt=0, allow_inf_nan=False, validation_alias=AliasChoices("out", "end"))
    focus_xy: tuple[float, float] = (0.5, 0.5)
    kenburns: Literal["in", "out", "pan_left", "pan_right", "none"] = "in"
    playback_rate: float = Field(default=1, ge=.25, le=4, allow_inf_nan=False,
                                 validation_alias=AliasChoices("speed", "playback_rate"))

    @model_validator(mode="after")
    def media_limits(self):
        if self.end is not None and self.end <= self.start:
            raise ValueError("소재 종료 시각은 시작 시각 뒤여야 합니다.")
        if not all(0 <= point <= 1 for point in self.focus_xy):
            raise ValueError("focus_xy는 0~1 범위여야 합니다.")
        return self


class Beat(BaseModel):
    text: Text
    template: MotionTemplate | None = None
    data: dict = Field(default_factory=dict)
    media: MediaInput | None = None
    emphasis: Text | None = None


class BGM(BaseModel):
    path: Text
    gain_db: float = Field(default=-20, ge=-60, le=6, allow_inf_nan=False)
    start: float = Field(default=0, ge=0, allow_inf_nan=False)


class SFX(BaseModel):
    kind: Literal["whoosh", "pop", "click", "hit"]
    at: float = Field(ge=0, allow_inf_nan=False)
    gain_db: float = Field(default=-18, ge=-60, le=0, allow_inf_nan=False)


class Scene(BaseModel):
    scene_id: str = Field(
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", validation_alias=AliasChoices("scene_id", "id"),
    )
    narration_ko: Text = Field(validation_alias=AliasChoices("narration_ko", "narration"))
    duration_target_sec: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    caption: Text | None = None
    caption_style: CaptionStyle | None = None
    beats: list[Beat] = Field(default_factory=list, max_length=150)
    media: MediaInput | None = None
    voice_profile: VoiceProfile | None = None
    voice: Text | None = None
    image_prompt: str | None = None
    animate_with_veo: bool | None = None
    veo_motion_prompt: str | None = None
    assets: SceneAssets = Field(default_factory=SceneAssets)

    @property
    def id(self) -> str:
        return self.scene_id

    @property
    def narration(self) -> str:
        return self.narration_ko


class TitleScene(Scene):
    template: Literal["title"]
    data: Title


class BulletsScene(Scene):
    template: Literal["bullets"]
    data: Bullets


class NumberScene(Scene):
    template: Literal["number"]
    data: Number


class QuoteScene(Scene):
    template: Literal["quote"]
    data: Quote


class VisualScene(Scene):
    template: Literal["hook", "kinetic", "rank", "compare", "checklist", "chart_bar", "chart_line", "timeline", "steps",
                      "media", "screen_focus", "split", "icon_burst", "cta", "loop_end"]
    data: dict = Field(default_factory=dict)


class Storyboard(BaseModel):
    topic: Text = Field(validation_alias=AliasChoices("topic", "title"))
    style: Style | None = None
    profile: Profile | None = None
    caption_style: CaptionStyle = "sentence"
    caption_max_chars: int | None = Field(default=None, ge=8, le=34)
    bgm: BGM | None = None
    sfx: Literal["auto", "off"] | list[SFX] = "off"
    opening_text: Text | None = None
    opening_text_type: Literal["EVENT", "SUMMARY"] | None = None
    voice_profile: VoiceProfile | None = None
    voice: Text | None = None
    ai_disclosure_required: bool = True
    estimated_flow_credits: dict[str, int] | None = None
    scenes: list[Annotated[
        TitleScene | BulletsScene | NumberScene | QuoteScene | VisualScene,
        Field(discriminator="template"),
    ]] = Field(min_length=1)

    @property
    def title(self) -> str:
        return self.topic

    @field_validator("scenes", mode="before")
    @classmethod
    def default_motion(cls, scenes, info: ValidationInfo):
        if not isinstance(scenes, list):
            return scenes
        return [
            {**scene, "template": "title",
             "data": {"headline": scene.get("caption") or info.data.get("topic") or "SpeedCut"}}
            if isinstance(scene, dict) and "template" not in scene else scene
            for scene in scenes
        ]

    @field_validator("scenes")
    @classmethod
    def distinct_ids(cls, scenes):
        ids = [scene.id.lower() for scene in scenes]
        if len(ids) != len(set(ids)):
            raise ValueError("씬 ID가 중복됩니다.")
        return scenes


class Project:
    @classmethod
    def from_argument(cls, argument: str) -> "Project":
        path = Path(argument).expanduser()
        if "/" not in argument and argument not in {".", ".."}:
            path = speedcut_home() / "projects" / argument
        return cls(path)

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.original = self.root / "raw"
        legacy_raw = self.root / "원본"
        if not self.original.exists() and legacy_raw.is_dir():
            self.original = legacy_raw
        self.work = self.root / "work"
        self.output = self.root / "output"
        self.archive = self.output / "prev"

    def initialize(self, storyboard: Storyboard, media_files: dict[str, Path] | None = None) -> None:
        from speedcut.core.state_manager import StateManager

        self.create_folders()
        self.mkdir(self.work / "gen_assets")
        with self.locked():
            manager = StateManager(self)
            if not manager.path.exists():
                manager.initialize("gen", title=storyboard.topic,
                                   ai_generated_assets_used=storyboard.ai_disclosure_required)
            elif manager.load().mode != "gen":
                raise ProjectError("GEN 프로젝트가 필요합니다.")
            if media_files:
                if (self.original / "storyboard.json").exists():
                    raise ProjectError("스토리보드가 이미 있는 프로젝트입니다.")
                for name, source in media_files.items():
                    target = self.asset(name)
                    self.mkdir(target.parent)
                    if target.is_file():
                        if file_hash(target) != file_hash(source):
                            raise ProjectError(f"기존 소재와 가져올 파일이 다릅니다. {name}")
                        continue
                    with NamedTemporaryFile(dir=target.parent, delete=False) as destination:
                        staged = Path(destination.name)
                        try:
                            with source.open("rb") as content:
                                shutil.copyfileobj(content, destination)
                            destination.flush()
                            staged.replace(target)
                        finally:
                            staged.unlink(missing_ok=True)
            with suppress(FileExistsError):
                with (self.original / "storyboard.json").open("x", encoding="utf-8") as file:
                    file.write(json_text(storyboard.model_dump(exclude_none=True)))
            state = manager.load()
            manager.register_raw(state, self.snapshot_original())
            manager.save(state)

    def create_folders(self) -> None:
        for folder in (self.root, self.original, self.work, self.output, self.archive):
            self.mkdir(folder)

    def mkdir(self, path: Path) -> None:
        if path.is_symlink():
            raise ProjectError(f"쓰기 경로에 심볼릭 링크가 있습니다. {path}")
        path.mkdir(parents=True, exist_ok=True)

    def load_storyboard(self) -> Storyboard:
        return Storyboard.model_validate_json(
            (self.original / "storyboard.json").read_text(encoding="utf-8")
        )

    @contextmanager
    def locked(self) -> Iterator[None]:
        self.mkdir(self.work)
        self.mkdir(self.output)
        self.mkdir(self.archive)
        descriptor = self.work / ".render.lock"
        if descriptor.is_symlink():
            raise ProjectError(f"렌더 잠금 경로가 심볼릭 링크입니다. {descriptor}")
        with descriptor.open("a") as lock:
            filelock.lock(lock)
            yield

    def snapshot_original(self) -> dict[str, tuple[str, int]]:
        snapshot = {}
        if not self.original.is_dir() or self.original.is_symlink():
            raise ProjectError(f"원본 폴더를 확인해 주세요. {self.original}")
        for directory, dirs, files in os.walk(self.original):
            for name in sorted(dirs + files):
                path = Path(directory) / name
                if path.is_symlink():
                    raise ProjectError(f"원본 폴더의 심볼릭 링크를 확인해 주세요. {path}")
                if path.is_dir():
                    continue
                if not path.is_file():
                    raise ProjectError(f"일반 파일이 아닌 원본입니다. {path}")
                snapshot[str(path.relative_to(self.original))] = (
                    file_hash(path), path.stat().st_mtime_ns,
                )
        return snapshot

    def backup(self, files: list[Path] | None = None) -> dict[str, Path]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        numbers = [int(match[1]) for path in self.archive.iterdir()
                   if (match := re.match(r".+_v(\d+)_", path.name))]
        revision = max(numbers, default=0) + 1
        archived = {}
        sources = files if files is not None else [self.output / name for name in DELIVERABLES]
        for source in sources:
            name = source.name
            if source.is_file():
                saved = self.archive / f"{source.stem}_v{revision}_{stamp}{source.suffix}"
                shutil.copy2(source, saved)
                archived[name] = saved
        return archived

    def asset(self, configured: str) -> Path:
        relative = Path(configured)
        if relative.is_absolute() or ".." in relative.parts:
            raise ProjectError(f"프로젝트 상대 에셋 경로가 필요합니다. {configured}")
        path = self.root / relative
        try:
            path.resolve().relative_to(self.root)
        except ValueError as exc:
            raise ProjectError(f"에셋이 프로젝트 밖을 가리킵니다. {configured}") from exc
        return path

    def tts_expected(self, scene: Scene) -> Path:
        if scene.assets.tts:
            return self.asset(scene.assets.tts)
        return self.work / "gen_assets" / f"tts_{scene.id}.wav"

    def tts(self, scene: Scene) -> Path | None:
        expected = self.tts_expected(scene)
        candidates = [expected]
        candidates.extend(
            self.work / "gen_assets" / f"tts_{scene.id}{extension}"
            for extension in AUDIO_EXTENSIONS
        )
        candidates.extend(
            self.original / "tts" / f"{scene.id}{extension}" for extension in AUDIO_EXTENSIONS
        )
        files = [path for path in dict.fromkeys(candidates) if path.is_file()]
        if len(files) > 1:
            raise ProjectError(f"{scene.id}의 TTS 파일이 둘 이상입니다.")
        return self.asset(files[0].relative_to(self.root).as_posix()) if files else None


def speedcut_home() -> Path:
    return Path(os.environ.get("SPEEDCUT_HOME", "~/SPEEDCUT")).expanduser().resolve()


def json_text(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def atomic_text(path: Path, text: str) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(text.encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


@lru_cache(maxsize=768)
def _file_hash(path: Path, stamp: tuple) -> str:
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def file_hash(path: Path) -> str:
    stat = path.stat()
    return _file_hash(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


def data_hash(data) -> str:
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()
