"""Deterministic HTML motion graphics and content-addressed scene clips."""

from base64 import b64encode
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import tempfile
from tempfile import TemporaryDirectory

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from speedcut.media import VIDEO_CODEC, ffmpeg, send_frames
from speedcut.project import FONTS, LOCAL, ProjectError, Scene, atomic_text, data_hash, file_hash, json_text

TEMPLATES = Path(__file__).with_name("templates")
PLACEHOLDER = re.compile(r"\b(?:lorem|todo|sample)\b|\{\{|예시", re.IGNORECASE)
CAPTURE_VERSION = 6
REALTIME = re.compile(r"\b(?:requestAnimationFrame|setTimeout|setInterval)\s*\(")


@dataclass(frozen=True)
class Palette:
    bg: str
    panel: str
    text: str
    accent: str


PALETTES = {
    "A": Palette("#15110d", "#24201b", "#fff9ed", "#ffbf57"),
    "B": Palette("#101722", "#1b2739", "#f3f8ff", "#7acaff"),
    "C": Palette("#211410", "#32201c", "#fff4ed", "#ffab89"),
    "D": Palette("#1a1021", "#2b1838", "#fff4ff", "#ff9fe4"),
    "E": Palette("#141414", "#242424", "#f8f8f8", "#c6c6c6"),
    "F": Palette("#1e1815", "#312620", "#fff6de", "#e8c783"),
}


def contrast_ratio(first: str, second: str) -> float:
    def luminance(color: str) -> float:
        rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


def minimum_contrast(palette: Palette) -> float:
    return min(
        contrast_ratio(text, bg)
        for text in (palette.text, palette.accent)
        for bg in (palette.bg, palette.panel)
    )


def body_html(scene: Scene) -> str:
    data = scene.data.model_dump()
    fields = {}
    for name, value in data.items():
        if name == "items":
            fields[name] = "".join(
                f'<li class="rise" style="--delay:{0.14 * (index + 1):.3f}s">{escape(item)}</li>'
                for index, item in enumerate(value)
            )
        else:
            fields[name] = escape(value)
    template = (TEMPLATES / f"{scene.template}.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{([a-z]+)\}\}", lambda match: fields[match[1]], template)


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"style", "script", "head"} and self.hidden is None:
            self.hidden = tag

    def handle_endtag(self, tag: str) -> None:
        if tag == self.hidden:
            self.hidden = None

    def handle_data(self, data: str) -> None:
        if self.hidden is None:
            self.parts.append(data)


def placeholder(body: str) -> str | None:
    parser = VisibleText()
    parser.feed(body)
    match = PLACEHOLDER.search(" ".join(parser.parts))
    return match[0] if match else None


def copy_words(value) -> set[str]:
    if isinstance(value, dict):
        value = value.values()
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return set(re.findall(r"[^\W_]+", str(value).casefold()))
    if value is None or not hasattr(value, "__iter__"):
        return set()
    return set().union(*(copy_words(item) for item in value))


def visible_words(body: str) -> set[str]:
    parser = VisibleText()
    parser.feed(body)
    return copy_words(parser.parts)


@lru_cache(maxsize=1)
def font_css() -> str:
    path = FONTS / "PretendardVariable.woff2"
    if not path.is_file():
        return ""
    font = b64encode(path.read_bytes()).decode("ascii")
    return (
        "@font-face { font-family: Pretendard; font-weight: 45 920; "
        f"src: url(data:font/woff2;base64,{font}) format('woff2'); }}"
    )


def stylesheet(palette: Palette, *, authored: bool = False) -> str:
    variables = ";".join(f"--{key}:{value}" for key, value in asdict(palette).items())
    tokens = (
        "--bg-panel:var(--panel);--border-accent:var(--accent);"
        "--text-primary:var(--text);--font-main:Pretendard,'Apple SD Gothic Neo',sans-serif"
    )
    css = "" if authored else (TEMPLATES / "scene.css").read_text(encoding="utf-8")
    return f"\n{font_css()}\n:root{{{variables};{tokens}}}\n{css}"


def scene_key(body: str, css_hash: str, audio_hash: str, size: tuple[int, int],
              fps: int, frames: int) -> str:
    return data_hash([CAPTURE_VERSION, body, css_hash, audio_hash, size, fps, frames])


@dataclass(frozen=True)
class Clip:
    path: Path
    settled: float
    screenshots: int = 0
    layout_metrics: tuple[dict, ...] = ()
    foreground_only: bool = False


def cached_clip(path: Path, key: str) -> Clip | None:
    try:
        meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        alpha_hash = meta.get("alpha_hash")
        if (meta["key"] == key and meta["clip_hash"] == file_hash(path)
                and (alpha_hash is None or alpha_hash == file_hash(path.with_suffix(".mov")))):
            return Clip(path, float(meta["settled"]), layout_metrics=tuple(meta.get("layout_metrics", [])),
                        foreground_only=meta.get("foreground_only", False))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


@contextmanager
def chromium(size: tuple[int, int], temporary: Path):
    # Chromium creates transient profiles. Keep them alongside the render scratch files.
    previous = {key: os.environ.get(key) for key in ("TMPDIR", "PLAYWRIGHT_BROWSERS_PATH")}
    prior_tempdir = tempfile.tempdir
    tempfile.tempdir = str(temporary)
    os.environ["TMPDIR"] = str(temporary)
    local_browser = LOCAL / "chromium"
    if local_browser.is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(local_browser))
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True, args=["--disable-background-networking", "--disable-component-update"],
            )
            try:
                page = browser.new_page(
                    viewport={"width": size[0], "height": size[1]}, service_workers="block",
                    offline=True,
                )
                page.route("**/*", lambda route: route.abort())
                yield page
            finally:
                browser.close()
    except PlaywrightError as exc:
        raise ProjectError(f"Chromium 렌더 실패. 브라우저 설치와 경로를 확인해 주세요.\n{exc}") from exc
    finally:
        tempfile.tempdir = prior_tempdir
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def capture(page, path: Path, body: str, css: str, fps: int, count: int, key: str, *,
            canvas: str, size: tuple[int, int], authored: bool = False) -> Clip:
    if authored and REALTIME.search(body):
        raise ProjectError("모션 HTML은 실시간 타이머 대신 window.__setTime(ms)를 사용해야 합니다.")
    document = body if authored else f'<!doctype html><html lang="ko"><meta charset="utf-8"><body>{body}'
    page.goto("about:blank")
    page.set_content(document)
    page.add_style_tag(content=css)
    animation = page.evaluate("""async () => {
        await document.fonts.ready;
        const customClock = window.__setTime;
        window.__setTime = async (ms) => {
            if (typeof customClock === "function") await customClock(ms);
            for (const animation of document.getAnimations()) {
                animation.pause();
                animation.currentTime = ms;
            }
        };
        if (window.speedcutPrepare) await window.speedcutPrepare();
        await window.__setTime(0);
        if (window.speedcutAuditTimes) await Promise.all(Array.from(document.images, image => image.decode()));
        const layout = [];
        for (const {start, sample, end} of window.speedcutAuditTimes || []) {
            await window.__setTime(start);
            const entryKeys = window.speedcutKeys();
            await window.__setTime(sample);
            const measurement = window.speedcutMeasure();
            await window.__setTime(end);
            layout.push({timecode: sample / 1000, entry_timecode: start / 1000,
                         entry_keys: entryKeys, exit_keys: window.speedcutKeys(), ...measurement});
        }
        await window.__setTime(0);
        const timings = document.getAnimations().map(a => a.effect.getComputedTiming().endTime);
        const stable = typeof customClock !== "function" && timings.every(Number.isFinite);
        return {settled: stable ? Math.max(0, ...timings) : null, layout, samples: window.speedcutSamples || []};
    }""")
    settled_ms = animation["settled"]
    screenshots = 0
    samples = animation["samples"]
    separated = not authored and bool(animation["layout"])

    def frames():
        nonlocal screenshots
        previous_time = -1
        sample = 0
        for index in range(count):
            instant = index * 1000 / fps
            if samples:
                while sample + 1 < len(samples) and samples[sample + 1][0] <= instant + .002:
                    sample += 1
                freeze_at = samples[sample][1]
                if freeze_at is not None:
                    instant = min(instant, freeze_at)
            if settled_ms is not None:
                instant = min(instant, settled_ms)
            if instant != previous_time:
                page.evaluate("time => window.__setTime(time)", instant)
                frame = page.screenshot(type="png", omit_background=True)
                screenshots += 1
                previous_time = instant
            yield frame

    with TemporaryDirectory(dir=path.parent) as scratch:
        alpha = Path(scratch) / "alpha.mov"
        temporary = Path(scratch) / "scene.mp4"
        width, height = size
        background = ("-f", "lavfi", "-i", f"color=c=0x{canvas[1:]}:s={width}x{height}:r={fps}")
        if separated:
            backdrop = Path(scratch) / "background.png"
            page.add_style_tag(content="""
                .visual.foreground-only {background: transparent !important}
                .foreground-only :is(.canvas-deck,.canvas-top,.canvas-foot,.caption-deck),
                .background-only .beat {visibility:hidden !important}
            """)
            page.evaluate("document.querySelector('.visual').classList.add('background-only')")
            page.screenshot(path=str(backdrop))
            page.evaluate("""() => {
                document.querySelector('.visual').classList.replace('background-only','foreground-only');
            }""")
            background = ("-loop", "1", "-framerate", fps, "-i", backdrop)
        send_frames([
            "-f", "image2pipe", "-framerate", fps, "-c:v", "png", "-i", "pipe:0",
            "-an", "-c:v", "png", "-pix_fmt", "rgba", "-threads:v", "4", alpha,
        ], frames())
        ffmpeg(
            "-filter_complex_threads", "2", *background,
            "-i", alpha, "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1",
            "-frames:v", count, "-an", *VIDEO_CODEC, temporary,
        )
        clip_hash, alpha_hash = file_hash(temporary), file_hash(alpha)
        alpha.replace(path.with_suffix(".mov"))
        temporary.replace(path)
    settled = (settled_ms / 1000) if settled_ms is not None else count / fps
    atomic_text(path.with_suffix(".json"), json_text({
        "key": key, "clip_hash": clip_hash, "alpha_hash": alpha_hash, "settled": settled,
        "layout_metrics": animation["layout"], "foreground_only": separated,
    }))
    return Clip(path, settled, screenshots, tuple(animation["layout"]), separated)


def capture_scene(path: Path, body: str, css: str, fps: int, count: int, key: str, *,
                  canvas: str, size: tuple[int, int], temporary: Path, authored: bool = False) -> Clip:
    # Start each scene with a fresh compositor. A stalled capture gets one fresh-browser retry.
    for attempt in range(2):
        try:
            with chromium(size, temporary) as page:
                return capture(page, path, body, css, fps, count, key, canvas=canvas, size=size, authored=authored)
        except ProjectError as exc:
            if attempt or "Page.screenshot: Timeout" not in str(exc):
                raise
            print(f"Chromium 캡처 다시 시도 · {path.stem}", flush=True)
    raise AssertionError("capture loop returned without a result")
