"""Render a saved OpenFilm Studio edit as a SpeedCut deliverable."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from speedcut.film import concat_footage, timeline
from speedcut.media import probe
from speedcut.project import ENGINE, Project, ProjectError, atomic_text, data_hash, file_hash, json_text

CODE_ROOT = ENGINE


def distribution() -> Path:
    path = Path(os.environ.get("SPEEDCUT_OPENFILM_PACKAGE") or CODE_ROOT / "dashboard/node_modules/openfilm").resolve()
    if not (path / "studio/ui/dist/index.html").is_file():
        raise ProjectError("OpenFilm Studio 실행 파일을 찾을 수 없습니다.")
    return path


def movie_stamp(project: Project) -> str:
    stat = (project.output / "final.mp4").stat()
    return data_hash([stat.st_size, stat.st_mtime_ns, stat.st_ino])


def movie_index(project: Project) -> Path:
    return timeline.directory(project) / "openfilm" / "movie.json"


def select_movie(project: Project):
    """Keep editing the source snapshot after a render. A new external export gets a fresh workspace."""
    index = movie_index(project)
    stamp = movie_stamp(project)
    if index.is_file() and timeline.read(index)["latest"] == stamp:
        return
    project.mkdir(index.parent)
    atomic_text(index, json_text({"source": stamp, "latest": stamp}))


def is_movie(project: Project) -> bool:
    return edit_folder(project).parent.name.startswith("movie-")


def is_short(state) -> bool:
    brief = (getattr(state, "model_extra", None) or {}).get("film_brief") or {}
    return getattr(state, "mode", None) == "shorts" or brief.get("presentation") == "footage"


def short_limit(folder: Path) -> bool:
    config = folder.parent / "studio.json"
    return not config.is_file() or timeline.read(config).get("short", True)


def edit_folder(project: Project) -> Path:
    folder = timeline.directory(project) / "openfilm"
    if movie_index(project).is_file():
        stamp = timeline.read(movie_index(project))["source"]
        if not re.fullmatch("[0-9a-f]{64}", stamp):
            raise ProjectError("완성 영상 편집 정보를 확인해 주세요.")
        folder = folder / f"movie-{stamp}"
    elif saved := concat_footage.current(project):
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


def movie_subtitles(folder: Path, details: dict) -> str | None:
    """Retime the upload sidecar from the original, never burn it over the finished picture."""
    from speedcut.film.openfilm_assistant import Cue, read_captions
    from speedcut.subs import timecode

    path = folder.parent / "source.srt"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    cues = [row for row in read_captions(re.sub(r"(?<=\d{2}:\d{2}:\d{2}),(?=\d{3})", ".", text))
            if isinstance(row, Cue)]
    if not cues:
        return None
    mapped = []
    source_duration = float(probe(folder / "assets" / "finished.mp4")["format"]["duration"])
    for shot in details["shots"]:
        if shot["asset"] != "finished":
            continue
        start, end = shot["source_start"], shot["source_end"] or source_duration
        for cue in cues:
            left, right = max(start, cue.start), min(end, cue.end)
            if right <= left:
                continue
            a, b = (end - right, end - left) if shot["reverse"] else (left - start, right - start)
            mapped.append((shot["at"] + a / shot["speed"], shot["at"] + b / shot["speed"], cue.text))
    return "\n".join(f"{i}\n{timecode(a)} --> {timecode(b)}\n{line}\n"
                     for i, (a, b, line) in enumerate(sorted(mapped), 1))


def render(project: Project, expected: str, *, log):
    source = edit_folder(project)
    movie = timeline.read(movie_index(project)) if is_movie(project) else None
    if movie and movie_stamp(project) != movie["latest"]:
        raise ProjectError("완성 영상이 바뀌었습니다. OpenFilm을 다시 열어 주세요.")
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
                   str(snapshot), str(target), str(result), "short" if short_limit(source) else "long"]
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
        subtitles = movie_subtitles(source, details) if movie else None
        require_revision(source, expected)
        if movie and movie_stamp(project) != movie["latest"]:
            raise ProjectError("렌더 도중 완성 영상이 바뀌었습니다. OpenFilm을 다시 열어 주세요.")
        timeline.replace_video(project, target)
        if movie:
            movie["latest"] = movie_stamp(project)
            atomic_text(movie_index(project), json_text(movie))
            if subtitles is not None:
                path = project.output / "final.srt"
                if subtitles:
                    atomic_text(path, subtitles)
                else:
                    path.unlink(missing_ok=True)
        return details
