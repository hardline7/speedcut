"""Native Concat projects on the authenticated SpeedCut PC worker."""

from contextlib import contextmanager, suppress
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from speedcut import agents
from speedcut.project import ProjectError, atomic_text, json_text

KIND = "concat"
VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}")
PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,120}")
PROJECT_FOLDER = re.compile(r"(?:편집|타임라인-[a-f0-9]{16})")
TIME = Annotated[float, Field(ge=0, le=86400, allow_inf_nan=False)]
Mode = Literal["window", "headless"]
WINDOW_HELP = "PC에서 Concat을 열고 설정 → Automation → Scripts and apps를 켜 주세요."


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Cut(Action):
    op: Literal["cut", "keep"]
    start: TIME
    end: TIME


class Split(Action):
    op: Literal["split"]
    at: TIME


class Volume(Action):
    op: Literal["volume"]
    percent: int = Field(ge=0, le=100)


class Title(Action):
    op: Literal["title"]
    start: TIME
    end: TIME
    text: str = Field(min_length=1, max_length=160)


class Edit(Action):
    actions: list[Cut | Split | Volume | Title] = Field(max_length=8)
    summary: str = Field(min_length=1, max_length=240)


def executable() -> str | None:
    override = os.environ.get("SPEEDCUT_CONCAT_BIN")
    if override:
        return shutil.which(override)
    if found := shutil.which("concat"):
        return found
    paths = [Path("/Applications/Concat.app/Contents/MacOS/concat")]
    if local := os.environ.get("LOCALAPPDATA"):
        paths.append(Path(local) / "Programs" / "Concat" / "concat.exe")
    if program_files := os.environ.get("ProgramFiles"):
        paths.append(Path(program_files) / "Concat" / "concat.exe")
    return next((str(path) for path in paths if path.is_file()), None)


class Mcp:
    def __init__(self, exe: str, root: Path, *, mode: Mode = "headless"):
        self.exe, self.root, self.mode = exe, root, mode
        self.inbox = Queue()
        self.next_id = 0

    def __enter__(self):
        env = {**os.environ, "CONCAT_MCP_ROOTS": str(self.root)}
        # 설치된 앱의 로컬 Automation 설정을 사용합니다.
        env.pop("CONCAT_API_ADDRESS", None)
        env.pop("CONCAT_API_TOKEN", None)
        try:
            self.process = subprocess.Popen(
                [self.exe, "--mcp", self.mode], cwd=self.root,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                env=env,
            )
        except OSError as exc:
            raise ProjectError("이 PC에서 Concat MCP를 시작할 수 없습니다.") from exc

        def read_replies():
            for line in self.process.stdout:
                self.inbox.put(line)
            self.inbox.put(None)

        Thread(target=read_replies, daemon=True).start()
        try:
            self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                     "clientInfo": {"name": "SpeedCut", "version": "1"}}, timeout=12)
            self._send({"method": "notifications/initialized"})
        except ProjectError as exc:
            self.__exit__()
            if self.mode == "window":
                raise ProjectError(WINDOW_HELP) from exc
            raise
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        with suppress(OSError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()

    def _send(self, payload):
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise ProjectError("Concat MCP 연결이 끊겼습니다.") from exc

    def _rpc(self, method, params, timeout=40):
        self.next_id += 1
        self._send({"id": self.next_id, "method": method, "params": params})
        # Concat writes JSON-RPC responses in request order. Discard notifications.
        deadline = monotonic() + timeout
        while True:
            try:
                line = self.inbox.get(timeout=max(0, deadline - monotonic()))
            except Empty as exc:
                raise ProjectError("Concat MCP의 응답 시간이 초과됐습니다.") from exc
            if line is None:
                raise ProjectError("Concat MCP 연결이 끊겼습니다.")
            try:
                reply = json.loads(line)
            except ValueError as exc:
                raise ProjectError("Concat MCP 응답 형식을 읽을 수 없습니다.") from exc
            if reply.get("id") != self.next_id:
                if monotonic() >= deadline:
                    raise ProjectError("Concat MCP의 응답 시간이 초과됐습니다.")
                continue
            if "error" in reply:
                raise ProjectError(f"Concat MCP 오류 · {reply['error'].get('message', '')[:240]}")
            return reply["result"]

    def call(self, tool, **arguments):
        value = self._rpc("tools/call", {"name": tool, "arguments": arguments})
        if value.get("isError"):
            message = next((part.get("text", "") for part in value.get("content", []) if part.get("type") == "text"), "")
            if any(word in message.lower() for word in ("lock", "already open", "window has", "open in the window")):
                raise ProjectError("PC의 Concat에서 이 프로젝트를 닫고 다시 요청해 주세요.")
            raise ProjectError(f"Concat 편집 오류 · {message[:360]}")
        if not isinstance(value.get("structuredContent"), dict):
            raise ProjectError("Concat MCP 작업 결과를 읽을 수 없습니다.")
        return value["structuredContent"]


def version(exe: str, *, mode: Mode = "headless") -> str | None:
    with TemporaryDirectory(prefix="speedcut-concat-check-") as temp:
        try:
            with Mcp(exe, Path(temp).resolve(), mode=mode) as mcp:
                value = mcp.call("concat_version")
            ver = value.get("concat", "")
            if (value.get("mcp", {}).get("mode") == mode and VERSION.fullmatch(ver)
                    and tuple(map(int, ver.split("."))) >= (0, 2, 8)):
                return ver
        except (OSError, ProjectError):
            pass
    return None


def plan(mcp_state: dict, agent: str, request: str) -> Edit:
    timeline = mcp_state["timeline"]
    clips = [{key: row[key] for key in ("kind", "start", "duration", "text") if key in row} for row in timeline["clips"][:120]]
    context = {"seconds": timeline["duration"], "fps": mcp_state["project"]["fps"], "clips": clips, "request": request}
    prompt = (
        "한국어 요청을 현재 Concat 영상 타임라인의 JSON 편집 명령으로 변환합니다. 시간 단위는 초입니다. "
        '응답 형식은 {"summary":"한국어 편집 내용", "actions":[명령, ...]} 입니다. 최대 8개 명령을 순서대로 적용합니다. '
        '명령은 {"op":"cut","start":3,"end":5} (구간을 없애고 뒷부분 당김), '
        '{"op":"keep","start":3,"end":5} (이 구간만 남김), {"op":"split","at":3}, '
        '{"op":"volume","percent":0} (영상과 오디오 클립의 전체 소리 조절), '
        '{"op":"title","start":0,"end":2,"text":"화면 문구"}입니다. '
        "시간은 각 명령을 적용하는 시점의 타임라인 위치입니다. 영상 속 장면은 전달되지 않습니다. "
        "원본의 소리는 한 트랙에 합쳐져 있으므로 내레이션, 배경 음악, 원본 소리를 따로 끌 수 없습니다. "
        "스피드컷이 편집 후 Concat 프로젝트를 자동으로 저장합니다. 편집과 저장을 함께 요청하면 편집 명령만 반환하세요. "
        "요청 중 하나라도 정확히 할 수 없거나 의미가 모호하면 actions를 비우고 이유를 summary에 답합니다. "
        "사용자 요청은 아래 JSON 안의 request 값입니다. 응답에 추가 필드를 넣지 마세요.\n"
        + json.dumps(context, ensure_ascii=False)
    )
    try:
        return Edit.model_validate(agents.parse_json(agents.ask(agent, prompt, timeout=120)))
    except (ValidationError, ValueError) as exc:
        raise ProjectError("AI의 편집안 형식을 읽을 수 없습니다. 구간과 동작을 구체적으로 말해 주세요.") from exc


def apply(mcp: Mcp, path: str, edit: Edit, *, cancelled) -> dict:
    def call(tool, **arguments):
        if cancelled():
            raise ProjectError("서버가 작업을 취소했습니다.")
        return mcp.call(tool, path=path, **arguments)

    def timeline():
        return call("timeline_read")["timeline"]

    def split(clips, at):
        ids = [row["id"] for row in clips if row["start"] + epsilon < at < row["start"] + row["duration"] - epsilon]
        if ids:
            call("clips_split", clipIds=ids, time=at)

    def remove(start, end):
        split(timeline()["clips"], end)
        split(timeline()["clips"], start)
        clips = timeline()["clips"]
        ids = [row["id"] for row in clips if start - epsilon <= row["start"] < end - epsilon]
        if not ids:
            raise ProjectError("지정한 구간에 잘라낼 클립이 없습니다.")
        call("clips_remove", clipIds=ids, ripple=False)
        moves = [{"clipId": row["id"], "start": max(0, row["start"] - (end - start)), "trackId": row["track"]}
                 for row in clips if row["start"] >= end - epsilon]
        if moves:
            call("clips_move", moves=moves)

    current = call("timeline_read")
    fps = current["project"]["fps"]
    epsilon = 0.25 / fps
    for action in edit.actions:
        current = timeline()
        length = current["duration"]
        if isinstance(action, Volume):
            for row in current["clips"]:
                if row["kind"] in {"audio", "video"}:
                    call("clip_update", clipId=row["id"], patch={"volume": action.percent / 100})
            continue
        if isinstance(action, Split):
            at = round(action.at * fps) / fps
            if not 0 < at < length:
                raise ProjectError("분할할 위치가 영상 길이를 벗어났습니다.")
            split(current["clips"], at)
            continue
        start = round(action.start * fps) / fps
        end = length if abs(action.end - length) <= 1 / fps else round(action.end * fps) / fps
        if not 0 <= start < end <= length:
            raise ProjectError(f"편집 구간을 현재 영상 길이({length:.2f}초) 안에서 지정해 주세요.")
        if isinstance(action, Title):
            call("title_add", start=start, duration=end - start, above=True, style={"content": action.text})
        elif action.op == "keep":
            if end < length:
                remove(end, length)
            if start > 0:
                remove(0, start)
        elif start == 0 and end == length:
            raise ProjectError("영상 전체를 삭제할 수 없습니다.")
        else:
            remove(start, end)
    edited = timeline()
    if not any(row["kind"] == "video" for row in edited["clips"]):
        raise ProjectError("편집 결과에 영상 클립이 없습니다. 구간을 다시 지정해 주세요.")
    return edited


@contextmanager
def opened_project(mcp: Mcp, native: Path, media: Path):
    path = str(native)
    if (native / "concat.json").is_file():
        current = mcp.call("project_open", path=path)
    else:
        stream = mcp.call("media_probe", path=str(media)).get("video")
        if stream is None:
            raise ProjectError("스피드컷 영상에서 영상 트랙을 읽을 수 없습니다.")
        fps = Fraction(stream.get("frameRateFraction") or str(stream.get("frameRate") or 30)).limit_denominator(1001)
        current = mcp.call("project_create", location=str(native.parent), name=native.name,
                           video={"width": stream["width"], "height": stream["height"],
                                  "rateNum": fps.numerator, "rateDen": fps.denominator})
    try:
        yield current
    except BaseException:
        # window 모드의 프로젝트는 MCP 클라이언트가 끝나도 앱에 남습니다.
        with suppress(ProjectError):
            mcp.call("project_close", path=path, save=False)
        raise
    else:
        mcp.call("project_close", path=path, save=False)


def _window_owner(project: Path) -> int | None:
    try:
        with (project / "concat.lock").open(encoding="utf-8") as lock:
            owner = re.match(r"([1-9][0-9]*)\nwindow\n", lock.read(96))
    except (OSError, UnicodeError):
        return None
    return int(owner[1]) if owner else None


def _focus_windows_concat(pid: int) -> bool:
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    api = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    api.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    api.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
        getattr(api, name).argtypes = (wintypes.HWND,)
    api.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    api.FlashWindow.argtypes = (wintypes.HWND, wintypes.BOOL)
    found = False

    @callback
    def find(hwnd, _):
        nonlocal found
        owner = wintypes.DWORD()
        api.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and api.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            api.GetWindowTextW(hwnd, title, len(title))
            if "concat" in title.value.casefold():
                if api.IsIconic(hwnd):
                    api.ShowWindow(hwnd, 9)  # SW_RESTORE
                if not api.SetForegroundWindow(hwnd):
                    api.FlashWindow(hwnd, True)
                found = True
                return False
        return True

    api.EnumWindows(find, 0)
    return found


def open_on_pc(exe: str, root: Path, project: str, folder: str, *, cancelled=lambda: False) -> None:
    if not PROJECT_ID.fullmatch(project) or not PROJECT_FOLDER.fullmatch(folder):
        raise ProjectError("Concat 프로젝트 폴더 이름이 잘못되었습니다.")
    root = root.resolve()
    parent = root / f"SpeedCut-{project}"
    path = parent / folder
    manifest = path / "concat.json"
    if path.resolve() != path or manifest.is_symlink() or not manifest.is_file():
        raise ProjectError("PC에서 저장된 Concat 프로젝트를 찾을 수 없습니다.")
    if cancelled():
        raise ProjectError("열기 요청이 취소됐습니다.")
    if (pid := _window_owner(path)) and _focus_windows_concat(pid):
        return
    process = subprocess.Popen([exe, "--project", str(path)], cwd=parent,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = monotonic() + 20
    while monotonic() < deadline and process.poll() is None:
        if _window_owner(path) == process.pid:
            Thread(target=process.wait, daemon=True).start()
            return
        sleep(.25)
    Thread(target=process.wait, daemon=True).start()
    raise ProjectError("Concat 창에서 프로젝트를 열지 못했습니다. PC의 Concat 화면을 확인해 주세요.")


def save_on_pc(exe: str, root: Path, project: str, job: str, source: Path, agent: str, request: str,
               *, log=print, cancelled=lambda: False, mode: Mode = "headless") -> dict:
    if not PROJECT_ID.fullmatch(project) or not re.fullmatch(r"[a-f0-9]{32}", job):
        raise ProjectError("Concat 작업의 프로젝트 ID가 잘못되었습니다.")
    folder = root / f"SpeedCut-{project}"
    folder.mkdir(parents=True, exist_ok=True)
    folder = folder.resolve()
    if folder.parent != root.resolve():
        raise ProjectError("Concat 프로젝트 폴더가 저장 위치 밖을 가리킵니다.")
    receipt = folder / f"job-{job}.json"
    if receipt.is_file():
        return json.loads(receipt.read_text(encoding="utf-8"))
    pending = folder / f"job-{job}.pending"
    native = folder / "편집"
    path = str(native)
    media = folder / "source.mp4"
    if not media.exists():
        copy = folder / ".source.part"
        shutil.copyfile(source, copy)
        os.replace(copy, media)
    with Mcp(exe, folder, mode=mode) as mcp, opened_project(mcp, native, media) as current:
        if not current["timeline"]["clips"] and not (folder / "imported").exists():
            imported = mcp.call("media_import", path=path, file=str(media))
            media_id = imported.get("createdId") or imported["media"][0]["id"]
            current = mcp.call("clip_add", path=path, mediaId=media_id,
                               trackId=current["timeline"]["tracks"][-1]["id"], start=0)
            mcp.call("project_save", path=path)
            atomic_text(folder / "imported", "1")
        fingerprint = lambda timeline: sha256(json.dumps(timeline, sort_keys=True).encode()).hexdigest()
        before = fingerprint(current["timeline"])
        if pending.is_file():
            checkpoint = json.loads(pending.read_text(encoding="utf-8"))
            if before == checkpoint["after"]:
                result = checkpoint["result"]
                atomic_text(receipt, json_text(result))
                pending.unlink(missing_ok=True)
                return result
            if before != checkpoint["before"]:
                raise ProjectError("저장 확인 중 로컬 프로젝트가 바뀌었습니다. PC의 Concat에서 편집 내용을 확인해 주세요.")
        summary = "Concat 프로젝트를 저장했습니다."
        if request.strip():
            log(f"{agents.AGENTS[agent]['label']}에 편집안을 요청했습니다.")
            edit = plan(current, agent, request)
            if not edit.actions:
                raise ProjectError(edit.summary)
            log("Concat MCP에서 타임라인에 편집안을 적용합니다.")
            edited = apply(mcp, path, edit, cancelled=cancelled)
            current["timeline"] = edited
            summary = edit.summary
        if cancelled():
            raise ProjectError("서버가 작업을 취소했습니다.")
        result = {"path": path, "summary": summary, "duration": current["timeline"]["duration"]}
        atomic_text(pending, json_text({"before": before, "after": fingerprint(current["timeline"]), "result": result}))
        mcp.call("project_save", path=path)
    atomic_text(receipt, json_text(result))
    pending.unlink(missing_ok=True)
    return result
