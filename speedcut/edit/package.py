"""Metadata, thumbnail draft scoring, and subtitle sidecars for EDIT."""

from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from speedcut.edit import editorial, style
from speedcut.motion.renderer import contrast_ratio
from speedcut.project import ProjectError, atomic_text, file_hash, json_text
from speedcut.subs import timecode

THUMBNAIL_SIZE = (1280, 720)
TITLE_RATIO = .18
TITLE_WEIGHT = 800
TITLE_BACKGROUND = "#151419"
TITLE_COLOR = "#fff9f1"
TITLE_STROKE = 4
THREE_STEPS = r"(?:3|세)[ ]*(?:단계|가지)|1[·ㆍ, ]+2[·ㆍ, ]+3"
WARNING = r"경고|주의|위험|조심"

TEMPLATES = (
    "face_left", "face_right", "before_after", "number_impact", "dark_card", "ui_zoom",
    "three_steps", "warning", "cinematic_quote", "reaction_crop", "vivid_badge", "editorial", "vertical_cover",
)


Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180,
                                        pattern=r"^[^\r\n]+$")]


class Chapter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(ge=1, strict=True)
    title: Line


class ThumbnailCopy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lead: Annotated[Line, Field(max_length=60)]
    accent: Annotated[Line, Field(max_length=60)]
    score: float = Field(ge=0, le=100, allow_inf_nan=False)


class PackageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    titles: list[Line] = Field(min_length=3, max_length=3)
    description: str = Field(min_length=1, max_length=4000)
    chapters: list[Chapter]
    thumbnails: list[ThumbnailCopy] = Field(min_length=10, max_length=10)
    hashtags: list[Annotated[str, StringConstraints(pattern=r"^#[^\s#]+$", max_length=44)]] = Field(max_length=15)


def load(path: Path, document: dict, receipt: dict | None = None) -> PackageInput | None:
    if not path.is_file():
        return None
    raw = editorial.read(path)
    if raw.get("source_hash") != editorial.package_hash(document):
        accepted = (receipt or {}).get("package") or {}
        before = accepted.get("chapters", [])
        after = editorial.chapter_rows(document)
        if (accepted.get("sha256") != file_hash(path)
                or len(before) != len(after)
                or not all(editorial.normalized(a["context"]) == editorial.normalized(b["context"])
                           for a, b in zip(before, after, strict=True))
                or not editorial.same_speech(editorial.cue_rows(document), accepted.get("cues", []))):
            return None
    authored = PackageInput.model_validate(raw)
    if not authored.description.strip() or len(set(authored.titles)) != 3:
        raise ProjectError("11_package_input.json에 서로 다른 제목 3종과 설명이 필요합니다.")
    chapter_ids = [row.id for row in authored.chapters]
    if sorted(chapter_ids) != list(range(1, len(document["chapters"]) + 1)):
        raise ProjectError("11_package_input.json의 챕터 ID가 현재 타임라인과 일치해야 합니다.")
    if len({(row.lead, row.accent) for row in authored.thumbnails}) != 10:
        raise ProjectError("11_package_input.json에 서로 다른 썸네일 후보 10개가 필요합니다.")
    return authored


def with_chapters(document: dict, authored: PackageInput | None) -> dict:
    if not authored:
        return {**document, "chapters": []}
    titles = {entry.id: entry.title for entry in authored.chapters}
    return {**document, "chapters": [{**row, "title": titles[index]}
                                    for index, row in enumerate(document["chapters"], 1)]}


def templates(has_face: bool, copy: list[dict], title: str, portrait: bool) -> list[dict]:
    subject = " ".join([title, *[entry["lead"] for entry in copy[:5]]])
    copies = " ".join(f"{row['lead']} {row.get('accent', '')}" for row in copy[:3])
    numeric = bool(re.search(r"\d", copies))
    comparison = bool(re.search(r"비교|전후|차이|달라", subject))
    tutorial = bool(re.search(r"방법|단계|따라|과정|편집", subject))
    caution = bool(re.search(WARNING, copies))
    emotion = bool(re.search(r"깜짝|놀라|반응|리액션|감정", subject))
    quote = bool(re.search(r"인용|말씀|이야기|인터뷰", subject))
    scores = {
        "face_left": 74 if has_face else 16,
        "face_right": (75 if caution else 69) if has_face else 15,
        "before_after": 90 if comparison else 32,
        "number_impact": 94 if numeric else 13,
        "dark_card": 68,
        "ui_zoom": 81 if tutorial and not has_face else 61,
        "three_steps": 79 if re.search(THREE_STEPS, copies) else 31,
        "warning": 87 if caution else 20,
        "cinematic_quote": 91 if quote else 26,
        "reaction_crop": (89 if emotion else 72) if has_face else 18,
        "vivid_badge": 86 if portrait else 43,
        "editorial": 66,
        "vertical_cover": 97 if portrait else 9,
    }
    return sorted(({"template": name, "score": scores[name]} for name in TEMPLATES),
                  key=lambda row: -row["score"])


def _matching_copy(template: str, row: dict) -> bool:
    patterns = {"number_impact": r"\d+", "three_steps": THREE_STEPS, "warning": WARNING}
    pattern = patterns.get(template)
    return not pattern or bool(re.search(pattern, f"{row['lead']} {row['accent']}"))


def _text_layout(draw, text: str, font_path, max_width: int, *, main: bool):
    minimum_size = 120 if main else 34
    for size in range(196 if main else 72, minimum_size - 1, -1):
        font = ImageFont.truetype(str(font_path), size)
        if main:
            font.set_variation_by_axes([TITLE_WEIGHT])
        lines, line = [], ""
        for word in text.split():
            proposed = f"{line} {word}".strip()
            if line and draw.textlength(proposed, font=font) > max_width:
                lines.append(line)
                line = word
            else:
                line = proposed
        lines.append(line)
        boxes = [draw.textbbox((0, 0), line, font=font, anchor="lt") for line in lines]
        if (len(lines) <= (2 if main else 1) and all(right - left <= max_width for left, _, right, _ in boxes)
                and (not main or min(bottom - top for _, top, _, bottom in boxes) >= TITLE_RATIO * THUMBNAIL_SIZE[1])):
            return font, list(zip(lines, boxes, strict=True))
    raise ProjectError("썸네일 문구가 가독성 기준에 맞지 않습니다. 원래 어절을 유지한 채 문구를 짧게 작성해 주세요.")


def thumbnail(template: str, image: Image.Image, second: Image.Image, copy: dict, preset: dict, face: Image.Image | None = None) -> tuple[Image.Image, dict]:
    width, height = THUMBNAIL_SIZE
    fonts = style.font_path(preset["subtitle_font"])
    accent = style.ACCENTS[preset["thumbnail_accent"]]
    panel = preset["tokens"]["bg_panel"]
    crop = lambda picture, size: ImageOps.fit(picture.convert("RGB"), size)
    background = crop(image, (width, height))
    image = ImageEnhance.Brightness(background).enhance(.40)
    draw = ImageDraw.Draw(image)
    if template in {"face_left", "face_right", "reaction_crop", "ui_zoom"}:
        left = template == "face_left"
        start = 0 if left else 656
        content = crop(face, (width, height)) if face is not None and template != "ui_zoom" else background
        zoomed = content.crop((100, 30, 1120, 665)) if template in {"reaction_crop", "ui_zoom"} else content
        image.paste(crop(zoomed, (624, 720)), (start, 0))
        draw.rectangle((625, 0, 655, 720), fill=accent)
    elif template == "before_after":
        image.paste(crop(background, (640, 450)), (0, 0))
        image.paste(crop(second, (640, 450)), (640, 0))
        draw.line((640, 0, 640, 450), fill=accent, width=8)
    elif template == "dark_card":
        draw.rounded_rectangle((81, 173, 1200, 590), 28, fill=panel, outline=accent, width=6)
    elif template == "number_impact" and (digits := re.search(r"\d+", f"{copy['lead']} {copy['accent']}")):
        draw.ellipse((495, 46, 785, 336), fill=accent)
        draw.text((640, 193), digits[0], anchor="mm",
                  font=ImageFont.truetype(str(fonts), 128), fill=panel)
    elif template == "three_steps" and re.search(THREE_STEPS, f"{copy['lead']} {copy['accent']}"):
        for index in range(3):
            draw.rounded_rectangle((132 + 350*index, 120, 446 + 350*index, 298), 24, fill=panel, outline=accent, width=5)
            draw.text((286 + 350*index, 209), str(index + 1), anchor="mm", fill=accent,
                      font=ImageFont.truetype(str(fonts), 75))
    elif template == "warning" and re.search(WARNING, f"{copy['lead']} {copy['accent']}"):
        draw.polygon([(640, 55), (479, 305), (801, 305)], fill=accent)
        draw.text((640, 215), "!", anchor="mm", fill=panel, font=ImageFont.truetype(str(fonts), 125))
    elif template == "cinematic_quote":
        draw.text((94, 92), "“", fill=accent, font=ImageFont.truetype(str(fonts), 245))
    elif template == "vivid_badge":
        draw.polygon([(0, 514), (1280, 351), (1280, 720), (0, 720)], fill=panel)
        draw.rounded_rectangle((121, 72, 330, 176), 40, fill=accent)
    elif template == "vertical_cover":
        image.paste(crop(background, (410, 720)), (435, 0))
        draw.rectangle((405, 0, 434, 720), fill=accent)
        draw.rectangle((845, 0, 874, 720), fill=accent)
        draw.rectangle((310, 343, 970, 575), fill=panel)
    else:
        draw.rectangle((0, 455, width, height), fill="#17171b")
        draw.line((82, 490, 490, 490), fill=accent, width=6)
    bold_font = fonts.with_name("PretendardVariable.woff2")
    main_font, main = _text_layout(draw, copy["lead"], bold_font, 1152, main=True)
    accent_font, detail = _text_layout(draw, copy["accent"], fonts, 1152, main=False)
    ink_heights = [bottom - top for _, (_, top, _, bottom) in main]
    accent_height = detail[0][1][3] - detail[0][1][1]
    block_height = sum(ink_heights) + 13 * (len(main) - 1) + accent_height + 25
    y = height - block_height - 51
    draw.rounded_rectangle((31, y - 24, width - 31, height - 27), 22, fill=TITLE_BACKGROUND)
    draw.rounded_rectangle((61, y - 16, 165, y - 10), 3, fill=accent)
    ink = Image.new("L", image.size)
    ink_draw = ImageDraw.Draw(ink)
    for line, box in main:
        left, top, right, bottom = box
        point = ((width - (right - left)) / 2 - left, y - top)
        draw.text(point, line, fill=TITLE_COLOR, font=main_font, anchor="lt", stroke_width=TITLE_STROKE,
                  stroke_fill="#08070a")
        ink_draw.text(point, line, 255, font=main_font, anchor="lt")
        y += bottom - top + 13
    left, top, right, _ = detail[0][1]
    accent_color = accent if contrast_ratio(accent, TITLE_BACKGROUND) >= 4.5 else TITLE_COLOR
    draw.text(((width - (right - left)) / 2 - left, y + 12 - top), detail[0][0], fill=accent_color,
              font=accent_font, anchor="lt")
    box = ink.getbbox()
    return image, {"main_height_ratio": round((box[3] - box[1]) / height, 4),
                   "smallest_line_ratio": round(min(ink_heights) / height, 4),
                   "weight": TITLE_WEIGHT, "contrast": round(contrast_ratio(TITLE_COLOR, TITLE_BACKGROUND), 2),
                   "outline_px": TITLE_STROKE, "ink_box": box}


def build(directory: Path, primary: Image.Image, second: Image.Image, authored: PackageInput,
          document: dict, *, ai: bool, face: Image.Image | None, portrait: bool, backgrounds: list[dict]) -> dict:
    pool = sorted([row.model_dump() for row in authored.thumbnails], key=lambda row: -row["score"])
    designs = templates(face is not None, pool, authored.titles[0], portrait)
    picked, typography = [], []
    directory.mkdir(parents=True, exist_ok=True)
    for index, copy in enumerate(pool[:3], 1):
        key = next(item["template"] for item in designs if item["template"] not in picked
                   and _matching_copy(item["template"], copy))
        picked.append(key)
        image, measurement = thumbnail(key, primary, second, copy, document["style"], face)
        image.save(directory / f"thumb_{index:02}.png")
        typography.append(measurement)
    report = {"candidates": pool, "templates": picked, "design_scores": designs, "backgrounds": backgrounds,
              "typography": typography, "word_splits": 0, "burned_subtitle_overlaps": sum(item["burned_subtitles"] for item in backgrounds)}
    atomic_text(directory.parent / "thumbnail_selection.json", json_text(report))
    chapters = [f"{timecode(chapter['output_start'], '.').split('.')[0]} {chapter['title']}"
                for chapter in document["chapters"]]
    metadata = ["# 제목 후보", *[f"- {line}" for line in authored.titles], "", "## 설명", authored.description,
                "", "## 목차", *chapters, "", " ".join(authored.hashtags)]
    if ai:
        metadata.extend(["", "Made with AI"])
    atomic_text(directory.parent / "metadata.md", "\n".join(metadata) + "\n")
    return report
