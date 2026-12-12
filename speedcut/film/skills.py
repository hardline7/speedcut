"""공통 스킬 설치: speedcut-film 스킬(이 폴더의 skill/)과 lemo-opuscar 스킬을 네 AI의 스킬 폴더에 같은 내용으로 둡니다.

Claude는 lemo-opuscar를 플러그인으로 이미 갖고 있으므로 speedcut-film만 넣습니다.
"""

from __future__ import annotations

import filecmp
from pathlib import Path
import shutil

from speedcut.film import lemo

SOURCE = Path(__file__).resolve().parent / "skill"
NAME = "speedcut-film"


def targets() -> dict[str, Path]:
    home = Path.home()
    return {"claude": home / ".claude" / "skills", "codex": home / ".codex" / "skills",
            "grok": home / ".grok" / "skills", "gemini": home / ".agents" / "skills"}


def _same(source: Path, target: Path) -> bool:
    if not target.is_dir():
        return False
    compare = filecmp.dircmp(source, target)
    return not (compare.left_only or compare.diff_files) and all(
        _same(source / name, target / name) for name in compare.common_dirs)


def _copy(source: Path, target: Path) -> bool:
    if _same(source, target):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, dirs_exist_ok=True)
    return True


def install(*, log=print) -> dict:
    """설치된 AI(홈 폴더가 있는 것)마다 스킬을 넣거나 새로 고칩니다. 바뀐 것만 복사합니다."""
    setup = lemo.skill_setup()
    lemo_skill = setup.parents[1] if setup else None
    report = {}
    for agent, folder in targets().items():
        if not folder.parent.is_dir():
            report[agent] = "AI 없음"
            continue
        changed = _copy(SOURCE, folder / NAME)
        if agent != "claude" and lemo_skill is not None:
            changed = _copy(lemo_skill, folder / "lemo-opuscar") or changed
        report[agent] = "설치함" if changed else "최신"
    if any(value == "설치함" for value in report.values()):
        log("공통 스킬(speedcut-film, lemo-opuscar)을 AI들에 설치했습니다: "
            + ", ".join(f"{name} {state}" for name, state in report.items()))
    return report
