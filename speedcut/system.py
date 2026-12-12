"""Local release maintenance, deliverable rollback, and redacted diagnostics."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from speedcut import filelock
from speedcut.core.state_manager import StateManager
from speedcut.project import Project, ProjectError, atomic_text, file_hash, json_text, speedcut_home


PRESERVE = {".git", ".local", ".venv", ".env", ".claude/settings.local.json"}
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".ruff_cache", ".DS_Store"}
RELEASE_FILES = {"pyproject.toml", "version.json", "speedcut/cli.py", "dashboard/static/index.html"}
ARCHIVE = re.compile(r"^engine_\d{8}_\d{6}_[0-9a-f]{8}$")
VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}(?:[-+][A-Za-z0-9.]+)?$")
OUTPUTS = {name: name for name in ("final.mp4", "final.srt", "final_en.srt", "final_ja.srt", "metadata.md",
                                    "qa.json", "review_list.md", "thumbnail_selection.json")}
OUTPUTS.update({f"thumb_0{i}.png": f"thumbnails/thumb_0{i}.png" for i in range(1, 4)})


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:8]


def _json(path: Path):
    if path.is_symlink():
        raise ProjectError(f"심볼릭 링크 경로를 확인해 주세요. {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def _regular(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ProjectError(f"배포 파일을 확인해 주세요. {path.name}")
    return file_hash(path)


def _get_home(home: Path | None) -> Path:
    base = home or speedcut_home()
    base.mkdir(parents=True, exist_ok=True)
    return base.resolve()


def _backups(base: Path) -> Path:
    target = base / "backups"
    if target.is_symlink():
        raise ProjectError("백업 저장 경로를 확인해 주세요.")
    target.mkdir(mode=0o700, exist_ok=True)
    return target


def _release(tree: Path) -> dict:
    if tree.is_symlink() or not tree.is_dir():
        raise ProjectError("설치된 engine 또는 배포 폴더를 확인해 주세요.")
    paths = {}
    for root, directories, files in os.walk(tree, followlinks=False):
        folder = Path(root)
        for name in list(directories):
            relative = (folder / name).relative_to(tree).as_posix()
            if name in SKIP_DIRS or relative in PRESERVE:
                directories.remove(name)
            elif (folder / name).is_symlink():
                raise ProjectError(f"배포 폴더에 심볼릭 링크가 있습니다. {relative}")
        for name in files:
            source = folder / name
            relative = source.relative_to(tree).as_posix()
            if name not in SKIP_DIRS and relative not in PRESERVE:
                paths[relative] = _regular(source)
    if not RELEASE_FILES <= paths.keys():
        raise ProjectError("배포 폴더에 엔진 실행 파일, 버전 또는 대시보드 빌드가 없습니다.")
    version = _json(tree / "version.json").get("version")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ProjectError("version.json의 배포 버전을 확인해 주세요.")
    return {"version": version, "files": paths}


def _copy_tree(tree: Path, dest: Path, manifest: dict) -> None:
    dest.mkdir()
    for name, digest in manifest["files"].items():
        source = tree / name
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if file_hash(target) != digest:
            raise ProjectError(f"배포 복사 중 파일이 변경되었습니다. {name}")


def _snapshot(tree: Path, folder: Path) -> Path:
    if folder.exists() or folder.is_symlink():
        raise ProjectError("같은 위치에 백업이 이미 있습니다.")
    manifest = _release(tree)
    with TemporaryDirectory(prefix=".snapshot-", dir=folder.parent) as tmp:
        pending = Path(tmp) / "payload"
        pending.mkdir()
        _copy_tree(tree, pending / "tree", manifest)
        atomic_text(pending / "manifest.json", json_text(manifest))
        pending.replace(folder)
    return folder


def _read_snapshot(folder: Path) -> tuple[Path, dict]:
    if folder.is_symlink() or not folder.is_dir():
        raise ProjectError("저장된 엔진 백업을 찾을 수 없습니다.")
    manifest = _json(folder / "manifest.json")
    tree = folder / "tree"
    if _release(tree) != manifest:
        raise ProjectError("엔진 백업 체크섬이 일치하지 않습니다.")
    return tree, manifest


def _engine_paths(base: Path, stamp: str) -> tuple[Path, Path, Path]:
    if not ARCHIVE.fullmatch(f"engine_{stamp}"):
        raise ProjectError("엔진 교체 복구 ID를 확인해 주세요.")
    return base / "engine", base / f".engine-stage-{stamp}", base / f".engine-previous-{stamp}"


def _move_local(source: Path, dest: Path) -> None:
    for name in sorted(PRESERVE):
        old, new = source / name, dest / name
        if old.exists() or old.is_symlink():
            new.parent.mkdir(parents=True, exist_ok=True)
            old.replace(new)


def _recover(base: Path) -> None:
    journal = base / ".engine-swap.json"
    if not journal.exists():
        return
    state = _json(journal)
    tree, staged, old = _engine_paths(base, state["stamp"])
    if state.get("committed"):
        if old.is_dir():
            shutil.rmtree(old)
    elif old.is_dir():
        if tree.is_dir():
            _move_local(tree, old)
            tree.replace(staged)
        old.replace(tree)
    if staged.is_dir():
        shutil.rmtree(staged)
    journal.unlink()


@contextmanager
def engine_use(home: Path | None = None):
    base = _get_home(home)
    path = base / ".maintenance.lock"
    if path.is_symlink():
        raise ProjectError("시스템 잠금 경로를 확인해 주세요.")
    with path.open("a") as file:
        filelock.lock(file, exclusive=False)
        if (base / ".engine-swap.json").exists():
            raise ProjectError("중단된 엔진 교체를 확인하려면 먼저 system baseline을 실행해 주세요.")
        yield


@contextmanager
def _maintenance(home: Path | None):
    base = _get_home(home)
    path = base / ".maintenance.lock"
    if path.is_symlink():
        raise ProjectError("시스템 잠금 경로를 확인해 주세요.")
    with path.open("a") as file:
        filelock.lock(file)
        _recover(base)
        yield base


def _baseline(base: Path) -> Path:
    folder = _backups(base) / "factory"
    if folder.exists():
        _read_snapshot(folder)
    else:
        _snapshot(base / "engine", folder)
    return folder


def register_baseline(home: Path | None = None) -> Path:
    with _maintenance(home) as base:
        return _baseline(base)


def _archive_memory(base: Path, backup: Path) -> None:
    memory = base / "user_memory"
    if memory.is_symlink():
        raise ProjectError("메모리 위치를 확인해 주세요.")
    if memory.is_dir():
        target = backup / "user_memory"
        shutil.copytree(memory, target, symlinks=True, ignore=shutil.ignore_patterns(
            ".learning.lock", ".learning-pending.json"))


def engine_change(action: str, *, source: Path | None = None, backup: str | None = None,
                  snapshot_memory: bool = False, apply: bool = False, home: Path | None = None) -> dict:
    with _maintenance(home) as base:
        tree = base / "engine"
        current = _release(tree)
        archives = _backups(base)
        baseline = archives / "factory"
        stamp = _stamp()
        destination = archives / f"engine_{stamp}"
        if action == "update" and source is not None:
            payload = source.expanduser().resolve()
            if payload == tree or payload.is_relative_to(tree):
                raise ProjectError("설치 폴더 외부의 배포 폴더를 지정해 주세요.")
            manifest = _release(payload)
        elif action == "factory-reset":
            if not baseline.is_dir():
                raise ProjectError("첫 배포본 기준이 없습니다. 설치본에서 system baseline으로 기준을 먼저 기록해 주세요.")
            payload, manifest = _read_snapshot(baseline)
        elif action == "rollback" and backup and ARCHIVE.fullmatch(backup):
            payload, manifest = _read_snapshot(archives / backup)
        else:
            raise ProjectError("업데이트 배포 경로 또는 엔진 백업 ID를 확인해 주세요.")
        description = {"action": action, "from_version": current["version"], "to_version": manifest["version"],
                       "applied": apply, "memory_preserved": True, "project_files_preserved": True}
        if not apply:
            return description
        _baseline(base)
        _snapshot(tree, destination)
        if snapshot_memory:
            _archive_memory(base, destination)
        _, staged, old = _engine_paths(base, stamp)
        journal = base / ".engine-swap.json"
        try:
            _copy_tree(payload, staged, manifest)
            atomic_text(journal, json_text({"stamp": stamp, "committed": False}))
            tree.replace(old)
            staged.replace(tree)
            _move_local(old, tree)
            atomic_text(journal, json_text({"stamp": stamp, "committed": True}))
        finally:
            if journal.exists():
                _recover(base)
            elif staged.is_dir():
                shutil.rmtree(staged)
        return {**description, "backup": destination.name, "restart_required": True}


def archives(home: Path | None = None) -> list[str]:
    folder = _get_home(home) / "backups"
    if folder.is_symlink() or not folder.is_dir():
        return []
    return sorted((path.name for path in folder.iterdir()
                   if path.is_dir() and not path.is_symlink() and ARCHIVE.fullmatch(path.name)), reverse=True)


def rollback_output(project: Project, revision: int | None = None) -> dict:
    manager = StateManager(project)
    if not manager.path.is_file():
        raise ProjectError("되돌릴 프로젝트를 확인해 주세요.")
    with project.locked(), TemporaryDirectory(prefix=".restore-", dir=project.output) as temporary:
        choices = {}
        for path in project.archive.iterdir():
            match = re.fullmatch(r"(.+)_v(\d+)_(\d{8}T\d{6}\.\d{6}Z)(\.[^.]+)", path.name)
            if match and (name := match[1] + match[4]) in OUTPUTS and path.is_file() and not path.is_symlink():
                choices.setdefault(int(match[2]), {})[name] = path
        available = sorted((n for n, files in choices.items() if "final.mp4" in files), reverse=True)
        pick = revision if revision is not None else (available[0] if available else None)
        if pick not in available:
            raise ProjectError("output/prev에 복원할 본편이 없습니다.")
        archived = choices[pick]
        tests = {name: file_hash(path) for name, path in archived.items()}
        pending = Path(temporary)
        for name, file in archived.items():
            shutil.copy2(file, pending / name)
            if file_hash(pending / name) != tests[name]:
                raise ProjectError("이전 출력이 복원 중에 변경됐습니다.")
        targets = {name: project.asset(f"output/{OUTPUTS[name]}") for name in archived}
        for path in targets.values():
            project.mkdir(path.parent)
        current = project.backup(list(targets.values()))
        restored = []
        try:
            for name, target in targets.items():
                (pending / name).replace(target)
                restored.append(name)
        except BaseException:
            for name in restored:
                if name in current:
                    shutil.copy2(current[name], pending / name)
                    (pending / name).replace(targets[name])
                else:
                    targets[name].unlink(missing_ok=True)
            raise
        manager.event("live_log", message=f"이전 본편 복원 · 버전 {pick}")
        return {"revision": pick, "files": sorted(archived), "sha256": tests["final.mp4"]}


MASKS = (
    (re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+"), "[인증 정보 마스킹]"),
    (re.compile(r"(?i)([\"']?\b(?:[\w-]*(?:api[_-]?key|token|password|passwd|secret|authorization|cookie|credential|session[_-]?id|client[_-]?secret)[\w-]*)\b[\"']?\s*[:=]\s*)(?:\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\s,;]+)"), r"\1[보호됨]"),
    (re.compile(r"(?i)-----BEGIN [^-\n]*(?:PRIVATE KEY|CERTIFICATE)-----[\s\S]*?-----END [^-\n]+-----"), "[키 마스킹]"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{12,}|AKIA[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{30,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b"), "[키 마스킹]"),
    (re.compile(r"(?i)(https?://[^\s?]+)\?[^\s]+"), r"\1?[주소 매개변수 마스킹]"),
    (re.compile(r"(?i)\b[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"), "[이메일 마스킹]"),
    (re.compile(r"(?i)(?:/Users/|/home/|[A-Z]:[\\/]Users[\\/])[^/\\\s\\]+"), "[사용자 홈]"),
    (re.compile(r"\b(?:01[016789]|0[2-6]\d?)\s*[-.]\s*\d{3,4}\s*[-.]\s*\d{4}\b"), "[전화번호 마스킹]"),
)


def redact(text: str) -> str:
    for pattern, replacement in MASKS:
        text = pattern.sub(replacement, text)
    return text


def _tail(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 128_000))
        if stream.tell():
            stream.readline()
        return stream.read(128_000).decode("utf-8", "replace")


def _masked_events(path: Path) -> str:
    events = []
    fields = {"type", "step", "status", "at", "message"}
    for line in _tail(path).splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(json.dumps({key: redact(str(value)) for key, value in event.items()
                                      if key in fields and value is not None}, ensure_ascii=False))
    return "\n".join(events)


def diagnose(project: Project | None = None, *, home: Path | None = None) -> Path:
    base = _get_home(home)
    folder = base / "diagnostics"
    if folder.is_symlink():
        raise ProjectError("진단 저장 경로를 확인해 주세요.")
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"diagnostic_{_stamp()}.zip"
    version_path = base / "engine/version.json"
    summary = {"version": _json(version_path).get("version") if version_path.is_file() else None,
               "python": sys.version.split()[0], "os": sys.platform,
               "tools": {command: bool(shutil.which(command)) for command in ("uv", "ffmpeg", "ffprobe", "ego-browser")}}
    with TemporaryDirectory(dir=folder, prefix=".diagnostic-") as temporary:
        staged = Path(temporary) / "diagnostic.zip"
        with ZipFile(staged, "w", ZIP_DEFLATED) as bundle:
            bundle.writestr("summary.json", json_text(summary))
            if project:
                state = StateManager(project).load()
                summary = {"mode": state.mode, "status": state.status, "step": state.current_step,
                           "last_error": redact(state.last_error or ""),
                           "steps": {key: item.status for key, item in state.steps.items()}}
                bundle.writestr("project-status.json", json_text(summary))
                if log := _tail(project.asset("work/run.log")):
                    bundle.writestr("run-masked.log", redact(log))
                if events := _masked_events(project.asset("work/events.jsonl")):
                    bundle.writestr("events-masked.jsonl", events)
        staged.chmod(0o600)
        staged.replace(target)
    return target
