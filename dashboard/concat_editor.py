"""Send a finished SpeedCut video to the selected PC's native Concat editor."""

from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path, PureWindowsPath
import shutil
from tempfile import TemporaryDirectory
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from dashboard import data
from speedcut import auth, renderq
from speedcut.film import concat_footage, concat_sync
from speedcut.film.concat_edit import KIND, PROJECT_FOLDER, VERSION
from speedcut.project import ENGINE, ProjectError, data_hash

ROOT = ENGINE
WORKER_FILES = (
    "speedcut/__init__.py", "speedcut/agents.py", "speedcut/reasoning.py", "speedcut/ai_pc.py", "speedcut/db.py", "speedcut/filelock.py",
    "speedcut/project.py", "speedcut/renderq.py",
    "speedcut/film/__init__.py", "speedcut/film/concat_edit.py", "speedcut/film/worker.py",
    "speedcut/film/concat_native.py", "speedcut/film/concat_sync.py",
)


class EditRequest(BaseModel):
    worker: str = Field(min_length=1, max_length=120)
    agent: Literal["claude", "codex"] = "codex"
    request: str = Field(default="", max_length=2000)


class Result(BaseModel):
    path: str = Field(min_length=1, max_length=2000)
    summary: str = Field(min_length=1, max_length=240)
    duration: float = Field(gt=0, allow_inf_nan=False)


class Rerender(BaseModel):
    local_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    current_version: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    version: str = Field(pattern=r"^[a-f0-9]{32}$")
    worker: str = Field(min_length=1, max_length=120)


class OpenProject(BaseModel):
    version: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    worker: str = Field(min_length=1, max_length=120)


def windows_bundle() -> bytes:
    bundle = BytesIO()
    scripts = {
        "Start-Concat.cmd": "scripts/windows/start-concat-worker.cmd",
        "Install-Concat-Worker.ps1": "scripts/windows/install-concat-worker.ps1",
        "run_concat.py": "scripts/windows/run-concat-worker.py",
        "run_installed_concat.py": "scripts/windows/run-installed-concat.py",
    }
    digest = sha256()
    with ZipFile(bundle, "w", compression=ZIP_DEFLATED) as archive:
        for name, source in {**{name: name for name in WORKER_FILES}, **scripts}.items():
            content = (ROOT / source).read_bytes()
            digest.update(name.encode() + b"\0" + sha256(content).digest())
            archive.writestr(name, content)
        archive.writestr("bundle-version.txt", digest.hexdigest()[:16] + "\n")
    return bundle.getvalue()


def install(app, project, jobs, delivery):
    prefix = "/api/projects/{id}/concat"

    def video(item):
        return data.inside_file(item.root, item.output / "final.mp4")

    @app.get(prefix)
    def concat_status(id: str, response: Response):
        item = project(id)
        response.headers["Cache-Control"] = "private, no-store"
        state = data.load_state(item)
        return {"available": video(item) is not None, "workers": renderq.concat_workers(launchable=True),
                "jobs": renderq.concat_jobs(id), "layered": bool((state.model_extra.get("film_brief") or {}).get("concat_editable")),
                "current": concat_footage.current(item), "versions": concat_footage.versions(item)}

    @app.post(prefix, status_code=202)
    def concat_start(id: str, body: EditRequest):
        item = project(id)
        if concat_footage.current(item):
            raise HTTPException(409, "Concat 편집 프로젝트에서 저장한 뒤 새 버전으로 렌더해 주세요.")
        if body.worker not in {worker["name"] for worker in renderq.concat_workers()}:
            raise HTTPException(409, "선택한 PC의 Concat MCP가 연결되어 있지 않습니다.")
        if id in jobs.active or data.load_state(item).status == "RUNNING":
            raise HTTPException(409, "스피드컷의 제작 작업이 끝나면 Concat으로 보낼 수 있습니다.")
        source = video(item)
        if source is None:
            raise HTTPException(409, "완성 영상이 있어야 Concat에서 편집할 수 있습니다.")
        if source.stat().st_size > renderq.MAX_BYTES:
            raise HTTPException(413, "PC로 보낼 수 있는 영상은 4GB까지입니다.")
        with TemporaryDirectory(prefix="speedcut-concat-") as temp:
            folder = Path(temp)
            target = folder / "source.mp4"
            try:
                os.link(source, target)
            except OSError:
                shutil.copyfile(source, target)
            job_id, _ = renderq.submit(folder, KIND, body.agent, body.request.strip(), project=id,
                                       target_worker=body.worker)
        return {"id": job_id, "status": "queued", "worker": body.worker}

    @app.post(prefix + "/render", status_code=202)
    def concat_render(id: str, body: Rerender, request: Request):
        item = project(id)
        result = concat_footage.current(item)
        if not result or result["version"] != (body.current_version or body.version):
            raise HTTPException(409, "최신 Concat 편집 버전을 새로고침해 주세요.")
        extra = []
        if body.local_revision:
            if not request.state.user:
                raise HTTPException(403)
            editor = data_hash(request.state.user)
            root = concat_sync.folder(item, body.version, editor)
            saved = concat_sync.latest(root)
            if not saved or saved["revision"] != body.local_revision:
                raise HTTPException(409, "저장본이 바뀌었습니다. 동기화 시각을 확인한 뒤 다시 시도하세요.")
            selected = next((v for v in concat_footage.versions(item) if v["version"] == body.version), None)
            if not selected:
                raise HTTPException(404)
            extra = ["--editor", editor, "--local-revision", body.local_revision]
            if saved["received"] and delivery.supported(body.worker):
                extra.append("--cached")
        else:
            selected = concat_footage.editable_version(item, body.version)
        if selected["worker"] != body.worker:
            raise HTTPException(409, "편집 프로젝트를 저장한 PC에 연결해 주세요.")
        if body.worker not in {row["name"] for row in concat_footage.workers()}:
            raise HTTPException(409, "선택한 PC에서 새 Concat 워커를 실행해 주세요.")
        if data.load_state(item).status == "RUNNING":
            raise HTTPException(409, "현재 제작 작업이 끝난 뒤 새 버전을 렌더해 주세요.")
        return jobs.start(id, ["film", "concat-render", str(item.root), result["version"], body.worker,
                               "--source-version", body.version, *extra])

    @app.post(prefix + "/open", status_code=202)
    def concat_open(id: str, body: OpenProject):
        item = project(id)
        machine = next((row for row in renderq.concat_workers(launchable=True) if row["name"] == body.worker), None)
        if machine is None:
            raise HTTPException(409, "PC의 Concat 앱과 워커 연결을 확인해 주세요.")
        if not machine["open"]:
            raise HTTPException(409, "프로젝트 열기를 지원하는 Concat 워커가 필요합니다.")
        if id in jobs.active or data.load_state(item).status == "RUNNING":
            raise HTTPException(409, "제작이나 렌더가 끝나면 Concat에서 열 수 있습니다.")
        saved = (concat_footage.editable_version(item, body.version) if body.version
                 else concat_footage.current(item))
        if not saved:
            saved = next((row["result"] for row in renderq.concat_jobs(id)
                          if row["status"] == "done" and row["worker"] == body.worker and row["result"]), None)
        if not saved or saved.get("worker", body.worker) != body.worker:
            raise HTTPException(409, "이 PC에서 저장한 Concat 편집 프로젝트가 없습니다.")
        path = PureWindowsPath(saved["path"])
        if path.parent.name != f"SpeedCut-{id}" or not PROJECT_FOLDER.fullmatch(path.name):
            raise HTTPException(409, "저장된 Concat 프로젝트 위치를 확인해 주세요.")
        try:
            job_id = renderq.open_concat(id, body.worker, path.name)
        except ProjectError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"id": job_id, "status": "queued"}

    @app.get(prefix + "/open/{job_id}")
    def concat_open_status(id: str, job_id: str):
        project(id)
        if result := renderq.concat_open_status(id, job_id):
            return result
        raise HTTPException(404, "프로젝트 열기 요청을 찾을 수 없습니다.")

    @app.get(prefix + "/versions/{version}/{file}")
    def concat_version(id: str, version: str, file: Literal["final.mp4", "edit.zip"]):
        item = project(id)
        if len(version) != 32 or any(char not in "0123456789abcdef" for char in version):
            raise HTTPException(404)
        asset = data.inside_file(item.root, concat_footage.directory(item) / version / file)
        if not asset:
            raise HTTPException(404)
        return FileResponse(asset, media_type="video/mp4" if file == "final.mp4" else "application/zip",
                            filename=f"{id}-{version[:8]}.zip" if file == "edit.zip" else None)

    @app.post(prefix + "/{job_id}/cancel")
    def concat_cancel(id: str, job_id: str):
        project(id)
        if not renderq.enabled() or not renderq.cancel_concat(id, job_id):
            raise HTTPException(409, "PC가 작업을 받았거나 이미 종료했습니다.")
        return {"ok": True}

    @app.post("/api/worker/jobs/{job_id}/concat-result")
    def concat_result(job_id: str, body: Result, request: Request):
        worker = request.state.worker
        if not renderq.finish_concat(job_id, worker, body.model_dump()):
            raise HTTPException(409, "이 PC가 맡은 Concat 편집 작업을 찾을 수 없습니다.")
        auth.audit("worker.concat_saved", user=worker, detail={"job": job_id})
        return {"ok": True}

    @app.post("/api/worker/jobs/{job_id}/opened")
    def concat_opened(job_id: str, request: Request):
        worker = request.state.worker
        if not renderq.finish_concat_open(job_id, worker):
            raise HTTPException(409, "이 PC가 맡은 프로젝트 열기 요청이 없습니다.")
        auth.audit("worker.concat_opened", user=worker, detail={"job": job_id})
        return {"ok": True}

    @app.get("/api/concat-worker/windows")
    def concat_worker_download():
        return Response(windows_bundle(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="SpeedCut-Concat-Windows.zip"',
                                 "Cache-Control": "private, no-store"})
