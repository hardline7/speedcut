"""Import an archived SpeedCut Concat timeline into a separate OpenFilm workspace."""

from html import escape
from tempfile import TemporaryDirectory
from pathlib import Path
import math
import re
import shutil

from PIL import Image, ImageDraw, ImageFont

from speedcut.film import concat_native, footage, timeline
from speedcut.project import FONTS, ProjectError, atomic_text
from speedcut.media import VIDEO_CODEC, ffmpeg, probe
from speedcut.subs import timecode

TICKS = 705_600_000
LABELS = {"narration": "내레이션", "music": "BGM", "effects": "효과음", "title": "제목",
          "ending": "마무리", "video": "영상", "captions": "자막", "source": "원본 소리"}


def browser_copy(source: Path, target: Path) -> Path:
    """Produce a self-contained browser asset, baking camera orientation into the pixels."""
    with TemporaryDirectory(dir=target.parent) as tmp:
        output = Path(tmp) / "browser.mp4"
        ffmpeg("-protocol_whitelist", "file,pipe", "-format_whitelist", "mov", "-i", source,
               "-map", "0:V:0", "-map", "0:a:0?", "-map_metadata", "-1", "-map_chapters", "-1",
               "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1", *VIDEO_CODEC,
               "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart", output)
        output.replace(target)
    return target


def upgrade_footage(folder, project, state):
    """Retain saved cuts and user transforms. Only replace the old generated fit."""
    marker = folder.parent / "framing-version"
    if marker.exists():
        return
    film = folder / "film.html"
    html = film.read_text(encoding="utf-8")
    assets = folder / "assets"
    clips = timeline.assets(state)
    plan = project.work / "film_script.json"
    hook = timeline.read(plan).get("hook_title", []) if plan.is_file() else []
    found = project.work / "film_research.json"
    research = timeline.read(found) if found.is_file() else {}
    layout = ((research.get("edit_reference") or {}).get("analysis") or {}).get("layout") or {}
    window = footage.frame_window(layout, hook)
    old_window = footage.REFERENCE_WINDOWS.get(layout.get("window"), footage.REFERENCE_WINDOWS["standard"])
    framing = (state.model_extra.get("film_brief") or {}).get("framing", "center")
    replacements = {}

    def update(match):
        tag, file = match.group(), match[1]
        if file not in replacements:
            path = assets / file
            if path.is_symlink() or not path.is_file() or assets.is_symlink():
                return tag
            clip = clips.get(path.stem)
            style = None
            if clip:
                stream = next(s for s in probe(path)["streams"] if s["codec_type"] == "video")
                old = timeline.picture_box(clip, stream["width"], stream["height"], old_window)
                w, h = footage.display_size(stream)
                crop = footage.frame_crop(clip, w, h, window, framing)
                style = (timeline.picture_style(old), timeline.picture_style(timeline.picture_box(crop, w, h, window)))
            if path.suffix.lower() == ".mov":
                path = browser_copy(path, assets / f"{path.stem}-browser.mp4")
            replacements[file] = (path.name, style)
        name, style = replacements[file]
        if style:
            tag = tag.replace(*style)
        return tag.replace(f"assets/{file}", f"assets/{name}")

    changed = re.sub(r'<video\b[^>]*?\bsrc="assets/([\w.-]+\.(?:mov|mp4|webm))(?=[#"])[^>]*>', update, html, flags=re.I | re.ASCII)
    if changed != html:
        atomic_text(folder.parent / "before-framing.html", html)
        atomic_text(film, changed)
    captions = folder / "captions.vtt"
    if captions.is_file() and not captions.is_symlink():
        text = captions.read_text(encoding="utf-8")
        if text.startswith("WEBVTT\n\n") and "\nSTYLE\n" not in text and "line:82% position:50%" in text:
            atomic_text(folder.parent / "before-framing.vtt", text)
            text = text.replace("WEBVTT\n\n", f"WEBVTT\n\n{timeline.VTT_STYLE}\n\n", 1)
            atomic_text(captions, text.replace("line:82% position:50%\n", timeline.VTT_POSITION + "\n"))
    atomic_text(marker, footage.FRAME_VERSION)


def _title(target, title, picture, w, h):
    font_name = concat_native.FONTS.get(title.get("font_family"), concat_native.FONTS["NanumBarunGothic"])[0]
    size = max(1, min(h, round(h * title.get("font_size", .04))))
    font = ImageFont.truetype(str(FONTS / font_name), size)
    text = title["content"]
    limit = w * title.get("max_width", .95)
    length = max((font.getlength(line) for line in text.splitlines()), default=0)
    if length > limit:
        font = font.font_variant(size=max(1, int(size * limit / length)))
    canvas = Image.new("RGBA", (w, h))
    at = (w * (.5 + picture.get("offset_x", 0)), h * (.5 + picture.get("offset_y", 0)))
    ImageDraw.Draw(canvas).multiline_text(at, text, font=font, anchor="mm", align="center",
        fill=title.get("color", "#ffffff"), stroke_width=round(title.get("stroke_width", 0) * h),
        stroke_fill=title.get("stroke_color", "#000000"))
    canvas.save(target)


def convert(root: Path, out: Path, name: str):
    source = root / "project"
    doc = timeline.read(source / "project.concat")
    roles = timeline.read(root / "roles.json")
    seq = doc["view"]["showing"]
    frame = doc["sequences"][seq]["frame"]
    w, h = frame["width"], frame["height"]
    if not (0 < w <= 4096 and 0 < h <= 4096 and w*h <= 4096*2160):
        raise ProjectError("OpenFilm이 지원하지 않는 화면 크기입니다.")
    assets = out / "assets"
    assets.mkdir(parents=True)
    lanes = {k: v for k, v in doc["lanes"].items() if v["sequence"] == seq}
    tracks = {k: [] for k in lanes}
    captions = ["WEBVTT", ""]
    imported = {}
    items = sorted(doc["items"].values(), key=lambda x: x["start"])
    for index, row in enumerate(items, 1):
        lane = row["lane"]
        if lane not in lanes:
            continue
        role = roles.get(lane, "video")
        start, duration = row["start"]/TICKS, row["len"]/TICKS
        offset = row.get("offset", 0)/TICKS
        content, picture = row["content"], row.get("picture", {})
        style = ""
        volume = 0 if row.get("sound", {}).get("muted") else row.get("sound", {}).get("volume", 1)
        if "title" in content:
            title = content["title"]
            if role == "captions" or "captions" in lanes[lane]:
                line = round((.5 + picture.get("offset_y", .32))*100)
                captions.extend([f"{timecode(start, '.')} --> {timecode(start+duration, '.')} line:{line}% position:50%",
                                 escape(title["content"]), ""])
                continue
            file, tag = f"title-{index}.png", "img"
            _title(assets / file, title, picture, w, h)
            offset = 0
        else:
            media = doc["media"][content["media"]["media"]]
            path = media["path"]
            if not re.fullmatch(r"assets/[\w.-]+\.(mp4|mov|webm|wav|m4a|png)", path, re.ASCII | re.I):
                raise ProjectError("OpenFilm으로 열 수 없는 Concat 미디어가 있습니다.")
            original = source / path
            if not original.is_file() or not original.resolve().is_relative_to((source / "assets").resolve()):
                raise ProjectError("저장된 Concat 미디어를 찾을 수 없습니다.")
            tag = {".wav":"audio", ".m4a":"audio", ".png":"img"}.get(original.suffix, "video")
            if path not in imported:
                prefix = {"narration":"voice", "effects":"sfx", "music":"bgm"}.get(role, "clip")
                file = "bgm.m4a" if role == "music" and original.suffix == ".m4a" and not (assets / "bgm.m4a").exists() else f"{prefix}-{index}{original.suffix}"
                if original.suffix.lower() == ".mov":
                    file = browser_copy(original, assets / f"{prefix}-{index}.mp4").name
                else:
                    shutil.copyfile(original, assets / file)
                imported[path] = file
            file = imported[path]
            if tag == "video":
                size = media["size"]
                if original.suffix.lower() == ".mov":
                    size = next(s for s in probe(assets / file)["streams"] if s["codec_type"] == "video")
                crop = picture.get("crop", {})
                left, right, top, bottom = (crop.get(k, 0) for k in ("left", "right", "top", "bottom"))
                cw, ch = size["width"] * (1-left-right), size["height"] * (1-top-bottom)
                if min(cw, ch) <= 0:
                    raise ProjectError("Concat 클립의 자르기 영역을 확인해 주세요.")
                scale = min(w/cw, h/ch) * picture.get("scale", 1)
                width, height = scale*size["width"], scale*size["height"]
                x = (w-cw*scale)/2 - width*left + picture.get("offset_x", 0)*w
                y = (h-ch*scale)/2 - height*top + picture.get("offset_y", 0)*h
                inset = " ".join(f"{crop.get(edge, 0)*100:.4f}%" for edge in ("top","right","bottom","left"))
                style = f' style="left:{x:.3f}px;top:{y:.3f}px;width:{width:.3f}px;height:{height:.3f}px;clip-path:inset({inset})"'
        audio = "" if tag == "img" else f' volume="{float(volume):.5f}"'
        close = "" if tag == "img" else f"</{tag}>"
        tracks[lane].append(f'<{tag} id="part-{index}" src="assets/{file}#t={offset:.6f},{offset+duration:.6f}" at="{start:.6f}"{audio}{style}>{close}')
    parts = ['<!doctype html><html lang="ko"><head><meta charset="utf-8">',
             f'<meta name="viewport" content="width={w}, height={h}"><title>{escape(name)}</title></head><body>']
    if len(captions)>2:
        (out/"captions.vtt").write_text("\n".join(captions)+"\n", encoding="utf-8")
        parts.append('<section title="자막"><track kind="captions" srclang="ko" label="한국어" src="captions.vtt"></section>')
    for key in sorted(lanes, key=lambda k: lanes[k]["order"], reverse=True):
        if tracks[key]:
            label = LABELS.get(roles.get(key), "영상")
            flags = "".join(f" {k}" for k in ("muted","hidden") if lanes[key].get(k))
            parts.append(f'<section title="{label}"{flags}>{"".join(tracks[key])}</section>')
    (out/"film.html").write_text("\n".join(parts+["</body></html>"]), encoding="utf-8")


def movie(source: Path, out: Path, name: str):
    """Snapshot a finished export with separate picture and mixed sound, without duplicating burnt-in titles."""
    data = probe(source)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    if not video:
        raise ProjectError("완성 파일에서 영상 트랙을 찾지 못했습니다.")
    w, h = video["width"], video["height"]
    duration = float(video.get("duration") or data["format"]["duration"])
    if not math.isfinite(duration) or duration < .3 or not 0 < w*h <= 4096*2160:
        raise ProjectError("완성 영상의 길이와 해상도를 확인해 주세요.")
    assets = out / "assets"
    assets.mkdir(parents=True)
    streams = ["-map", "0:V:0", "-c:v", "copy", "-movflags", "+faststart", assets / "finished.mp4"]
    if audio:
        streams += ["-map", "0:a:0", "-c:a", "copy" if audio["codec_name"] == "aac" else "aac", assets / "mix.m4a"]
    ffmpeg("-protocol_whitelist", "file,pipe", "-i", source, *streams)
    parts = ['<!doctype html><html lang="ko"><head><meta charset="utf-8">',
             f'<meta name="viewport" content="width={w}, height={h}"><title>{escape(name)}</title></head><body>',
             f'<section title="완성 영상"><video id="finished" src="assets/finished.mp4#t=0,{duration:.6f}" at="0"></video></section>']
    if audio:
        length = min(duration, float(audio.get("duration") or duration))
        parts.append(f'<section title="원본 소리"><audio id="mix" src="assets/mix.m4a#t=0,{length:.6f}" at="0"></audio></section>')
    (out / "film.html").write_text("\n".join(parts + ["</body></html>"]), encoding="utf-8")
