"""Share a frozen copy of one finished video by a revocable link."""

from hmac import compare_digest
from html import escape
from pathlib import Path
import re
from secrets import token_urlsafe
import shutil
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from dashboard import data
from speedcut.media import ffmpeg
from speedcut.project import Project, ProjectError, atomic_text, json_text

TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PUBLIC_PATH = re.compile(r"/share/[A-Za-z0-9][A-Za-z0-9_-]{0,95}/[A-Za-z0-9_-]{43}(?:/video|/cover\.jpg)?")
HEADERS = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow, noarchive"}
COVER_SIZE = (1200, 630)


def _directory(project):
    return project.work / "shared-video"


def current(project: Project) -> dict:
    path = _directory(project) / "link.json"
    record = data.json_file(project.root, path, {}) or {}
    if not isinstance(record, dict) or not TOKEN.fullmatch(str(record.get("token", ""))):
        return {}
    return record if data.inside_file(project.root, _directory(project) / f"{record['token']}.mp4") else {}


def info(project: Project) -> dict:
    record = current(project)
    return {"path": f"/share/{project.root.name}/{record['token']}" if record else None}


def _compose_cover(source: Path, destination: Path) -> None:
    with Image.open(source) as image:
        poster = ImageOps.exif_transpose(image).convert("RGB")
    fitted = ImageOps.contain(poster, COVER_SIZE, Image.Resampling.LANCZOS)
    # Keep the whole title visible on vertical posters in a landscape card.
    background = ImageOps.fit(poster, (240, 126), Image.Resampling.LANCZOS)
    background = ImageEnhance.Brightness(background.filter(ImageFilter.GaussianBlur(12))).enhance(.3)
    output = background.resize(COVER_SIZE, Image.Resampling.BICUBIC)
    output.paste(fitted, ((COVER_SIZE[0] - fitted.width) // 2, (COVER_SIZE[1] - fitted.height) // 2))
    output.save(destination, format="JPEG", quality=88, optimize=True)


def _cover(project: Project, snapshot: Path, *, current_final: bool = False) -> Path | None:
    preview = snapshot.with_suffix(".jpg")
    if existing := data.inside_file(project.root, preview):
        return existing
    try:
        with TemporaryDirectory(prefix="share-cover-", dir=snapshot.parent) as tmp:
            result = Path(tmp) / "preview.jpg"
            poster = data.film_cover(project) if current_final else None
            if not poster:
                poster = Path(tmp) / "poster.jpg"
                for second in ("0.5", "0"):
                    ffmpeg("-ss", second, "-i", snapshot, "-an", "-vf", "scale=720:-2",
                           "-frames:v", 1, "-q:v", 3, poster)
                    if poster.is_file():
                        break
            _compose_cover(poster, result)
            result.replace(preview)
    except (OSError, ValueError, Image.DecompressionBombError, ProjectError):
        return None
    return preview


def set_enabled(project: Project, enabled: bool) -> dict:
    if not enabled:
        directory = _directory(project)
        if not directory.is_symlink() and not project.work.is_symlink():
            record = current(project)
            (directory / "link.json").unlink(missing_ok=True)
            if record:
                (directory / f"{record['token']}.mp4").unlink(missing_ok=True)
                (directory / f"{record['token']}.jpg").unlink(missing_ok=True)
        return {"path": None}
    # The render lock keeps the source stable while taking the copy, even if
    # another request begins to revise the project during the copy.
    with project.locked():
        existing = info(project)
        if existing["path"]:
            return existing
        state = data.load_state(project)
        finished = data.inside_file(project.root, project.output / "final.mp4")
        if state.status != "DONE" or state.mode != "film" or finished is None:
            raise HTTPException(409, "완성된 영상에만 공유 링크를 만들 수 있습니다.")

        from speedcut.film import youtube

        directory = _directory(project)
        project.mkdir(directory)
        title = youtube.share_title(project)
        token = token_urlsafe(32)
        snapshot = directory / f"{token}.mp4"
        with NamedTemporaryFile(dir=directory, delete=False) as file:
            temporary = Path(file.name)
        try:
            shutil.copyfile(finished, temporary)
            temporary.replace(snapshot)
            _cover(project, snapshot, current_final=True)
            atomic_text(directory / "link.json", json_text({
                "token": token, "title": title, "aspect": "16:9" if state.aspect_ratio == "16:9" else "9:16",
            }))
        except BaseException:
            snapshot.unlink(missing_ok=True)
            snapshot.with_suffix(".jpg").unlink(missing_ok=True)
            raise
        finally:
            temporary.unlink(missing_ok=True)
        return info(project)


def view(home: Path, project_id: str, token: str, *, asset: Literal["page", "video", "cover"] = "page",
         origin: str = ""):
    try:
        project = data.project_at(home, project_id)
        record = current(project)
        if not record or not TOKEN.fullmatch(token) or not compare_digest(token, record["token"]):
            raise HTTPException(404)
    except HTTPException:
        raise HTTPException(404, "공유 영상이 없거나 공유가 중지됐습니다.", headers=HEADERS) from None
    snapshot = _directory(project) / f"{token}.mp4"
    if asset == "video":
        return FileResponse(snapshot, media_type="video/mp4", headers=HEADERS)
    if asset == "cover":
        cover = _cover(project, snapshot)
        if cover is None:
            raise HTTPException(404, "공유 영상 썸네일이 없습니다.", headers=HEADERS)
        return FileResponse(cover, media_type="image/jpeg", headers=HEADERS)
    title = escape(str(record.get("title") or "SpeedCut 영상"))
    page_path = f"/share/{project.root.name}/{token}"
    absolute = escape(f"{origin}{page_path}")
    wide = record.get("aspect") == "16:9"
    return HTMLResponse(f"""<!doctype html>
<html lang="ko" prefix="og: https://ogp.me/ns#">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow,noarchive">
<title>{title} · SpeedCut</title>
<meta property="og:type" content="video.other">
<meta property="og:site_name" content="SpeedCut">
<meta property="og:title" content="{title}">
<meta property="og:url" content="{absolute}">
<meta property="og:image" content="{absolute}/cover.jpg">
<meta property="og:image:type" content="image/jpeg">
<meta property="og:image:width" content="{COVER_SIZE[0]}">
<meta property="og:image:height" content="{COVER_SIZE[1]}">
<meta property="og:image:alt" content="{title}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{absolute}/cover.jpg">
<style>
:root {{ color-scheme: dark; font-family: system-ui, sans-serif; background: #13151b; color: #f4f5f8; }}
body {{ margin: 0; display: grid; min-height: 100dvh; place-items: center; }}
main {{ box-sizing: border-box; width: min(100%, {820 if wide else 480}px); padding: 24px; }}
h1 {{ font-size: clamp(18px, 4vw, 26px); line-height: 1.35; overflow-wrap: anywhere; margin: 0 0 16px; }}
video {{ display: block; width: 100%; aspect-ratio: {"16 / 9" if wide else "9 / 16"}; max-height: 76dvh;
  background: #06070a; object-fit: contain; border-radius: 10px; }}
</style>
</head>
<body>
<main>
  <h1>{title}</h1>
  <video controls playsinline preload="metadata" src="{page_path}/video" aria-label="{title}"></video>
</main>
</body>
</html>""", headers=HEADERS)
