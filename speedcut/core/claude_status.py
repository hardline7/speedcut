"""Local heartbeat written by Claude Code (or the AI CLI writing step 11) and read by the dashboard."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from speedcut.project import Project, ProjectError, atomic_text, json_text, speedcut_home


def write(status: str, project: Project | None = None, *, home: Path | None = None, agent: str | None = None) -> Path:
    if status not in {"idle", "working", "offline"}:
        raise ProjectError("Claude 상태에 idle, working, offline 중 하나를 사용해 주세요.")
    if agent is not None and not re.fullmatch(r"[a-z]{1,20}", agent):
        raise ProjectError("AI 이름을 확인해 주세요.")
    if project:
        if not (project.root / "project.json").is_file():
            raise ProjectError("Claude 상태를 기록할 프로젝트가 없습니다.")
        project.mkdir(project.work)
        target = project.asset("work/claude_status.json")
    else:
        base = home or speedcut_home()
        base.mkdir(parents=True, exist_ok=True)
        target = base / ".claude_status.json"
        if target.is_symlink():
            raise ProjectError("Claude 상태 기록 경로를 확인해 주세요.")
    row = {"status": status, "at": datetime.now(timezone.utc).isoformat()}
    if agent:
        row["agent"] = agent  # 대시보드가 연결한 AI CLI가 쓴 기록입니다. 없으면 Claude Code 세션입니다.
    atomic_text(target, json_text(row))
    return target


def read(project: Project, home: Path | None = None) -> dict | None:
    base = home or speedcut_home()
    active = datetime.now(timezone.utc)
    for parent, name in ((project.work, "claude_status.json"), (base, ".claude_status.json")):
        path = parent / name
        if parent.is_symlink() or path.is_symlink():
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            timestamp = datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
            age = (active - timestamp).total_seconds()
            if row["status"] in {"idle", "working", "offline"} and -5 <= age < 60:
                agent = row.get("agent")
                return {"status": row["status"], "at": row["at"],
                        **({"agent": agent} if isinstance(agent, str) and re.fullmatch(r"[a-z]{1,20}", agent) else {})}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return None
