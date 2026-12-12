"""Resolve project instructions, approved rules and engine defaults."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

import yaml

from speedcut.project import Project, ProjectError, Settings, atomic_text, json_text, speedcut_home

RULE = re.compile(r"^\s*-\s+\[(RULE-[\w-]+)\s*\|[^|]+\|\s*(enabled|disabled)\s*\]")
MACHINE = re.compile(r"<!--\s*(key=[\s\S]*?)\s*-->")
PARAM = re.compile(r"(?:^|\s)(key|value|condition|target_gate|applied_count|source_project)=")
KEYS = {
    "subtitle.strip_trailing_period": "no_period",
    "visual.style": "style",
    "visual.style_pack": "style_pack",
    "visual.subtitle_font": "subtitle_font",
    "visual.thumbnail_accent": "thumbnail_accent",
    "tts.voice": "voice",
    "cut.fillers": "fillers",
    "audio.sfx_gain_db": "sfx_gain_db",
    "audio.bgm_duck_db": "bgm_duck_db",
    "stt.model": "model",
    "stt.hint": "hint",
}


@dataclass(frozen=True)
class Resolved:
    settings: Settings
    sources: dict[str, str]
    preflight: list[str]
    warnings: list[str]

    def as_json(self) -> dict:
        return {
            "settings": {**self.settings.model_dump(), "size": list(self.settings.size)},
            "sources": self.sources, "preflight": self.preflight, "warnings": self.warnings,
        }


def machine_fields(line: str) -> dict:
    machine = MACHINE.search(line)
    if not machine:
        return {}
    comment = machine[1]
    fields = {}
    position = 0
    decoder = json.JSONDecoder()
    while match := PARAM.search(comment, position):
        start = match.end()
        try:
            value, position = decoder.raw_decode(comment, start)
        except json.JSONDecodeError:
            next_field = PARAM.search(comment, start)
            position = next_field.start() if next_field else len(comment)
            value = comment[start:position].strip()
        fields[match[1]] = value
    return fields


NOTE_NAMES = ("louis_notes.md", "my_style_note.md")
PREFERENCES = "work/preferences_snapshot.json"


def _memory_notes(project: Project, home: Path | None = None) -> dict[str, str]:
    if home is None and "SPEEDCUT_HOME" not in os.environ and project.root.parent.name == "projects":
        home = project.root.parent.parent
    folder = (home or speedcut_home()) / "user_memory"
    return {name: note.read_text(encoding="utf-8") for name in NOTE_NAMES
            if (note := folder / name).is_file() and not note.is_symlink()}


def capture_preferences(project: Project) -> None:
    """Pin the learned defaults on registration and preserve prior renders on migration."""
    path = project.asset(PREFERENCES)
    if path.is_file():
        return
    prior = project.asset("work/settings.resolved.json")
    if prior.is_file():
        old = json.loads(prior.read_text(encoding="utf-8"))
        values = old.get("settings", {})
        applied = {key: {"source": source, "value": values[key]}
                   for key, source in old.get("sources", {}).items() if key in values
                   and isinstance(source, str) and source.split("/", 1)[0] in NOTE_NAMES}
        payload = {"notes": {}, "applied": applied, "preflight": old.get("preflight", [])}
    else:
        payload = {"notes": _memory_notes(project)}
    project.mkdir(project.work)
    atomic_text(path, json_text(payload))


def resolve_settings(project: Project, *, storyboard_style: str | None = None,
                     flags: dict | None = None, home: Path | None = None) -> Resolved:
    config = json.loads((project.root / "project.json").read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ProjectError("project.json에 JSON 객체가 필요합니다.")
    tags = config.get("tags", [])
    overrides = config.get("overrides", {})
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ProjectError("project.json의 tags에 문자열 목록이 필요합니다.")
    if not isinstance(overrides, dict):
        raise ProjectError("project.json의 overrides에 JSON 객체가 필요합니다.")
    values = Settings().model_dump()
    sources = dict.fromkeys(values, "engine")
    warnings = []
    snapshot = project.asset(PREFERENCES)
    pinned = json.loads(snapshot.read_text(encoding="utf-8")) if snapshot.is_file() else None
    notes = pinned["notes"] if pinned is not None else _memory_notes(project, home)

    def apply(key: str, value, source: str) -> None:
        if key in values:
            values[key] = value
            sources[key] = source

    for key, row in (pinned or {}).get("applied", {}).items():
        apply(key, row["value"], row["source"])
    for filename in NOTE_NAMES:
        if not (contents := notes.get(filename)):
            continue
        if filename == "my_style_note.md":
            try:
                for key, value in _design_preferences(contents).items():
                    apply(key, value, f"{filename}/design_preset")
            except yaml.YAMLError:
                warnings.append("my_style_note.md의 YAML 설정을 읽지 못했습니다.")
        applicable = []
        for line in contents.splitlines():
            rule = RULE.match(line)
            if rule and rule[2] != "enabled":
                continue
            if not rule and (filename == "my_style_note.md" or not line.lstrip().startswith("-")):
                continue
            fields = machine_fields(line)
            if "key" not in fields or "value" not in fields:
                if rule:
                    warnings.append(f"{rule[1]}에 기계 설정이 없어 건너뜁니다.")
                continue
            condition = fields.get("condition")
            if condition is None or condition in tags:
                applicable.append((condition is not None, rule[1] if rule else "회고", fields))
        for _, rule_id, fields in sorted(applicable, key=lambda entry: entry[0]):
            key = fields["key"]
            if isinstance(key, str) and key != "kind":
                apply(KEYS.get(key, key), fields["value"], f"{filename}/{rule_id}")

    style_config = config.get("style_config", {})
    color_scheme = style_config.get("color_scheme") if isinstance(style_config, dict) else None
    if (isinstance(color_scheme, str) and not storyboard_style
            and (color_scheme != "A_signature_amber" or sources["style"] == "engine")):
        apply("style", color_scheme.split("_", 1)[0], "project.json/style_config")
    if storyboard_style:
        apply("style", storyboard_style, "storyboard.json")
    mode = config.get("mode")
    if mode:
        apply("kind", "gen" if mode == "gen" else "edit", "project.json/mode")
    aspect = config.get("aspect_ratio")
    if aspect:
        apply("vertical", aspect == "9:16", "project.json/aspect_ratio")
    resolution = config.get("resolution")
    if isinstance(resolution, list) and len(resolution) == 2:
        apply("width", resolution[0], "project.json/resolution")
        apply("height", resolution[1], "project.json/resolution")
    for key, value in config.items():
        apply(key, value, "project.json")
    for key, value in overrides.items():
        apply(KEYS.get(key, key), value, "project.json/overrides")
    for key, value in (flags or {}).items():
        if value is not None:
            apply(key, value, "CLI")

    preflight = (pinned or {}).get("preflight", _preflight(notes.get("louis_notes.md", "")))
    settings = Settings.model_validate(values)
    sources["size"] = sources["vertical"] if settings.vertical else (
        f"{sources['width']} (width), {sources['height']} (height)"
    )
    return Resolved(settings, sources, preflight, warnings)


def _design_preferences(contents: str) -> dict:
    lines = contents.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        return {}
    header = yaml.safe_load("\n".join(lines[1:end]))
    config = header.get("design_preset") if isinstance(header, dict) else None
    if not isinstance(config, dict):
        return {}
    preferences = {key: config[key] for key in ("style_pack", "subtitle_font", "thumbnail_accent")
                   if isinstance(config.get(key), str)}
    color = config.get("color_scheme")
    if isinstance(color, str) and color.partition("_")[0] in {"A", "B", "C", "D", "E", "F"}:
        preferences["style"] = color.partition("_")[0]
    return preferences


def _preflight(notes: str) -> list[str]:
    return [
        line.strip() for line in notes.splitlines()
        if "사전 체크" in line and line.lstrip().startswith("-")
    ]
