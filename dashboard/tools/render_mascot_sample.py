"""Render SpeedCut's original 12-second pixel mascot style sample."""

from functools import lru_cache
from math import pi, sin
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT, FPS = 960, 540, 24
FONT_DIR = Path("/usr/share/fonts/opentype/noto")
PIXELS = (
    "......11......",
    "......11......",
    ".....1221.....",
    "...11111111...",
    "..1222222221..",
    ".122333333221.",
    ".123344443321.",
    ".123344443321.",
    ".123344443321.",
    ".122333333221.",
    "..1222222221..",
    "...11111111...",
    "....11..11....",
)
PALETTE = {"1": "#29224c", "2": "#a980ff", "3": "#6743d8", "4": "#d7fbff"}


@lru_cache
def font(size, bold=False):
    weight = "Bold" if bold else "Regular"
    return ImageFont.truetype(str(FONT_DIR / f"NotoSansCJK-{weight}.ttc"), size, index=1)


def blend(start, end, fraction):
    return start + (end - start) * fraction


def ease(t, start, span):
    x = max(0.0, min(1.0, (t - start) / span))
    return x * x * (3 - 2 * x)


def label(draw, where, text, size=16, fill="#152133", bold=False):
    draw.text(where, text, font=font(size, bold), fill=fill, anchor="lm")


def background():
    image = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(image)
    for y in range(HEIGHT):
        phase = y / HEIGHT
        draw.line((0, y, WIDTH, y), fill=(int(blend(37, 68, phase)), int(blend(55, 61, phase)), int(blend(104, 137, phase))))
    for x in range(28, WIDTH, 28):
        for y in range(24, HEIGHT, 28):
            draw.point((x, y), fill="#7084ad")
    return image


DESKTOP = background()


def render_frame(t):
    img = DESKTOP.copy()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((55, 61, 913, 497), 20, fill="#242e51")
    d.rounded_rectangle((54, 49, 905, 481), 16, fill="#f6f7fc")
    d.rounded_rectangle((54, 49, 905, 105), 16, fill="#ffffff")
    for x, color in ((75, "#ff8a9d"), (90, "#f4c687"), (105, "#8ddec3")):
        d.ellipse((x, 72, x + 7, 79), fill=color)
    d.rounded_rectangle((123, 62, 155, 92), 8, fill="#35325a")
    label(d, (129, 76), "SC", 12, "#f6efff", True)
    label(d, (169, 76), "SPEEDCUT", 20, bold=True)
    label(d, (775, 77), "기획  /  소재 보드", 13, "#646a83")

    label(d, (85, 124), "무엇을 만들까요?", 24, bold=True)
    d.rounded_rectangle((85, 150, 875, 190), 8, fill="#ffffff", outline="#d5dbea")
    d.ellipse((101, 163, 111, 173), outline="#617297", width=2)
    d.line((110, 172, 115, 177), fill="#617297", width=2)
    query = "도시의 밤"
    typed = query[:max(0, min(len(query), int((t - 1.3) * 5)))]
    label(d, (127, 170), typed or "소재 검색", 15, "#223151" if typed else "#71809a")
    if 1.25 <= t < 3.9 and int(t * 4) % 2 == 0:
        caret = 127 + int(d.textlength(typed, font=font(15)))
        d.rectangle((caret, 161, caret + 1, 178), fill="#7b51dd")

    label(d, (86, 217), "찾은 소재", 15, "#344569", True)
    label(d, (604, 217), "제작 대기열", 15, "#344569", True)
    d.rounded_rectangle((599, 235, 875, 437), 12, fill="#eceefa", outline="#d9ddea")
    for index, (title, detail) in enumerate((
        ("도시의 밤을 밝히는 전기", "계측 · 증거"),
        ("달빛이 번지는 강변", "회화 · 일러스트"),
        ("퇴근길 전철의 마지막 역", "데이터 · 지도"),
    )):
        y = 235 + 68 * index
        active = index == 0 and 5.05 <= t < 9.15
        d.rounded_rectangle((85, y, 579, y + 58), 9, fill="#f9f4ff" if active else "#fff",
                            outline="#a980ff" if active else "#d9ddea", width=2 if active else 1)
        d.rounded_rectangle((98, y + 12, 136, y + 45), 6, fill=("#c7b9f9", "#ffd4bd", "#c2e3f0")[index])
        wave = [(103 + i * 5, y + 32 + int(4 * sin(i + t * 3 + index))) for i in range(6)]
        d.line(wave, fill="#5745a8", width=2)
        label(d, (151, y + 19), title, 15, bold=True)
        label(d, (151, y + 40), detail, 11, "#655b89")
        label(d, (486, y + 29), "선택", 12, "#7242cc", True)

    label(d, (620, 264), "선택한 소재 1개" if t >= 9.05 else "선택한 소재가 없습니다", 13, "#525f81", True)
    if t >= 8.35:
        transfer = ease(t, 8.35, .7)
        x = int(blend(480, 621, transfer))
        y = int(blend(258, 302, transfer))
        d.rounded_rectangle((x, y, x + 229, y + 54), 8, fill="#ffffff", outline="#9568ed", width=2)
        label(d, (x + 12, y + 18), "도시의 밤을 밝히는 전기", 13, bold=True)
        label(d, (x + 12, y + 38), "다음 작업 · 자료 조사", 11, "#655b89")
    if t >= 9.55:
        d.rounded_rectangle((669, 371, 854, 410), 7, fill="#6a47ca")
        label(d, (694, 391), "제작 시작", 14, "#ffffff", True)
    label(d, (85, 456), "소재 찾기  →  선택  →  제작 대기열", 13, "#6c7690")

    walk = ease(t, .55, 3.3)
    jump = ease(t, 4.3, .65)
    across = ease(t, 5.2, 2.65)
    final_jump = ease(t, 8.1, 1.12)
    mx = blend(111, 392, walk) + 114 * across + 124 * final_jump
    my = blend(150, 235, jump) - 42 * sin(pi * jump) + 67 * final_jump - 44 * sin(pi * final_jump)
    beat = int(t * 10) / 10
    bob = int(2.0 * abs(sin(beat * 12))) if across < 1 or walk < 1 else int(sin(beat * 4))
    pixel = 3
    x0 = round(mx / pixel) * pixel
    y0 = round(my / pixel) * pixel - len(PIXELS) * pixel - bob
    for y, row in enumerate(PIXELS):
        for x, color in enumerate(row):
            if color == ".":
                continue
            ox, oy = x0 + x * pixel, y0 + y * pixel
            shade = "#6743d8" if color == "4" and 7.0 < t < 7.16 else PALETTE[color]
            d.rectangle((ox, oy, ox + pixel - 1, oy + pixel - 1), fill=shade)
    if 9.15 < t < 10.2:
        for particle in range(6):
            progress = ease(t, 9.15, 1)
            px = int(x0 + 22 + (particle - 2.5) * progress * 17)
            py = int(y0 + 9 - progress * (15 + (particle % 3) * 8))
            d.rectangle((px, py, px + 3, py + 3), fill=("#d8aeff", "#a980ff", "#7146d2")[particle % 3])

    pointer = ease(t, 5.5, 2.5)
    cx, cy = int(blend(328, 512, pointer)), int(blend(177, 269, pointer))
    d.polygon([(cx, cy), (cx, cy + 20), (cx + 6, cy + 15), (cx + 11, cy + 23),
               (cx + 14, cy + 21), (cx + 9, cy + 13), (cx + 17, cy + 13)],
              fill="white", outline="#202746", width=1)

    zoom = 1.0 + .10 * ease(t, .4, 2.6) - .05 * ease(t, 4.2, 2.2) - .05 * ease(t, 9.4, 2.3)
    half_w, half_h = WIDTH / zoom / 2, HEIGHT / zoom / 2
    pan = (zoom - 1) * 390 * (across - .45)
    cx, cy = WIDTH / 2 + pan, HEIGHT / 2 - (zoom - 1) * 153
    return img.crop((int(cx - half_w), int(cy - half_h), int(cx + half_w), int(cy + half_h))).resize(
        (WIDTH, HEIGHT), Image.Resampling.LANCZOS)


def render(destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with subprocess.Popen([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "rawvideo",
        "-pixel_format", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0",
        "-vf", "scale=720:406", "-c:v", "libx264", "-preset", "fast", "-crf", "22", "-threads", "2",
        "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(destination),
    ], stdin=subprocess.PIPE) as proc:
        for frame in range(12 * FPS):
            proc.stdin.write(render_frame(frame / FPS).tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Mascot sample encoding failed")


if __name__ == "__main__":
    render(Path(sys.argv[1]))
