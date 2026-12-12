"""Storyboard-led motion templates with a single deterministic clock."""
from base64 import b64encode
from functools import lru_cache
from html import escape
from itertools import groupby
import re
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from speedcut.gen.assets import IMAGE_TYPES, VIDEO_TYPES, resolve_asset
from speedcut.gen.beats import Slice
from speedcut.media import ffmpeg, probe
from speedcut.project import MediaInput, Project, ProjectError

CSS_PATH = Path(__file__).with_name("templates") / "beats.css"
CLOCK_PATH = Path(__file__).with_name("templates") / "beats.js"
ICONS = {
    "spark": '<path d="M44 4 55 32l29 12-29 12-11 28-11-28L4 44l29-12Z" fill="currentColor"/><circle cx="44" cy="44" r="10" fill="var(--panel)"/>',
    "search": '<circle cx="37" cy="36" r="22" fill="none" stroke="currentColor" stroke-width="8"/><path d="m53 53 22 22" stroke="currentColor" stroke-width="8" stroke-linecap="round"/>',
    "target": '<path d="M44 6v15m0 46v15M6 44h15m46 0h15" stroke="currentColor" stroke-width="5"/><circle cx="44" cy="44" r="25" fill="none" stroke="currentColor" stroke-width="5"/><circle cx="44" cy="44" r="9" fill="currentColor"/>',
    "bolt": '<path d="M48 5 18 52h22l-1 31 31-48H48Z" fill="currentColor"/>',
}


def text(value) -> str:
    return escape(str(value)) if isinstance(value, (str, float, int)) and not isinstance(value, bool) else ""


def copy(value, emphasis=None) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    return "".join(part if part.isspace() else
                   f'<span class="lexeme{" emphasized" if emphasis and emphasis in part else ""}">{escape(part)}</span>'
                   for part in re.findall(r"\s+|\S+", str(value)))


def key(name: str) -> str:
    return f' data-role="key" data-key="{escape(name, quote=True)}"'


def heading(value, role="main", emphasis=None, *, identity=None) -> str:
    if not text(value):
        return ""
    tracking = key(identity) if identity else ""
    return f'<h1 data-type="{role}"{tracking}>{copy(value, emphasis)}</h1>'


def note(value) -> str:
    return f'<p data-type="support">{copy(value)}</p>' if text(value) else ""


def pile(rows, step: int, count: int, *, checklist=False, steps=False) -> str:
    entries = rows[:6] if isinstance(rows, list) else []
    limit = len(entries) if count == 1 else min(len(entries), step + 1)
    focus = min(limit - 1, step) if step < len(entries) else step % max(1, limit)
    return '<div class="pile">' + "".join(
        f'<div class="item{" featured" if checklist and i == focus else ""}"{key(f"list:item:{i}")}>'
        f'<i aria-hidden="true">{"✓" if checklist else i + 1 if steps else "›"}</i>'
        f'<span data-type="support">{copy(row.get("label", row.get("title", "")) if isinstance(row, dict) else row)}</span></div>'
        for i, row in enumerate(entries[:limit])
    ) + '</div>'


def chart(data: dict, line: bool, step: int, count: int) -> str:
    raw = data.get("points") if line else data.get("bars")
    entries = [row for row in raw[:6] if isinstance(row, dict)] if isinstance(raw, list) else []
    if not entries:
        return ""
    values = [min(1e8, max(0, r["value"])) if type(r.get("value")) in {int, float} else 0 for r in entries]
    peak = max(1, *values)
    unit = data.get("unit") if isinstance(data.get("unit"), str) else ""
    focus = next((i for i, row in enumerate(entries) if row.get("label") == data.get("highlight")), values.index(min(values)))
    if line:
        limit = len(entries) if count == 1 else min(len(entries), 2 + step)
        points = " ".join(f"{16 + i * 170 / max(1, len(entries) - 1):.2f},{90 - v / peak * 72:.2f}"
                          for i, v in enumerate(values[:limit]))
        graph = f'<svg aria-hidden="true" viewBox="0 0 200 110"><polyline points="{points}" pathLength="1" fill="none" stroke="currentColor" stroke-width="4"/></svg>'
        return '<div class="line-chart">' + graph + '<div>' + "".join(
            f'<span data-type="support">{copy(row.get("label", ""))} <b data-type="value">{copy(f"{v:g}")}</b></span>'
            for row, v in zip(entries[:limit], values)
        ) + "</div></div>"
    limit = len(entries) if count == 1 else min(step + 1, len(entries))
    delta = len(entries) > 1 and count > 1 and step >= len(entries)
    spotlight = count > 1 and step > len(entries)
    rows = []
    for i in range(limit):
        classes = " highlight" if i == focus else " subdued" if spotlight else ""
        introducing = count == 1 or i == step
        rows.append(
            f'<div class="bar{classes}"{key(f"chart:bar:{i}")}>'
            f'<span data-type="support">{copy(entries[i].get("label", ""))}</span>'
            f'<i data-track style="--bar:{values[i] / peak:.6f}"{" data-enter" if introducing else ""}></i>'
            f'<b data-type="value">{copy(f"{values[i]:g}{unit}")}</b></div>'
        )
    bars = '<div class="bars">' + "".join(rows) + '</div>'
    difference = ""
    if delta:
        reference = next(value for i, value in enumerate(values) if i != focus)
        value = f"{values[focus] - reference:+g}{unit}"
        difference = (f'<strong class="hero-number chart-difference{" subdued" if spotlight else ""}"'
                      f' data-type="hero"{key("chart:difference")}>{copy(value)}</strong>')
    stage = " pulse" if spotlight else " difference" if delta else ""
    return f'<div class="chart-build{stage}">{bars}{difference}</div>'


def comparison(data: dict, step: int, count: int) -> str:
    cards = {}
    winner = data.get("winner") if data.get("winner") in ("left", "right") else None
    short_runs = {1: (2,), 2: (0, 4), 3: (0, 2, 4), 4: (0, 1, 2, 4)}
    stage = short_runs[count][step] if count in short_runs else step
    # Give the conclusion its own layout while keeping both choices visible.
    if winner and stage == 4 and step == count - 1:
        stage = 5
    for side in ("left", "right"):
        item = data.get(side, {})
        if not isinstance(item, dict):
            item = {"label": item}
        classes = " winner" if winner == side else " rejected" if winner and stage >= 3 else ""
        cards[side] = (f'<div class="compare-box {side}{classes}"{key(f"compare:{side}")}>'
                       f'<b data-type="main">{copy(item.get("label", "A" if side == "left" else "B"))}</b>'
                       f'{note(item.get("note"))}</div>')
    vs = '<span class="versus" data-type="support">VS</span>'
    visible = {
        0: cards["left"], 1: cards["left"] + vs, 2: cards["left"] + vs + cards["right"],
        3: cards["left"] + cards["right"], 4: cards["left"] + cards["right"],
    }
    choice = visible.get(stage, cards["left"] + cards["right"])
    return f'<div class="comparison compare-{min(stage, 5)}">{choice}</div>'


@lru_cache(maxsize=12)
def media_uri(path: Path, digest: str, start: float, end: float | None, speed: float) -> tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix in IMAGE_TYPES:
        with Image.open(path) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((1280, 1280))
            out = BytesIO()
            image.save(out, "WEBP", quality=86)
        return "image", "data:image/webp;base64," + b64encode(out.getvalue()).decode("ascii")
    if suffix not in VIDEO_TYPES:
        raise ProjectError(f"영상 또는 이미지 소재가 필요합니다. {path.name}")
    length = float(probe(path)["format"]["duration"])
    stop = min(length, end or length)
    if stop <= start:
        raise ProjectError(f"소재의 재생 범위를 확인해 주세요. {path.name}")
    with TemporaryDirectory(prefix="speedcut-media-") as temp:
        normalized = Path(temp) / "material.webm"
        ffmpeg("-ss", f"{start:.6f}", "-i", path, "-t", f"{(stop - start) / speed:.6f}", "-an",
               "-vf", f"setpts=PTS/{speed:.6f},scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30",
               "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "34", "-deadline", "realtime",
               "-threads:v", "4", normalized)
        return "video", "data:video/webm;base64," + b64encode(normalized.read_bytes()).decode("ascii")


def artwork(project: Project | None, media: MediaInput | None, hashes: dict[str, str], *,
            focus: bool, step: int, count: int) -> str:
    if media is None:
        return '<div class="material material-graphic" aria-hidden="true"><i></i><i></i><i></i></div>'
    if project is None:
        raise ProjectError("영상 소재에 프로젝트가 필요합니다.")
    path = resolve_asset(project, media.path)
    kind, source = media_uri(path, hashes[media.path], media.start, media.end, media.playback_rate)
    x, y = media.focus_xy
    guided = count > 1 and step > 0
    if guided:
        row, column = divmod(step - 1, 3)
        direction = 1 if x <= .5 else -1
        x = max(.26, min(.74, x + direction * column * .18))
        y = max(.26, min(.74, y + (row % 2) * .18))
    tag = (f'<img src="{source}" alt="">' if kind == "image" else
           f'<video src="{source}" muted playsinline preload="auto"></video>')
    focus_mark = '<i aria-hidden="true"></i>'
    if guided and kind == "image":
        # Feather the spotlight so its edge cannot draw a line through a key legend.
        focus_mark = ('<span aria-hidden="true" style="position:absolute;inset:0;pointer-events:none;'
                      'background:radial-gradient(ellipse 38% 45% at var(--x) var(--y),'
                      'transparent 28%,color-mix(in srgb,var(--bg) 47%,transparent) 100%)"></span>')
    return (f'<div class="material{" focus" if focus else ""}{" guided" if guided else ""}" data-camera="{media.kenburns}"{key("media:source")} '
            f'style="--x:{x * 100:.3f}%;--y:{y * 100:.3f}%">'
            f'{tag}{focus_mark}</div>')


def rank(data: dict, title, step: int, count: int) -> str:
    keys = data.get("keys")
    keys = keys[:5] if isinstance(keys, list) else []
    number = f'<div class="rank-order" data-type="hero"{key("rank:number")}>{copy(data.get("rank", 1))}</div>'
    if count == 1 or step >= 1:
        badges = "".join(f'<kbd data-type="support"{key(f"rank:key:{i}")}{" data-enter" if step <= 1 else ""}>'
                         f'{copy(label)}</kbd>' for i, label in enumerate(keys))
        keys_html = f'<div class="keys">{badges}</div>'
    else:
        keys_html = ""
    title_html = heading(title, identity="rank:title") if step >= min(2, count - 1) else ""
    stage = "complete" if step == count - 1 else "title" if step >= 2 else "keys" if step else "number"
    return f'<div class="rank-build {stage}">{number}{keys_html}{title_html}</div>'


def design(beat: Slice, media: str, opening: str, step: int = 0, count: int = 1, *, wide: bool = False) -> str:
    data, fallback, mode = beat.data, beat.text, beat.template
    title = data.get("title") or data.get("heading") or data.get("line") or fallback
    if mode == "title":
        return heading(data.get("headline", title)) + (note(data.get("sub")) if count == 1 or step else "")
    if mode == "bullets":
        return heading(title) + pile(data.get("items", []), step, count)
    if mode == "number":
        number = f'<strong class="hero-number" data-type="hero">{copy(data.get("value", fallback))}</strong>'
        return number + note(data.get("label")) if step % 2 == 0 else note(data.get("label")) + number
    if mode == "quote":
        return f'<blockquote data-type="main">{copy(data.get("text", fallback))}</blockquote>' + (note(data.get("by")) if count == 1 or step else "")
    if mode == "hook":
        mark = '<div class="hook-mark" aria-hidden="true">?</div>'
        words = heading(data.get("line", title), emphasis=data.get("emphasis") or beat.emphasis)
        return mark + words
    if mode == "kinetic":
        return f'<h1 class="kinetic-word" data-type="main">{copy(data.get("word") or beat.emphasis or title)}</h1>' + note(data.get("line"))
    if mode == "rank":
        return rank(data, title, step, count)
    if mode == "compare":
        return comparison(data, step, count)
    if mode in {"checklist", "steps", "timeline"}:
        return heading(data.get("heading", "")) + pile(data.get("items", data.get("entries")), step, count,
                                                       checklist=mode == "checklist", steps=mode == "steps")
    if mode in {"chart_bar", "chart_line"}:
        return heading(data.get("heading", "")) + chart(data, mode == "chart_line", step, count)
    if mode in {"media", "screen_focus", "split"}:
        label = data.get("caption_box", title)
        if isinstance(label, str) and "·" in label:
            options = [chunk.strip() for chunk in label.split("·")]
            current = (step - 1) % len(options) if step else -1
            spread = mode == "media" and len(options) <= 3 and (step == 2 or (not wide and step == 1))
            badge_order = "1" if step == 1 else "0" if wide else "-1"
            badge_size = ";font-size:calc(70 * var(--px))" if not wide and step == 1 else ""
            parts = []
            for i, label in enumerate(options):
                classes = " active" if i == current else " subdued" if current >= 0 else ""
                accent = (f' style="flex-basis:45%;text-align:center;order:{badge_order}{badge_size}"'
                          if spread and i == current else "")
                parts.append(f'<span class="media-label{classes}"{accent}{key(f"media:label:{i}")}>{copy(label)}</span>')
            spread_style = (' style="display:flex;align-items:center;justify-content:space-between;gap:.16em"'
                            if spread else "")
            separator = " " if spread else ' <span aria-hidden="true">·</span> '
            compiled = f'<h1 data-type="support"{spread_style}>' + separator.join(parts) + '</h1>'
        else:
            compiled = heading(label, "support", identity="media:label")
        layout = (' style="background:var(--panel);box-shadow:inset 0 calc(-9 * var(--px)) var(--accent);'
                  'padding:calc(7 * var(--px)) calc(10 * var(--px))"'
                  if mode == "media" and step == 1 and not wide else "")
        return media + f'<div class="media-copy"{layout}>' + compiled + note(data.get("caption")) + '</div>'
    if mode == "icon_burst":
        glyph = ICONS.get(data.get("icon"), ICONS["spark"]) if isinstance(data.get("icon"), str) else ICONS["spark"]
        return f'<div class="burst"><svg viewBox="0 0 88 88" aria-hidden="true">{glyph}</svg></div>' + heading(title)
    if mode == "cta":
        action = (f'<div class="cta-action" data-type="support"{key("cta:action")}>'
                  f'{copy(data.get("action", "팔로우"))} <b aria-hidden="true">↗</b></div>')
        return heading(title, identity="cta:title") + (action if count == 1 or step else "")
    mark = '<div class="loop-mark" data-art aria-hidden="true">↻</div>'
    return heading(opening or title, identity="loop:title") + (mark if count == 1 or step else "")


def body(slices: list[Slice], fps: int, project: Project | None, hashes: dict[str, str],
         opening: str = "", *, portrait_safe: bool = False, beat_offset: int = 0) -> str:
    panels = []
    index = 0
    groups = [list(run) for _, run in groupby(slices, key=lambda item: item.template)]
    history: dict[str, str] = {}
    for group_index, items in enumerate(groups):
        for step, item in enumerate(items):
            media = artwork(project, item.media, hashes, focus=item.template == "screen_focus", step=step,
                            count=len(items)) if item.template in {"media", "screen_focus", "split"} else ""
            content = design(item, media, opening, step, len(items), wide=not portrait_safe)
            if len(groups) > 1 and item.text:
                identity = f"scene:copy:{group_index}"
                context = "".join(f'<span data-type="support"{key(previous)}>{copy(label)}</span>'
                                  for previous, label in history.items() if previous != identity)
                feature = f'<div class="scene-feature"{key(identity)}>{content}</div>'
                content = feature + (f'<div class="scene-context">{context}</div>' if context else "")
                history[identity] = item.text
            panels.append(f'<article class="beat {item.template} pass-{(beat_offset + index) % 3}" '
                          f'data-step="{step}" data-start="{item.frame / fps * 1000:.6f}" '
                          f'data-end="{item.end_frame / fps * 1000:.6f}" hidden><div class="beat-content" data-safe>'
                          f'{content}</div></article>')
            index += 1
    css = CSS_PATH.read_text(encoding="utf-8")
    js = CLOCK_PATH.read_text(encoding="utf-8")
    return (f'<style>{css}</style><main class="visual{" shorts-safe" if portrait_safe else ""}">'
            + '<div class="canvas-deck"><div class="canvas-shape"></div></div>'
              '<div class="canvas-top" data-art></div><div class="canvas-foot" data-art></div>'
              '<div class="caption-deck" data-art></div>'
            + ''.join(panels) + f'</main><script>{js}</script>')
