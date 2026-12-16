"""Per-turn OpenFilm MCP over stdio, with editing on a private project copy."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from functools import cached_property
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from speedcut import agents
from speedcut.film import openfilm, openfilm_assistant as assistant
from speedcut.project import Project, ProjectError, atomic_text, json_text

ASSET = re.compile(r"assets/[\w.-]+\.(?:mp4|webm|m4a|wav|png)", re.ASCII)
DECIMAL = re.compile(r"\d{1,7}(?:\.\d{1,3})?")
KNOWN_FILES = ("film.html", "captions.vtt")
READ = "timeline_read"
EDIT = "timeline_edit"
LOOK = "film_look"
ADD = "cut_add"
EDIT_CONFLICT = "편집 내용이 바뀌었습니다. 최신 타임라인에서 다시 요청해 주세요."


def _documents(folder):
    return {name: (folder / name).read_text() for name in KNOWN_FILES if (folder / name).is_file()}


def restore(folder, documents):
    before = _documents(folder)
    try:
        for name in KNOWN_FILES:
            if documents.get(name) == before.get(name):
                continue
            if name in documents:
                atomic_text(folder / name, documents[name])
            else:
                (folder / name).unlink(missing_ok=True)
    except OSError:
        for name in KNOWN_FILES:
            if name in before:
                atomic_text(folder / name, before[name])
            else:
                (folder / name).unlink(missing_ok=True)
        raise


def _copy_asset(source, target):
    try:
        return os.link(source, target)
    except OSError:
        return shutil.copyfile(source, target)


class Bridge:
    def __init__(self, work: Path):
        self.work = work
        self.folder = work / "project"
        self.request = json.loads((work / "request.json").read_text())
        self.calls = []
        self.edits = 0
        self.looks = 0

    def call_node(self, method, body=None):
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TZ", "PLAYWRIGHT_BROWSERS_PATH") if k in os.environ}
        env.update(OPENFILM_HOME=str(self.work / "studio"), OPENFILM_NO_BROWSER="1")
        command = ["node", str(openfilm.CODE_ROOT / "dashboard/tools/openfilm-mcp.mjs"),
                   str(openfilm.distribution()), str(self.folder), method]
        try:
            result = subprocess.run(command, input=json.dumps(body), capture_output=True, text=True, timeout=45, env=env)
            if result.returncode == 0:
                return json.loads(result.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            raise ProjectError("OpenFilm 도구가 응답하지 않았습니다.") from error
        raise ProjectError("OpenFilm에서 이 작업을 완료하지 못했습니다.")

    def native(self, method, params=None):
        value = self.call_node("native", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        if "error" in value:
            raise ProjectError("OpenFilm MCP 도구를 사용할 수 없습니다.")
        return value["result"]

    @cached_property
    def tools(self):
        official = {tool["name"]: tool for tool in self.native("tools/list")["tools"]}
        if not {LOOK, ADD} <= official.keys():
            raise ProjectError("OpenFilm의 영상 확인 및 클립 추가 도구를 찾을 수 없습니다.")
        look = {**official[LOOK], "description": "실제 프로젝트 영상을 지정한 시각에서 읽습니다. 타임라인 기준 초를 문자열로 1~3개 보내면 OpenFilm이 프레임 이미지와 확인 결과를 반환합니다.",
                "inputSchema": {"type": "object", "additionalProperties": False, "required": ["target"],
                                "properties": {"target": {"type": "array", "minItems": 1, "maxItems": 3,
                                                          "items": {"type": "string", "pattern": DECIMAL.pattern}}}}}
        add = {**official[ADD], "description": "이 프로젝트의 기존 assets 파일을 OpenFilm Cut 도구로 마지막 트랙에 추가합니다. timeline_read에서 확인한 경로를 사용하세요."}
        return [
            {"name": READ, "description": "현재 OpenFilm 타임라인의 클립 ID, 원본 위치, 타임라인 시간, 자막, 음소거와 선택을 읽습니다. 시각 확인에는 film_look을 사용하세요.",
             "inputSchema": {"type": "object", "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": EDIT, "description": "OpenFilm Studio의 편집 엔진으로 타임라인을 수정합니다. 시간 단위는 초입니다. cut은 전체 구간 삭제 및 싱크 유지, clip의 start/end만 소스 기준, volume은 0~200 퍼센트입니다.",
             "inputSchema": assistant.Plan.model_json_schema()}, look, add,
        ]

    def snapshot(self):
        native = self.call_node("read")
        if not native.get("doc") or native.get("problems"):
            raise ProjectError("OpenFilm 타임라인에 오류가 있습니다.")
        return assistant.snapshot_folder(self.folder, native["doc"], native["rev"],
            _documents(self.folder).get("captions.vtt"), self.request.get("selection", []))

    @staticmethod
    def duration(snapshot):
        return max((clip["end_at"] for track in snapshot["tracks"] for clip in track["clips"]), default=0)

    def call(self, name, arguments):
        if name == READ:
            data = self.snapshot()
            captions = assistant.read_captions(data.pop("captions") or "")
            data["captions"] = [{"index": index, "start": cue.start, "end": cue.end, "text": unescape(cue.text)}
                                for index, cue in enumerate((b for b in captions if isinstance(b, assistant.Cue)), 1)]
            data["duration"] = self.duration(data)
            for track in data["tracks"]:
                for clip in track["clips"]:
                    clip["volume_percent"] = round(clip.pop("volume", 1) * 100, 2)
            data["assets"] = sorted(f"assets/{path.name}" for path in (self.folder / "assets").iterdir()
                                    if path.is_file() and ASSET.fullmatch(f"assets/{path.name}"))
            return message(data)
        if READ not in self.calls:
            raise ProjectError("timeline_read로 현재 타임라인을 읽은 뒤 작업해 주세요.")
        if name == LOOK:
            return self.look(arguments)
        if name in {ADD, EDIT}:
            return self.change(name, arguments)
        raise ProjectError("이 프로젝트에서 제공하는 OpenFilm 도구를 선택해 주세요.")

    def look(self, arguments):
        target = arguments.get("target")
        duration = self.duration(self.snapshot())
        if (set(arguments) != {"target"} or not isinstance(target, list) or not 1 <= len(target) <= 3 or
                any(not isinstance(at, str) or not DECIMAL.fullmatch(at) or float(at) > duration
                    for at in target)):
            raise ProjectError("영상 길이 안의 프레임 시각을 초 단위로 1~3개 지정해 주세요.")
        if self.looks >= 4:
            raise ProjectError("이번 요청에서 영상 미리보기 도구를 네 번 사용했습니다.")
        self.looks += 1
        cache = self.folder / ".openfilm/cache/look"
        previous = {path: path.stat().st_mtime_ns for path in cache.rglob('*') if path.is_file()}
        result = self.native("tools/call", {"name": LOOK, "arguments": {"target": target}})
        for part in result["content"]:
            if part["type"] == "text":
                part["text"] = part["text"].replace(str(self.folder) + "/", "")
        if result.get("isError"):
            return result
        images = [path for path in cache.rglob('*') if path.suffix in {'.png', '.jpg'} and path.is_file()
                  and path.resolve().is_relative_to(cache) and previous.get(path) != path.stat().st_mtime_ns]
        if not images:
            raise ProjectError("OpenFilm이 영상 프레임을 만들지 못했습니다.")
        for path in images[:3]:
            if path.stat().st_size <= 5 * 1024 * 1024:
                result["content"].append({"type": "image", "mimeType": "image/png" if path.suffix == '.png' else "image/jpeg",
                                          "data": base64.b64encode(path.read_bytes()).decode()})
        if not any(part["type"] == "image" for part in result["content"]):
            raise ProjectError("영상 미리보기 이미지가 너무 큽니다.")
        return result

    def change(self, name, arguments):
        if self.edits >= 12:
            raise ProjectError("이번 요청에서 편집 도구를 열두 번 사용했습니다.")
        before = _documents(self.folder)
        try:
            if name == EDIT:
                value = assistant.prepare(self.snapshot(), assistant.Plan.model_validate(arguments))
                if value["ops"]:
                    self.call_node("edit", {"base": value["base"], "ops": value["ops"]})
                if value["captions"] is not None:
                    atomic_text(self.folder / "captions.vtt", value["captions"])
                result = message({"changed": value["applicable"], "summary": value["summary"]})
            else:
                files = arguments.get("files")
                if (set(arguments) != {"files"} or not isinstance(files, list) or not 1 <= len(files) <= 12 or
                        any(not isinstance(src, str) or not ASSET.fullmatch(src) or not (self.folder / src).is_file()
                            or not (self.folder / src).resolve().is_relative_to(self.folder / "assets") for src in files)):
                    raise ProjectError("현재 프로젝트의 assets에 있는 파일만 추가할 수 있습니다.")
                result = self.native("tools/call", {"name": ADD, "arguments": {"files": files}})
                if result.get("isError"):
                    restore(self.folder, before)
                    return result
            end = self.duration(self.snapshot())
            if end < .3 or (self.request.get("short", True) and end > 180.001):
                raise ProjectError("OpenFilm 쇼츠에는 0.3초 이상 180초 이하의 타임라인이 필요합니다.")
        except (OSError, ProjectError, ValidationError):
            restore(self.folder, before)
            raise
        if _documents(self.folder) != before:
            self.edits += 1
        return result

    def answer(self, request):
        if not isinstance(request, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        method = request.get("method")
        if "id" not in request:
            return None
        packet = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            params = request.get("params") or {}
            if method == "initialize":
                result = self.native(method, params)
                result["instructions"] = "Use these tools for the current OpenFilm project. Read the timeline before editing."
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tools}
            elif method == "tools/call":
                name = params.get("name")
                result = self.call(name, params.get("arguments") or {})
                if not result.get("isError"):
                    self.calls.append(name)
                    atomic_text(self.work / "tools.json", json_text(self.calls))
            else:
                return {**packet, "error": {"code": -32601, "message": "Method not found"}}
        except (OSError, ProjectError, ValidationError, ValueError, TypeError, AttributeError, KeyError) as error:
            result = {**message(str(error) if isinstance(error, ProjectError) else "도구 입력 형식을 확인해 주세요."), "isError": True}
        return {**packet, "result": result}


def message(value):
    return {"content": [{"type": "text", "text": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}]}


def serve(work):
    bridge = Bridge(work)
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}), flush=True)
            continue
        if (answer := bridge.answer(request)) is not None:
            print(json.dumps(answer, ensure_ascii=False), flush=True)


@contextmanager
def _workspace(project, *, expected=None, selection=None):
    output = assistant.directory(project)
    project.mkdir(output)
    source = openfilm.edit_folder(project)
    with TemporaryDirectory(prefix="mcp-", dir=output) as scratch:
        work = Path(scratch)
        copy = work / "project"
        copy.mkdir()
        with project.locked():
            revision = openfilm.revision(source)
            if expected is not None and revision != expected:
                raise ProjectError(EDIT_CONFLICT)
            before = _documents(source)
            restore(copy, before)
            shutil.copytree(source / "assets", copy / "assets", copy_function=_copy_asset)
            openfilm.require_revision(copy, revision, message=EDIT_CONFLICT)
        (copy / ".openfilm").mkdir()
        (copy / ".openfilm" / "opened").touch()
        atomic_text(work / "request.json", json_text({"selection": selection or [], "short": openfilm.short_limit(source)}))
        yield work, source, before, revision


def project_tool(project, name, arguments, *, expected=None):
    """Run a direct tool call from SpeedCut's service-level MCP."""
    if name not in {READ, LOOK, EDIT, ADD} or (name in {EDIT, ADD} and expected is None):
        raise ProjectError("도구 이름과 타임라인 리비전을 확인해 주세요.")
    with _workspace(project, expected=expected) as (work, source, before, revision):
        bridge = Bridge(work)
        if name == READ:
            result = bridge.call(READ, {})
            return json.loads(result["content"][0]["text"])
        if name == LOOK:
            return bridge.look(arguments)
        result = bridge.change(name, arguments)
        if result.get("isError"):
            return result
        after = _documents(bridge.folder)
        if after != before:
            with project.locked():
                openfilm.require_revision(source, revision, message=EDIT_CONFLICT)
                restore(source, after)
                revision = openfilm.revision(source)
        return {"saved": after != before, "revision": revision, "result": result["content"]}


def run(project: Project, token: str):
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ProjectError("편집 요청을 확인해 주세요.")
    output = assistant.directory(project)
    payload = json.loads((output / f"{token}.input.json").read_text())
    with _workspace(project, expected=payload["revision"], selection=payload.get("selection")) as (work, source, before, revision):
        print("현재 프로젝트의 OpenFilm MCP에 연결합니다.", flush=True)
        reply = agents.ask_openfilm(payload["agent"], payload["request"], work)
        tools_path = work / "tools.json"
        tools = list(dict.fromkeys(json.loads(tools_path.read_text()))) if tools_path.is_file() else []
        if READ not in tools:
            raise ProjectError("AI가 OpenFilm 타임라인을 읽지 못했습니다. 다시 요청해 주세요.")
        after = _documents(work / "project")
        saved = after != before and any(name in tools for name in (EDIT, ADD))
        result_path = output / f"{token}.json"
        result = {"summary": reply[:1600], "saved": saved, "tools": tools, "revision": None, "applicable": False}
        if saved:
            with project.locked():
                openfilm.require_revision(source, revision, message=EDIT_CONFLICT)
                atomic_text(output / f"{token}.before.json", json_text(before))
                restore(source, after)
                try:
                    result["revision"] = openfilm.revision(source)
                    atomic_text(result_path, json_text(result))
                except OSError:
                    restore(source, before)
                    raise
        else:
            atomic_text(result_path, json_text(result))


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
