"""Bridge from the authenticated dashboard to the official OpenFilm cut workbench."""
from __future__ import annotations

from contextlib import suppress
from html import escape
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
import select
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import quote, urlsplit
from typing import Annotated, Literal
from uuid import uuid4
from zipfile import ZipFile

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from dashboard import data
from speedcut.film import concat_footage, footage, openfilm_import, openfilm, openfilm_assistant, openfilm_mcp, timeline
from speedcut.project import ENGINE, ProjectError, atomic_text, json_text

STUDIO_TOOLS = ENGINE / "dashboard/tools"
ASSET_NAME = re.compile(r"[\w.-]+\.(?:js|css|woff2|woff|png|svg|webp|avif|wasm)", re.ASCII)
PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
PREVIEW_FILE = re.compile(r"(?:film\.html|captions\.vtt|assets/[\w.-]+\.(?:mp4|webm|m4a|wav|png|srt|vtt))", re.ASCII)
PLAYER_FILE = re.compile(r"__film/(?:(?:[\w-]+/)*[\w.-]+\.(?:mjs|js|wasm|mp4|css)|frame-duration)", re.ASCII)
LOOK_FILE = re.compile(r"looks/[\w-][\w.-]*\.(?:ctf|clf|cube)", re.ASCII | re.IGNORECASE)
STUDIO_PLUGINS = {"film", "cut"}
ACTIONS = {"set", "move", "insert", "remove", "split", "props", "stage", "fields", "track", "track-layout", "reorder"}
FIELDS = {"at", "time", "start", "end", "volume", "fade", "volumeKeys", "speed", "reverse", "box", "size",
          "track", "trackOrder", "locked", "hidden", "muted", "disabled", "link", "src", "fit"}
EMPTY_LISTS = {
    "projects": ("projects",), "skills": ("catalog", "skills"), "saved/star": ("paths",),
    "saved/in-project": ("items",), "saved/places": ("places", "shelf", "hidden"), "saved/packs": ("packs",),
    "library": ("groups", "items", "packs", "starter"), "examples": ("examples",),
    "community/featured": ("featured",), "community/tutorials": ("tutorials",),
    "community/social": ("counts",), "community/social/mine": ("liked", "saved"),
    "library/added": ("ids",), "library/favorites": ("ids",), "library/voices": ("voices", "providers"),
    "providers": ("providers", "custom"),
}


class EditPrompt(BaseModel):
    agent: Literal["claude", "codex"]
    request: str = Field(min_length=2, max_length=2000)
    selection: list[Annotated[str, Field(max_length=220)]] = Field(default_factory=list, max_length=12)


def _valid_src(value):
    if not isinstance(value, str):
        return False
    path = urlsplit(value)
    return (not path.scheme and not path.netloc and not path.query and path.path.startswith("assets/")
            and PREVIEW_FILE.fullmatch(path.path) is not None and len(path.fragment) < 64
            and re.fullmatch(r"[\d,=.&#a-z-]*", path.fragment) is not None)


def _check_ops(body: bytes) -> None:
    try:
        ops = json.loads(body)["ops"]
        if not isinstance(ops, list) or not 0 < len(ops) <= 120:
            raise ValueError
        for op in ops:
            if op["op"] not in ACTIONS:
                raise ValueError
            fields = {key: op[key] for key in ("fields", "left", "right") if key in op}
            if op["op"] == "set":
                fields["set"] = {op["field"]: op.get("value")}
            if op["op"] == "props":
                fields.update((str(i), {row["prop"]: row.get("value")}) for i, row in enumerate(op["edits"]))
            if op["op"] == "insert" and isinstance(op.get("clip"), dict):
                fields["insert"] = {k: v for k, v in op["clip"].items() if k not in {"id", "kind"}}
                if "kind" in op["clip"] and op["clip"]["kind"] not in {"audio", "video", "image", "still"}:
                    raise ValueError
            for attrs in fields.values():
                if set(attrs) - FIELDS or any(k == "src" and not _valid_src(v) for k, v in attrs.items()):
                    raise ValueError
            if op.get("newTrackAttrs") and set(op["newTrackAttrs"]) - {"title"}:
                raise ValueError
    except (TypeError, ValueError, KeyError, AttributeError):
        raise HTTPException(422, "이 프로젝트의 영상·음성·자막으로 편집해 주세요.") from None


class Studio:
    def __init__(self, home: Path, active, jobs):
        self.home = home / "openfilm-studio"
        self.active = active
        self.jobs = jobs
        self.lock = Lock()
        self.process = None
        self.ports = {}
        self.key = None
        self.projects = {}

    def distribution(self) -> Path:
        try:
            return openfilm.distribution()
        except ProjectError as error:
            raise HTTPException(503, str(error)) from error

    def start(self):
        with self.lock:
            if self.process and self.process.poll() is None:
                return
            package = self.distribution()
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "TZ") if key in os.environ}
            env.update(OPENFILM_HOME=str(self.home), OPENFILM_SHARED_HOME=str(self.home), OPENFILM_NO_BROWSER="1")
            process = subprocess.Popen(["node", str(STUDIO_TOOLS / "openfilm-studio.mjs"), str(package)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True)
            try:
                if not select.select([process.stdout], [], [], 20)[0]:
                    raise TimeoutError("OpenFilm startup")
                info = json.loads(process.stdout.readline())
                self.ports = {key: urlsplit(info[key]).port for key in ("origin", "pages", "plugins", "relay")}
                self.key = info["key"]
            except (OSError, TypeError, KeyError, ValueError) as error:
                process.kill()
                process.wait()
                raise HTTPException(503, "OpenFilm Studio 시작에 실패했습니다.") from error
            self.process = process

    def close(self):
        with self.lock:
            if self.process:
                with suppress(OSError):
                    self.process.stdin.close()
                try:
                    self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
                self.process = None

    def connect(self, target: str, path: str, method="GET", body=None, headers=None):
        self.start()
        conn = HTTPConnection("127.0.0.1", self.ports[target], timeout=40)
        forwarded = dict(headers or {})
        if target in {"origin", "relay"}:
            forwarded["x-studio-key"] = self.key
        try:
            conn.request(method, path, body, forwarded)
            return conn, conn.getresponse()
        except (OSError, ValueError):
            conn.close()
            raise HTTPException(502, "OpenFilm Studio 연결이 끊어졌습니다.") from None

    def request(self, target, path, method="GET", body=None, headers=None):
        conn, response = self.connect(target, path, method, body, headers)
        try:
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def register(self, folder: Path):
        status, _, payload = self.request("origin", "/api/projects", "POST",
                                          json.dumps({"path": str(folder), "create": False}),
                                          {"content-type": "application/json"})
        if status != 200:
            raise HTTPException(502, "OpenFilm Studio에서 프로젝트를 열 수 없습니다.")
        return json.loads(payload)["project"]["id"]

    def open_project(self, id: str, *, register=True):
        item, _ = self.active(id)
        with item.locked():
            _, state = self.active(id)
            draft = concat_footage.current(item)
            finished = data.inside_file(item.root, item.output / "final.mp4")
            missing_concat = finished and (state.model_extra.get("film_brief") or {}).get("concat_editable")
            if not draft and not missing_concat and timeline.eligible(state) and not timeline.brief_ranking(state):
                try:
                    draft = timeline.prepare(item, state)
                except (ProjectError, FileNotFoundError):
                    if not finished:
                        raise
            if not draft and not finished:
                raise HTTPException(409, "완성 영상이 있어야 OpenFilm에서 편집할 수 있습니다.")
            if finished and openfilm.movie_index(item).is_file():
                if timeline.read(openfilm.movie_index(item))["latest"] == openfilm.movie_stamp(item):
                    draft = None
            if draft is None:
                openfilm.select_movie(item)
            else:
                openfilm.movie_index(item).unlink(missing_ok=True)
            if register or not (openfilm.edit_folder(item) / "film.html").is_file():
                try:
                    native = _stage(self, item, state, draft)
                except (ProjectError, FileNotFoundError):
                    if not finished or draft is None:
                        raise
                    # The manifest may survive cleanup of original media or voice checkpoints.
                    openfilm.select_movie(item)
                    native = _stage(self, item, state, None)
                self.projects[native] = id
        return item

    def render_project(self, id: str, revision: str | None = None):
        item, _ = self.active(id)
        with item.locked():
            self.active(id)
            with self.jobs.lock:
                if f"openfilm-ai:{id}" in self.jobs.active:
                    raise HTTPException(409, "OpenFilm AI 편집이 끝난 뒤 최종 렌더를 시작해 주세요.")
            expected = openfilm.revision(openfilm.edit_folder(item))
            if revision is not None and expected != revision:
                raise HTTPException(409, "타임라인이 바뀌었습니다. 최신 편집본을 먼저 읽어 주세요.")
            return self.jobs.start(id, ["film", "openfilm-render", str(item.root), expected])


def _folder(project):
    return openfilm.edit_folder(project).parent


def _config(project):
    try:
        return json.loads((_folder(project) / "studio.json").read_text())
    except (OSError, ValueError):
        raise HTTPException(404, "OpenFilm 프로젝트가 아직 열리지 않았습니다.") from None


def _stage(studio, item, state, draft):
    folder = _folder(item)
    project_path = openfilm.edit_folder(item)
    if not (project_path / "film.html").is_file():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder) as work:
            exported = Path(work) / "project"
            if draft is None:
                openfilm_import.movie(item.output / "final.mp4", exported, state.title_hint or item.root.name)
                subtitles = data.inside_file(item.root, item.output / "final.srt")
                if subtitles:
                    atomic_text(folder / "source.srt", subtitles.read_text(encoding="utf-8-sig", errors="replace"))
            elif saved := concat_footage.current(item):
                root = concat_footage.directory(item) / saved["version"]
                openfilm_import.convert(root, exported, state.title_hint or item.root.name)
            else:
                package = Path(work) / "project.zip"
                timeline.export_openfilm(item, state, draft, package)
                with ZipFile(package) as bundle:
                    bundle.extractall(exported)
            exported.replace(project_path)
            if draft and not concat_footage.current(item):
                atomic_text(folder / "framing-version", footage.FRAME_VERSION)
    elif draft and not concat_footage.current(item):
        openfilm_import.upgrade_footage(project_path, item, state)
    native = studio.register(project_path)
    version = timeline.revision(draft) if draft is not None else openfilm.movie_stamp(item)
    if (folder / "studio.json").is_file():
        version = _config(item)["sourceRevision"]
    atomic_text(folder / "studio.json", json_text({"native": native, "sourceRevision": version,
        "short": openfilm.is_short(state)}))
    return native


def _allowed_api(native: str, path: str, method: str) -> bool:
    if method == "GET" and path in {"health", "plugins", "prefs", "version", "fonts"}:
        return True
    base = f"projects/{native}"
    if path == base:
        return method == "GET"
    if path.startswith(base + "/"):
        tail = path[len(base) + 1:]
        return ((method == "GET" and tail in {"files", "files/made", "files/missing", "media", "history", "fonts"})
                or (method == "POST" and tail in {"opened", "proxies"}))
    film = f"plugins/film/{base}/"
    if not path.startswith(film):
        return False
    tail = path[len(film):]
    if method == "GET":
        return tail in {"captions", "caption-tracks/file", "covers", "exports", "markers", "preview-cache",
                        "settings", "timelines"}
    return (method == "POST" and tail in {"edit", "preview-cache"}) or (method == "PUT" and tail == "caption-tracks/file")


def _rewrite(payload, studio, base_url):
    if isinstance(payload, list):
        return [_rewrite(x, studio, base_url) for x in payload]
    if isinstance(payload, dict):
        return {k: _rewrite(v, studio, base_url) for k, v in payload.items() if k != "path" or not (isinstance(v, str) and v.startswith("/"))}
    if isinstance(payload, str):
        match = re.match(r"http://(?:127\.0\.0\.1|localhost):(\d+)(/.*)", payload)
        if match:
            for key in ("pages", "plugins"):
                if int(match[1]) == studio.ports[key]:
                    return f"{base_url}/{key}{match[2]}"
    return payload


def _origin(request):
    protocol = "https" if request.headers.get("x-forwarded-proto") == "https" else request.url.scheme
    return f"{protocol}://{request.url.netloc}"


def install(app, project, base_home, active, jobs):
    studio = Studio(base_home, active, jobs)
    api = "/api/projects/{id}/film/timeline/openfilm-studio"
    surface = "/openfilm/{id}"

    @app.post(api)
    def launch(id: str):
        item, state = active(id)
        ranking = timeline.brief_ranking(state) and not concat_footage.current(item)
        if ranking and not data.inside_file(item.root, item.output / "final.mp4"):
            return {"editor": "ranking"}
        native = _config(studio.open_project(id))["native"]
        source = "movie" if openfilm.is_movie(item) else "concat" if concat_footage.current(item) else "timeline"
        return {"url": f"/projects/{native}/openfilm-studio/{id}", "source": source, "ranking": ranking}

    @app.post(api + "/render", status_code=202)
    def render(id: str):
        return studio.render_project(id)

    @app.post(api + "/assistant", status_code=202)
    def suggest(id: str, prompt: EditPrompt):
        item, _ = active(id)
        request = prompt.request.strip()
        if len(request) < 2:
            raise HTTPException(422, "편집 지시를 입력해 주세요.")
        with item.locked():
            active(id)
            _config(item)
            revision = openfilm.revision(openfilm.edit_folder(item))
            folder = openfilm_assistant.directory(item)
            item.mkdir(folder)
            token = uuid4().hex
            payload = folder / f"{token}.input.json"
            atomic_text(payload, json_text({"agent": prompt.agent, "request": request,
                                            "selection": prompt.selection, "revision": revision}))
            try:
                job = jobs.start(f"openfilm-ai:{id}", ["film", "openfilm-suggest", str(item.root), token])
            except BaseException:
                payload.unlink(missing_ok=True)
                raise
        return {"job": job["id"], "proposal": token}

    def read_proposal(item, token):
        folder = openfilm_assistant.directory(item)
        path = data.inside_file(folder, folder / f"{token}.json")
        if path is None:
            raise HTTPException(404, "편집안을 찾을 수 없습니다.")
        return json.loads(path.read_text())

    @app.get(api + "/assistant/{token}")
    def proposal(id: str, token: openfilm_assistant.Token):
        value = read_proposal(project(id), token)
        return {key: value[key] for key in ("summary", "applicable", "saved", "tools") if key in value}

    @app.post(api + "/assistant/{token}/undo")
    def undo_mcp(id: str, token: openfilm_assistant.Token):
        item, _ = active(id)
        with item.locked():
            active(id)
            value = read_proposal(item, token)
            folder = openfilm.edit_folder(item)
            if not value.get("saved") or value["revision"] != openfilm.revision(folder):
                raise HTTPException(409, "그 뒤에 타임라인이 바뀌었습니다. 이 편집을 되돌릴 수 없습니다.")
            backup = openfilm_assistant.directory(item) / f"{token}.before.json"
            openfilm_mcp.restore(folder, json.loads(backup.read_text()))
            return {"undone": True}

    @app.post(api + "/assistant/{token}/apply")
    def apply_proposal(id: str, token: openfilm_assistant.Token):
        item, _ = active(id)
        with item.locked():
            active(id)
            value = read_proposal(item, token)
            folder = openfilm.edit_folder(item)
            if value["revision"] != openfilm.revision(folder):
                raise HTTPException(409, "타임라인이 바뀌었습니다. 최신 편집본에서 다시 요청해 주세요.")
            if not value["applicable"]:
                raise HTTPException(422, "적용할 변경 사항이 없습니다.")
            ops = value["ops"]
            body = json.dumps({"base": value["base"], "ops": ops}).encode()
            if ops:
                _check_ops(body)
            captions = folder / "captions.vtt"
            previous = captions.read_text() if value["captions"] is not None else None
            if previous is not None:
                atomic_text(captions, value["captions"])
            try:
                if ops:
                    native = _config(item)["native"]
                    status, _, _ = studio.request("origin", f"/api/plugins/film/projects/{native}/edit", "POST", body,
                                                  {"content-type": "application/json"})
                    if status != 200:
                        raise HTTPException(409 if status == 409 else 422,
                                            "OpenFilm에서 편집안을 적용할 수 없습니다. 구간이나 잠금 상태를 확인해 주세요.")
            except BaseException:
                if previous is not None:
                    atomic_text(captions, previous)
                raise
            return {"summary": value["summary"]}

    @app.get("/projects/{native}/openfilm-studio/{id}", include_in_schema=False)
    def embed(native: str, id: str):
        item = project(id)
        if _config(item)["native"] != native:
            raise HTTPException(404)
        studio.projects[native] = id
        nonce = token_urlsafe(24)
        source = (studio.distribution() / "studio/ui/dist/index.html").read_text()
        source = source.replace('<html lang="en">', '<html lang="ko">').replace("/assets/", "/openfilm-assets/ko1/")
        src = f'<script src="/openfilm/{escape(id)}/bridge.js" data-assistant="1"></script>'
        source = source.replace("<head>", f"<head>{src}", 1).replace("<script>", f'<script nonce="{nonce}">')
        source = source.replace('<script type="importmap">', f'<script type="importmap" nonce="{nonce}">')
        return HTMLResponse(source, headers={"Cache-Control": "no-store", "Content-Security-Policy": (
            f"default-src 'self'; frame-ancestors 'self'; script-src 'self' 'nonce-{nonce}' blob:; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "font-src 'self' data:; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'")})

    @app.get(surface + "/bridge.js", include_in_schema=False)
    def bootstrap(id: str):
        _config(project(id))
        return FileResponse(STUDIO_TOOLS / "openfilm-bridge.js", media_type="text/javascript")

    @app.get(surface + "/assistant", include_in_schema=False)
    def assistant(id: str):
        _config(project(id))
        from dashboard.server import STATIC

        return FileResponse(STATIC / "openfilm-assistant.html", media_type="text/html",
                            headers={"Cache-Control": "no-cache", "Content-Security-Policy":
                                     "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                     "img-src 'self' data:; frame-ancestors 'self'; object-src 'none'; base-uri 'none'"})

    @app.get("/assets/{name}", include_in_schema=False)
    @app.get("/openfilm-assets/ko1/{name}", include_in_schema=False)
    def bundle(name: str):
        if not ASSET_NAME.fullmatch(name):
            raise HTTPException(404)
        package = studio.distribution()
        root = package / "studio/ui/dist/assets"
        locale = package.parent / ".speedcut-openfilm-ko"
        path = data.inside_file(locale, locale / name) or data.inside_file(root, root / name)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    @app.get(surface + "/plugin-ui/{plugin}/ui.js", include_in_schema=False)
    def plugin_module(id: str, plugin: str):
        _config(project(id))
        if plugin not in STUDIO_PLUGINS:
            raise HTTPException(404)
        root = studio.distribution() / "plugins" / plugin
        path = data.inside_file(root, root / "ui.js")
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type="text/javascript", headers={"Cache-Control": "private, no-cache"})

    @app.api_route(surface + "/api/{path:path}", methods=["GET", "POST", "PATCH", "PUT"], include_in_schema=False)
    async def studio_api(id: str, path: str, request: Request):
        item = project(id)
        config = _config(item)
        native = config["native"]
        if request.method == "GET" and path in EMPTY_LISTS:
            return {key: [] for key in EMPTY_LISTS[path]}
        # Studio refreshes the global library after an MCP edit. Keep this embed
        # project-only, including on refresh, without exposing other users' files.
        if request.method == "GET" and path == "saved/shelf":
            return {"tags": [], "collections": [], "total": {"files": 0, "bytes": 0}}
        if request.method == "GET" and path == "saved/files" and request.query_params.get("at", "") in ("", "saved"):
            return {"at": "saved", "files": [], "folders": [], "made": [], "pages": [], "links": {},
                    "missing": False, "scanned": ["saved"], "catalog": {"items": {}}, "folder": ""}
        if request.method == "GET" and path == "community/service":
            return {"state": None}
        if request.method == "PATCH" and path == "prefs":
            return {}
        if request.method == "POST" and (path == "get/pending" or path == f"plugins/film/projects/{native}/caption-tracks/sync"):
            return {}
        color_read = path == f"projects/{native}/page" and request.method == "GET"
        if color_read:
            look = request.query_params.get("path", "")
            if not LOOK_FILE.fullmatch(look):
                raise HTTPException(404)
            folder = openfilm.edit_folder(item)
            if data.inside_file(folder, folder / look) is None:
                return Response(status_code=204, headers={"Cache-Control": "no-store"})
        elif not _allowed_api(native, path, request.method):
            raise HTTPException(404, "이 편집 화면에서 사용할 수 없는 기능입니다.")
        if path == f"projects/{native}/media":
            media_path = request.query_params.get("path", "")
            if not PREVIEW_FILE.fullmatch(media_path):
                raise HTTPException(404)
        body = None
        if request.method in {"POST", "PUT"}:
            body = bytearray()
            async for part in request.stream():
                if len(body) + len(part) > 1 << 20:
                    raise HTTPException(413)
                body.extend(part)
            body = bytes(body)
        if request.method == "POST" and path.endswith("/edit"):
            _check_ops(body)
        if request.method == "PUT":
            try:
                value = json.loads(body)
            except ValueError:
                raise HTTPException(422, "자막 형식을 확인해 주세요.") from None
            if not isinstance(value, dict):
                raise HTTPException(422, "자막 형식을 확인해 주세요.")
            text = value.get("text", "")
            if value.get("src") != "captions.vtt" or not isinstance(text, str) or re.search(r"url\s*\(|@import", text, re.I):
                raise HTTPException(422, "이 프로젝트의 자막 파일만 편집할 수 있습니다.")

        def forward():
            query = "?" + request.url.query if request.url.query else ""
            return studio.request("origin", "/api/" + path + query, request.method, body,
                                  {"content-type": "application/json"})

        def edit():
            active(id)
            with item.locked():
                active(id)
                return forward()

        mutating = request.method == "PUT" or request.method == "POST" and path.endswith("/edit")
        status, headers, payload = await run_in_threadpool(edit if mutating else forward)
        mime = headers.get("content-type", "").split(";", 1)[0]
        if mime == "application/json":
            value = json.loads(payload)
            base_url = f"{_origin(request)}/openfilm/{id}"
            headers = {}
            if path == "plugins" and status == 200:
                value["plugins"] = [plugin for plugin in value["plugins"] if plugin["id"] in STUDIO_PLUGINS]
                for plugin in value["plugins"]:
                    if plugin.get("element"):
                        plugin["element"] = f"{base_url}/plugin-ui/{plugin['id']}/ui.js"
                value["start"] = "cut"
                headers["Cache-Control"] = "no-store"
            if path in {f"projects/{native}", f"projects/{native}/opened"} and status == 200:
                value["project"]["name"] = data.load_state(item).title_hint or id
            if status >= 400 and isinstance(value, dict) and "error" in value and not re.search(r"[가-힣]", str(value["error"])):
                value["error"] = "이 편집 명령을 적용할 수 없습니다."
            # Page and plugin addresses must stay on the authenticated dashboard origin.
            return JSONResponse(_rewrite(value, studio, base_url), status_code=status, headers=headers)
        return Response(payload, status_code=status, media_type=mime or "application/octet-stream")

    @app.get("/api/projects/{native}/media", include_in_schema=False)
    def poster(native: str, request: Request):
        id = studio.projects.get(native)
        if id is None or _config(project(id))["native"] != native:
            raise HTTPException(404)
        path = request.query_params.get("path")
        if not path or not PREVIEW_FILE.fullmatch(path):
            raise HTTPException(404)
        status, headers, body = studio.request("origin", f"/api/projects/{native}/media?{request.url.query}")
        return Response(body, status_code=status, media_type=headers.get("content-type"))

    @app.get(surface + "/events", include_in_schema=False)
    def studio_events(id: str, channel: str):
        item = project(id)
        native = _config(item)["native"]
        if channel not in {"events", f"projects/{native}/events"}:
            raise HTTPException(404)
        title = data.load_state(item).title_hint or id
        conn, answer = studio.connect("relay", f"/api/{channel}", headers={"x-speedcut-title": quote(title)})
        if answer.status != 200:
            conn.close()
            raise HTTPException(502)

        def events():
            try:
                while line := answer.readline():
                    yield line
            finally:
                conn.close()

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get(surface + "/{target}/{group}/{token}/{name:path}", include_in_schema=False)
    def media(id: str, target: str, group: str, token: str, name: str, request: Request):
        item = project(id)
        native = _config(item)["native"]
        if not PROJECT_ID.fullmatch(token):
            raise HTTPException(404)
        if target == "pages" and group == "p" and (PREVIEW_FILE.fullmatch(name) or PLAYER_FILE.fullmatch(name)):
            status, _, raw = studio.request("origin", f"/api/projects/{native}")
            if status != 200 or urlsplit(json.loads(raw)["folder"]).path != f"/p/{token}/":
                raise HTTPException(404)
        elif not (target == "plugins" and group == "s" and re.fullmatch(r"[\w./-]+\.m?js", name)
                  and ".." not in name.split("/")):
            raise HTTPException(404)
        remote = f"/{group}/{token}/{name}"
        if request.url.query:
            remote += "?" + request.url.query
        conn, answer = studio.connect(target, remote, headers={"Range": request.headers["range"]} if "range" in request.headers else None)
        response_headers = {key: val for key, val in answer.getheaders() if key.lower() in {
            "content-type", "content-range", "content-length", "accept-ranges", "etag"}}
        if target == "pages" and name == "film.html":
            # Only the official player and generated film project can run here. This bridge has no HTML or plugin upload.
            response_headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'self'; script-src 'self' 'unsafe-inline' blob:; "
                "style-src 'self' 'unsafe-inline'; media-src 'self' blob:; worker-src 'self' blob:; "
                "img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; form-action 'none'")
            try:
                page = answer.read().decode()
            finally:
                conn.close()
            previous = f"http://127.0.0.1:{studio.ports['origin']}"
            page = page.replace(json.dumps(previous), json.dumps(_origin(request)))
            page = page.replace("parent.location.origin === location.origin",
                                "parent.location.origin === location.origin && !parent.location.pathname.includes('/openfilm-studio/')")
            return HTMLResponse(page, status_code=answer.status,
                                headers={"Content-Security-Policy": response_headers["Content-Security-Policy"]})
        def chunks():
            try:
                while chunk := answer.read(64 * 1024):
                    yield chunk
            finally:
                conn.close()
        return StreamingResponse(chunks(), status_code=answer.status, headers=response_headers)

    return studio
