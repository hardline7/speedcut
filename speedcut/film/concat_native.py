"""Assemble and render a layered Concat project on the editing PC."""

from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
from time import monotonic, sleep
from uuid import uuid4

from speedcut.film.concat_edit import Mcp, PROJECT_ID, Mode
from speedcut.project import ProjectError, atomic_text, json_text

KIND = "concat-native"
FONT = "NanumBarunGothic"
FONTS = {
    FONT: ("NanumBarunGothic.ttf", "NanumBarunGothic-OFL.txt"),
    "BlackHanSans": ("BlackHanSans-Regular.ttf", "BlackHanSans-OFL.txt"),
    "Pretendard": ("Pretendard-SemiBold.otf", "OFL.txt"),
}


def relink_snapshot(snapshot: Path, destination: str) -> None:
    document = snapshot / "project.concat"
    value = json.loads(document.read_text(encoding="utf-8"))
    windows = PureWindowsPath(destination)
    folder = windows if windows.drive else PurePosixPath(destination)
    for row in (*value["media"].values(), *value.get("fonts", [])):
        relative = PurePosixPath(row["path"])
        if relative.parent == PurePosixPath("assets") and (snapshot / relative).is_file():
            row["path"] = str(folder.joinpath(*relative.parts))
    atomic_text(document, json_text(value))


def _snapshot(native: Path, target: Path) -> None:
    """Keep the native document and collect its media under relative paths."""
    target.mkdir()
    files = target / "assets"
    files.mkdir()
    shutil.copyfile(native / "concat.json", target / "concat.json")
    doc = json.loads((native / "project.concat").read_text(encoding="utf-8"))
    for index, item in enumerate(doc["media"].values(), 1):
        raw = Path(item["path"])
        source = (native / raw).resolve()
        if not source.is_relative_to(Path.home().resolve()) and not source.is_relative_to(native.resolve()):
            raise ProjectError("프로젝트 버전에 저장할 미디어는 PC의 사용자 폴더에 있어야 합니다.")
        if not source.is_file():
            raise ProjectError(f"Concat 미디어 누락 · {source.name}")
        filename = f"{index:03}{source.suffix.lower()}"
        shutil.copyfile(source, files / filename)
        item["path"] = f"assets/{filename}"
    for item in doc.get("fonts", []):
        source = (native / item["path"]).resolve()
        if not source.is_file() or not source.is_relative_to(native.resolve()):
            raise ProjectError("Concat에 추가한 글꼴을 프로젝트 폴더에 넣어 주세요.")
        name = "font-" + source.name.removeprefix("font-")
        shutil.copyfile(source, files / name)
        item["path"] = f"assets/{name}"
    atomic_text(target / "project.concat", json_text(doc))


def _make(mcp, native, assets, manifest):
    path = str(native)
    summary = mcp.call("project_create", location=str(native.parent), name=native.name, video=manifest["video"])
    shutil.copytree(assets, native / "assets")
    for family, (filename, _) in FONTS.items():
        font = native / "assets" / filename
        if font.is_file():
            mcp.call("edit_apply", path=path, command={"op": "addFont", "family": family, "path": str(font)})
    if background := manifest.get("background"):
        mcp.call("timeline_background", path=path, timelineId=summary["timeline"]["id"],
                 background={"kind": "color", "color": background})
    lanes = [row["id"] for row in summary["timeline"]["tracks"]]
    picture, original, narration, music = lanes
    tracks = {"video": picture, "source": original, "narration": narration, "music": music}
    staging = mcp.call("track_add", path=path, bottom=True)["createdId"]
    placed = {}
    for row in manifest["media"]:
        kind = row["kind"]
        if kind not in tracks:
            tracks[kind] = mcp.call("track_add", path=path, bottom=kind == "effects")["createdId"]
        track = tracks[kind]
        asset = native / "assets" / Path(row["file"]).name
        imported = mcp.call("media_import", path=path, file=str(asset))
        media_id = imported.get("createdId") or next(item["id"] for item in imported["media"] if Path(item["path"]) == asset)
        added = mcp.call("clip_add", path=path, mediaId=media_id, trackId=staging, start=0)
        clip = next(item for item in added["timeline"]["clips"] if item["id"] == added["createdId"])
        clip_id = clip["id"]
        end_delta = row["out"] - clip["duration"]
        if end_delta < -.005 or (row.get("still") and end_delta > .005):
            mcp.call("clip_trim", path=path, clipId=clip_id, edge="end", delta=end_delta)
        if row["in"] > .005:
            mcp.call("clip_trim", path=path, clipId=clip_id, edge="start", delta=row["in"])
        mcp.call("clips_move", path=path, moves=[{"clipId": clip_id, "trackId": track, "start": row["at"]}])
        patch = {"volume": row["gain"]}
        if kind in {"video", "broll"}:
            patch["crop"] = row["crop"]
        mcp.call("clip_update", path=path, clipId=clip_id, patch=patch)
        if kind in {"video", "broll"}:
            mcp.call("clip_transform", path=path, clipId=clip_id, scale=row["scale"], offsetY=row["offset_y"])
        placed[track] = kind
    mcp.call("edit_apply", path=path, command={"op": "removeTrack", "trackId": staging})
    duration = manifest["duration"]
    overlays = manifest.get("overlays")
    if overlays is None:
        overlays = ([{"text": manifest["title"], "start": 0, "end": duration, "y": -.37,
                      "size": .047, "role": "title"}] if manifest["title"] else [])
    if channel := manifest.get("channel"):
        overlays = [*overlays, {"text": channel, "start": 0, "end": duration, "y": .4,
                                "size": .024, "role": "channel"}]
    for row in overlays:
        track = mcp.call("track_add", path=path, bottom=False)["createdId"]
        made = mcp.call("title_add", path=path, trackId=track, start=row["start"], duration=row["end"] - row["start"],
                        offsetY=row["y"], style={"content": row["text"], "fontFamily": row.get("font", FONT),
                        "fontSize": row["size"], "fontWeight": row.get("weight", 700),
                        "maxWidth": row.get("max_width", 0),
                        "color": row.get("color", "#ffffff"), "align": row.get("align", "center"),
                        "strokeColor": row.get("stroke", "#11131a"), "strokeWidth": row.get("outline", .003)})
        if row.get("x"):
            mcp.call("clip_transform", path=path, clipId=made["createdId"], offsetX=row["x"])
        if row.get("highlight") and (start := row["text"].find(row["highlight"])) >= 0:
            mcp.call("title_style_words", path=path, clipId=made["createdId"], start=start,
                     end=start + len(row["highlight"]), patch={"color": row["highlight_color"]})
        placed[track] = row["role"]
    if manifest["captions"]:
        caption_track = mcp.call("captions_add", path=path, captions=manifest["captions"], offsetY=manifest.get("caption_y", .295),
                                 style={"fontFamily": FONT, "fontSize": manifest.get("caption_size", .04), "color": "#ffffff",
                                        "maxWidth": .92,
                                        "strokeColor": "#161924", "strokeWidth": .004})["createdId"]
        placed[caption_track] = "captions"
    return placed


def prepare_snapshot(exe: str, source: Path, target: Path, destination: PureWindowsPath) -> None:
    """Assemble a project on the server for a worker that can open an existing project."""
    request = json.loads((source / "native.json").read_text(encoding="utf-8"))
    native = source / "assembled"
    path = str(native)
    with Mcp(exe, source) as mcp:
        roles = _make(mcp, native, source / "assets", request["composition"])
        mcp.call("project_save", path=path)
        mcp.call("project_close", path=path, save=False)
    snapshot = target / "project"
    _snapshot(native, snapshot)
    relink_snapshot(snapshot, str(destination))
    atomic_text(target / "roles.json", json_text(roles))
    atomic_text(target / "native.json", json_text({"base": request["base"]}))


def render_job(exe: str, root: Path, project: str, inbox: Path, output: Path, mode: Mode, *, log, cancelled):
    if not PROJECT_ID.fullmatch(project):
        raise ProjectError("Concat 프로젝트 ID가 잘못됐습니다.")
    root.mkdir(parents=True, exist_ok=True)
    base = root / f"SpeedCut-{project}"
    base.mkdir(exist_ok=True)
    if base.resolve().parent != root.resolve():
        raise ProjectError("Concat 프로젝트가 저장 폴더 밖에 있습니다.")
    request = json.loads((inbox / "native.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"[a-f0-9]{64}", request["base"]):
        raise ProjectError("Concat 원본 버전이 잘못됐습니다.")
    # Initial composition and user edits have separate, durable native revisions.
    native = base / ("타임라인-" + request["base"][:16])
    roles_file = native / "speedcut.json"
    initial = "composition" in request
    if native.is_symlink():
        raise ProjectError("Concat 프로젝트 폴더를 확인해 주세요.")
    if initial and not roles_file.is_file():
        if native.exists():
            native.rename(base / f".incomplete-{uuid4().hex}")
    elif not (native / "project.concat").is_file():
        shutil.copytree(inbox / "project", native, dirs_exist_ok=True)
        shutil.copyfile(inbox / "roles.json", roles_file)
        relink_snapshot(native, str(native))
    path = str(native)
    output.mkdir()
    rendered = output / "final.mp4"
    with Mcp(exe, base, mode=mode) as mcp:
        opened = False
        try:
            if initial and not roles_file.is_file():
                roles = _make(mcp, native, inbox / "assets", request["composition"])
                opened = True
                mcp.call("project_save", path=path)
                atomic_text(roles_file, json_text(roles))
            else:
                mcp.call("project_open", path=path)
                opened = True
                roles = json.loads(roles_file.read_text(encoding="utf-8"))
            summary = mcp.call("timeline_read", path=path)
            if not any(row["kind"] == "video" for row in summary["timeline"]["clips"]):
                raise ProjectError("렌더할 영상 클립이 없습니다.")
            if cancelled():
                raise ProjectError("렌더가 취소됐습니다.")
            mcp.call("project_save", path=path)
            job = mcp.call("export_start", path=path, output=str(rendered), preset="veryfast")["job"]
            deadline = monotonic() + 900
            while True:
                info = mcp.call("export_status", job=job)
                if info["state"] == "done":
                    break
                if info["state"] != "running":
                    raise ProjectError(f"Concat 렌더 실패 · {info.get('error') or info['state']}")
                if cancelled() or monotonic() > deadline:
                    mcp.call("export_cancel", job=job)
                    raise ProjectError("Concat 렌더가 취소됐거나 제한 시간을 넘었습니다.")
                sleep(1)
            _snapshot(native, output / "edit")
        finally:
            # A window-mode session owns a project lock until explicitly closed.
            if opened or (initial and not roles_file.is_file()):
                with suppress(ProjectError):
                    mcp.call("project_close", path=path, save=False)
    atomic_text(output / "roles.json", json_text(roles))
    atomic_text(output / "receipt.json", json_text({
        "path": path, "timeline": summary["timeline"], "base": request["base"],
        "document": sha256((output / "edit" / "project.concat").read_bytes()).hexdigest(),
    }))
    log("Concat 편집 프로젝트와 렌더 결과를 저장했습니다.")
