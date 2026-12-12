"""영상 제작 옵션: 기본값은 여기 한 곳에서 정하고, 마지막으로 고른 값을 저장해 둡니다.

기획과 새로 만들기가 제작 기본값을 공유합니다. 스타일은 매 제작에서 AI 추천으로 시작합니다.
서버(DB 켜짐)에서는 app_settings 테이블에, PC에서는 SPEEDCUT 폴더의 film-options.json에 저장합니다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, field_validator

from speedcut import db, reasoning
from speedcut.project import atomic_text, json_text


class WorkModel(BaseModel):
    agent: Literal["claude", "codex"] = "claude"
    reasoning_effort: str = "auto"

    @field_validator("reasoning_effort")
    @classmethod
    def check_effort(cls, value, info):
        if value not in reasoning.LEVELS.get(info.data.get("agent"), ()):
            raise ValueError("이 작업 모델에서 사용할 수 없는 추론 모드입니다.")
        return value


DEFAULTS = {
    "autopilot": True,          # 오토파일럿
    "agent": "claude",          # 작업 모델
    "efforts": {name: "auto" for name in reasoning.LEVELS},
    "style": "auto",            # AI 추천
    "aspect": "9:16",           # 세로
    "seconds": "auto",          # AI 판단
    "engine": "voicestudio",    # Voice Studio
    "voice": "auto",            # 엔진의 기본 목소리(Voice Studio면 첫 프로필)
}
SECONDS = (30, 45, 60, 90, 120, 180, 300, 600, 900, 1200, 1800, 3600)
NAME = "film_options"


def clean(value) -> dict:
    """알 수 없는 키·값은 버리고 기본값으로 채웁니다."""
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    if isinstance(value.get("autopilot"), bool):
        out["autopilot"] = value["autopilot"]
    if value.get("agent") in ("claude", "codex"):
        out["agent"] = value["agent"]
    saved = value.get("efforts")
    if isinstance(saved, dict):
        out["efforts"] = {name: saved.get(name) if saved.get(name) in levels else "auto"
                          for name, levels in reasoning.LEVELS.items()}
    if value.get("aspect") in ("9:16", "16:9"):
        out["aspect"] = value["aspect"]
    seconds = value.get("seconds")
    if seconds == "auto" or (type(seconds) is int and seconds in SECONDS):
        out["seconds"] = seconds
    if value.get("engine") in ("voicestudio", "elevenlabs"):
        out["engine"] = value["engine"]
    if isinstance(value.get("voice"), str) and 0 < len(value["voice"]) <= 60:
        out["voice"] = value["voice"]
    return out


def _file(home: Path) -> Path:
    return home / "film-options.json"


def load(home: Path) -> dict:
    if db.enabled():
        with db.connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE name = %s", (NAME,)).fetchone()
        return clean(row[0] if row else None)
    try:
        return clean(json.loads(_file(home).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(home: Path, value) -> dict:
    value = clean(value)
    if db.enabled():
        with db.connect() as conn:
            conn.execute("INSERT INTO app_settings(name, value) VALUES (%s, %s::jsonb) ON CONFLICT (name) "
                         "DO UPDATE SET value = EXCLUDED.value, updated_at = now()", (NAME, json.dumps(value)))
    else:
        atomic_text(_file(home), json_text(value))
    return value
