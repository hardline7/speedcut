"""lemo-opuscar 스타일 라이브러리 위치와 스타일 목록.

라이브러리는 lemo-opuscar 스킬이 처음 실행될 때 ~/lemo-opuscar에 받아 둡니다(LEMO_OPUSCAR_HOME으로 바꿀 수 있음).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

from speedcut.project import ProjectError


def library() -> Path:
    return Path(os.environ.get("LEMO_OPUSCAR_HOME") or Path.home() / "lemo-opuscar").expanduser()


def skill_setup() -> Path | None:
    """설치된 플러그인의 setup.sh. 버전 폴더가 바뀌어도 찾도록 최신 것을 고릅니다."""
    root = Path.home() / ".claude" / "plugins" / "cache" / "lemolab" / "lemo-opuscar"
    found = sorted(root.glob("*/skills/lemo-opuscar/scripts/setup.sh"), key=lambda path: path.stat().st_mtime)
    return found[-1] if found else None


def python() -> Path:
    lib = library()
    for candidate in (lib / ".venv" / "Scripts" / "python.exe", lib / ".venv" / "bin" / "python"):
        if candidate.is_file():
            return candidate
    raise ProjectError("lemo-opuscar 라이브러리의 Python 환경이 없습니다. lemo-opuscar 스킬의 setup.sh deps voice를 먼저 실행해 주세요.")


def check() -> dict:
    lib = library()
    problems = []
    if not (lib / "AGENTS.md").is_file():
        problems.append("lemo-opuscar 라이브러리가 없습니다 (claude plugin install lemo-opuscar@lemolab 후 setup.sh 실행)")
    if not (lib / ".venv" / ".lemo-voice").is_file():
        problems.append("음성 패키지가 없습니다 (setup.sh deps voice)")
    if not shutil.which("claude"):
        problems.append("Claude CLI가 없습니다")
    if not skill_setup():
        problems.append("lemo-opuscar 플러그인이 설치되어 있지 않습니다")
    return {"ok": not problems, "library": str(lib), "problems": problems}


def styles() -> list[dict]:
    """선택할 수 있는 스타일 목록. 이미지 생성기가 따로 필요한 스타일(✦)은 뺍니다."""
    rows = []
    for path in sorted((library() / "styles").glob("*/style.json")):
        if path.parent.name.startswith("_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("needs"):
            continue
        from speedcut.film import style_names

        english, category = data.get("en") or path.parent.name, data.get("category_en") or ""
        rows.append({"slug": path.parent.name, "name": style_names.NAMES.get(path.parent.name, english), "name_en": english,
                     "category": style_names.CATEGORIES.get(category, category),
                     "line": data.get("line") or "", "uses": data.get("uses") or []})
    return rows


def style_slugs() -> set[str]:
    return {row["slug"] for row in styles()}
