"""Render a saved OpenFilm Studio edit as a SpeedCut deliverable."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from speedcut.film import concat_footage, timeline
from speedcut.media import probe
from speedcut.project import ENGINE, Project, ProjectError, data_hash, file_hash

CODE_ROOT = ENGINE


def distribution() -> Path:
    path = Path(os.environ.get("SPEEDCUT_OPENFILM_PACKAGE") or CODE_ROOT / "dashboard/node_modules/openfilm").resolve()
    if not (path / "studio/ui/dist/index.html").is_file():
        raise ProjectError("OpenFilm Studio 실행 파일을 찾을 수 없습니다.")
    return path


def edit_folder(project: Project) -> Path:
    folder = timeline.directory(project) / "openfilm"
    if saved := concat_footage.current(project):
        folder = folder / saved["version"]
    return folder / "project"


def revision(folder: Path) -> str:
    if not (folder / "film.html").is_file():
        raise ProjectError("OpenFilm Studio에서 프로젝트를 먼저 열어 주세요.")
    captions = folder / "captions.vtt"
    return data_hash([file_hash(folder / "film.html"), file_hash(captions) if captions.is_file() else None])


def require_revision(
    folder: Path, expected: str, *, message: str = "편집 내용이 바뀌었습니다. 화면을 다시 열고 렌더해 주세요.",
):
    if revision(folder) != expected:
        raise ProjectError(message)


def render(project: Project, expected: str, *, log):
    source = edit_folder(project)
    project.mkdir(project.output)
    with TemporaryDirectory(prefix="openfilm-render-", dir=project.output) as path:
        work = Path(path)
        snapshot = work / "project"
        require_revision(source, expected)
        snapshot.mkdir()
        shutil.copyfile(source / "film.html", snapshot / "film.html")
        if (source / "captions.vtt").is_file():
            shutil.copyfile(source / "captions.vtt", snapshot / "captions.vtt")
        shutil.copytree(source / "assets", snapshot / "assets")
        require_revision(snapshot, expected)
        target, result = work / "final.mp4", work / "render.json"
        env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "TZ") if key in os.environ}
        env.update(OPENFILM_HOME=str(work / "studio"), OPENFILM_NO_BROWSER="1")
        command = ["node", str(CODE_ROOT / "dashboard/tools/openfilm-render.mjs"), str(distribution()),
                   str(snapshot), str(target), str(result)]
        log("OpenFilm Studio에 저장된 편집본을 렌더합니다.")
        log_file = work / "render.log"
        with log_file.open("wb") as output:
            try:
                subprocess.run(command, env=env, stdout=output, stderr=subprocess.STDOUT, check=True, timeout=5400)
            except (OSError, subprocess.SubprocessError) as exc:
                tail = log_file.read_text(errors="replace").splitlines()[-14:]
                for line in tail:
                    log(line)
                raise ProjectError("OpenFilm 렌더에 실패했습니다. 작업 기록을 확인해 주세요.") from exc
        streams = probe(target)["streams"]
        if not any(stream.get("codec_type") == "video" for stream in streams):
            raise ProjectError("OpenFilm 결과에 영상이 없습니다.")
        details = json.loads(result.read_text())
        timeline.replace_video(project, target)
        return details
