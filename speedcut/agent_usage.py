"""Read subscription usage from the AI tools' local, authenticated CLI commands."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, timezone
import json
import math
from os import devnull
from pathlib import Path
from queue import Empty, Queue
import re
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time

from speedcut import agents

PERIODS = {"5h": "5시간", "weekly": "주간", "daily": "일간", "monthly": "월간"}
CODEX_WINDOWS = {300: "5시간", 1440: "일간", 10080: "주간"}
TIMEOUT = 14


def _reset(value):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            when = datetime.fromtimestamp(value, timezone.utc)
        else:
            when = datetime.fromisoformat(value)
        if when.tzinfo and when.year >= 2000:
            return when.isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    return None


def _window(label: str, value, *, used: bool, reset=None, group: str = "") -> dict | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        return None
    remaining = max(0, min(100, 100 - value if used else value))
    return {"label": label, "remaining": round(remaining, 2), "resets_at": _reset(reset), "group": group}


def _json(args: list[str]) -> dict:
    result = agents._run(args, timeout=TIMEOUT)
    if result.returncode != 0:
        return {}
    data = json.loads(result.stdout)
    return data if isinstance(data, dict) else {}


def _grok(exe: str, _home: Path) -> list[dict]:
    data = _json([exe, "usage", "--json"])
    if data.get("status") != "ok":
        return []
    row = _window(PERIODS.get(data.get("period"), "사용 한도"), data.get("usedPercent"), used=True,
                  reset=data.get("resetsAt"))
    return [row] if row else []


def _gemini(exe: str, _home: Path) -> list[dict]:
    data = _json([exe, "usage", "--json"])
    groups = ((data.get("command") or {}).get("data") or {}).get("groups") or []
    windows = []
    for group in groups:
        name = str(group.get("name") or "")[:60]
        for bucket in group.get("buckets", []):
            fraction = bucket.get("remaining_fraction")
            if not isinstance(fraction, (int, float)) or isinstance(fraction, bool):
                continue
            if row := _window(PERIODS.get(bucket.get("window"), "사용 한도"), 100 * fraction,
                              used=False, reset=bucket.get("reset_time"), group=name):
                windows.append(row)
    return windows


def _codex_windows(result: dict) -> list[dict]:
    limits = result.get("rateLimits") or {}
    windows = []
    for key in ("primary", "secondary"):
        value = limits.get(key) or {}
        duration = value.get("windowDurationMins")
        label = CODEX_WINDOWS.get(duration, f"{duration}분" if isinstance(duration, int) and duration > 0 else "사용 한도")
        if row := _window(label, value.get("usedPercent"), used=True, reset=value.get("resetsAt")):
            windows.append(row)
    return windows


def _codex(exe: str, _home: Path) -> list[dict]:
    deadline = time.monotonic() + TIMEOUT
    with TemporaryDirectory(prefix="speedcut-codex-usage-") as folder, subprocess.Popen(
        [exe, "app-server", "--listen", "stdio://"], cwd=folder, env=agents._environment(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        errors="replace",
    ) as process:
        messages = Queue()

        def read():
            for line in process.stdout:
                try:
                    messages.put(json.loads(line))
                except ValueError:
                    continue
            messages.put(None)

        reader = Thread(target=read, daemon=True)
        reader.start()

        def send(payload):
            process.stdin.write(json.dumps(payload) + "\n")
            process.stdin.flush()

        def response(request_id):
            while time.monotonic() < deadline:
                message = messages.get(timeout=max(.01, deadline - time.monotonic()))
                if message is None:
                    break
                if isinstance(message, dict) and message.get("id") == request_id:
                    return message.get("result") or {}
            return {}

        try:
            send({"method": "initialize", "id": 1, "params": {"clientInfo": {"name": "speedcut-usage", "version": "1"}}})
            if not response(1):
                return []
            send({"method": "initialized"})
            send({"method": "account/rateLimits/read", "id": 2})
            return _codex_windows(response(2))
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            reader.join(timeout=1)


CLAUDE_SECTION = re.compile(r"^\s*(Current session(?:\s*\([^)]*\))?|Current week(?:\s*\([^)]*\))?)\s*$", re.I)
CLAUDE_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(used|remaining)", re.I)


def _claude_windows(output: str) -> list[dict]:
    windows, section = [], None
    for line in output.splitlines():
        if match := CLAUDE_SECTION.fullmatch(line):
            header = match[1].lower()
            group = header.split("(", 1)[-1].rstrip(")") if "(" in header else ""
            label = "5시간" if header.startswith("current session") else "주간"
            section = (label, "" if group in ("5h", "all models") else group)
        elif section and (match := CLAUDE_PERCENT.search(line)):
            label, group = section
            row = _window(label, float(match[1]), used=match[2].lower() == "used", group=group)
            if row:
                windows.append(row)
            section = None
    return windows


def _claude(exe: str, home: Path) -> list[dict]:
    # /usage is a local UI command. Keep its session isolated from user project settings and tools.
    tmux = shutil.which("tmux")
    if not tmux:
        return []
    workspace = home / "cache" / "claude-quota"
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    if workspace.is_symlink() or not workspace.is_dir() or any(workspace.iterdir()):
        return []
    command = shlex.join([exe, "--setting-sources", "", "--tools", "", "--permission-mode", "plan",
                          "--strict-mcp-config", "/usage"])
    with TemporaryDirectory(prefix="sc-quota-") as tmp:
        socket = str(Path(tmp) / "terminal")
        env = {**agents._environment(), "DISABLE_AUTOUPDATER": "1", "LC_ALL": "C.UTF-8"}
        env.pop("TMUX", None)

        def terminal(*args):
            return subprocess.run([tmux, "-S", socket, "-f", devnull, *args], env=env,
                                  capture_output=True, text=True, timeout=3, encoding="utf-8", errors="replace")

        try:
            launched = terminal("new-session", "-d", "-x", "120", "-y", "44", "-c", str(workspace), command)
            if launched.returncode != 0:
                return []
            answered_trust = False
            windows = []
            deadline = time.monotonic() + TIMEOUT
            while time.monotonic() < deadline:
                pane = terminal("capture-pane", "-p")
                if pane.returncode != 0:
                    return []
                text = pane.stdout
                if not answered_trust and "I trust this folder" in text and not any(workspace.iterdir()):
                    # Only approve the empty directory created above, never a repository.
                    if "❯ No, exit" in text:
                        terminal("send-keys", "Down")
                    terminal("send-keys", "Enter")
                    answered_trust = True
                windows = _claude_windows(text)
                if windows and ("Current week" in text or time.monotonic() + 1 >= deadline):
                    return windows
                time.sleep(.3)
            return windows
        finally:
            with suppress(OSError, subprocess.TimeoutExpired):
                terminal("kill-server")


READERS = {"claude": _claude, "codex": _codex, "gemini": _gemini, "grok": _grok}


def snapshot(home: Path) -> list[dict]:
    def read(name):
        exe = agents.executable(name)
        if not exe:
            return None
        try:
            windows = READERS[name](exe, home)
        except (OSError, TypeError, ValueError, AttributeError, Empty, subprocess.TimeoutExpired):
            windows = []
        if not windows and not agents._logged_in(name, exe):
            return None
        label = "Gemini" if name == "gemini" else agents.AGENTS[name]["label"]
        return {"name": name, "label": label, "windows": windows}

    with ThreadPoolExecutor(max_workers=len(READERS)) as pool:
        return [row for row in pool.map(read, READERS) if row is not None]
