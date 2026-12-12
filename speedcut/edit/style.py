"""EDIT design catalog and real-frame style previews."""

from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageStat

from speedcut.edit.visual import blur_still
from speedcut.media import ffmpeg
from speedcut.project import FONTS, ProjectError, atomic_text, json_text

COLORS = {
    "A": ("시그니처 앰버", "#161419", "#F5B82E", "#FFF6ED"),
    "B": ("쿨 테크 블루", "#142447", "#83BFF9", "#F4FAFE"),
    "C": ("웜 테라코타", "#3F2021", "#FDA988", "#FFF3EA"),
    "D": ("비비드 팝", "#352052", "#FB8DCC", "#FFF6FE"),
    "E": ("모노 시네마", "#202124", "#DFE3ED", "#FFFFFF"),
    "F": ("웜 골드", "#312620", "#E8C783", "#FFF6DE"),
}
COLOR_IDS = dict(zip(COLORS, ("A_signature_amber", "B_cool_tech_blue", "C_warm_terracotta",
                            "D_vivid_pop", "E_mono_cinema", "F_temple_gold"), strict=True))
ACCENTS = {
    "red": "#FF6E76", "yellow": "#FFD54C", "orange": "#FFAB50",
    "lime": "#B6E75A", "cyan": "#6ADFFA", "hot_pink": "#FF80BF", "violet": "#C1A8FF",
}
FONTS_BY_NAME = {
    "NanumBarunGothic": ("나눔바른고딕", "NanumBarunGothic.ttf"),
    "Pretendard": ("프리텐다드", "Pretendard-SemiBold.otf"),
    "BlackHanSans": ("검은고딕", "BlackHanSans-Regular.ttf"),
    "Jua": ("주아", "Jua-Regular.ttf"),
}


@dataclass(frozen=True)
class Preset:
    pack_id: str
    name_ko: str
    color_scheme: str
    subtitle_font: str
    thumbnail_accent: str

    def document(self) -> dict:
        _, panel, border, text = COLORS[self.color_scheme]
        return {**asdict(self), "tokens": {
            "bg_panel": panel, "border_accent": border, "text_primary": text,
            "subtitle_stroke_px": 3, "subtitle_box": False,
            "dim_background_alpha": .35, "corner_brackets": True,
        }}


PACKS = {pack.pack_id: pack for pack in (
    Preset("chalkboard", "손글씨 칠판", "E", "Jua", "lime"),
    Preset("cinematic_interview", "시네마틱 인터뷰", "E", "Pretendard", "orange"),
    Preset("color_showreel", "색면 쇼릴", "D", "BlackHanSans", "hot_pink"),
    Preset("dark_numbers", "어둠 속 숫자", "A", "BlackHanSans", "orange"),
    Preset("dark_tech_talk", "다크 테크 토크", "A", "NanumBarunGothic", "yellow"),
    Preset("quiet_editorial", "조용한 에디토리얼", "C", "Pretendard", "red"),
    Preset("glass_neon", "유리 네온", "B", "Pretendard", "cyan"),
    Preset("lime_contrast", "라임 고대비", "E", "BlackHanSans", "lime"),
    Preset("mascot_guide", "마스코트 안내", "D", "Jua", "cyan"),
    Preset("retro_pixel", "레트로 픽셀", "B", "BlackHanSans", "violet"),
    Preset("face_insert", "얼굴 + 끼워 넣기", "C", "NanumBarunGothic", "orange"),
    Preset("white_space_ui", "흰 여백 UI", "B", "NanumBarunGothic", "cyan"),
)}
DEFAULT = "dark_tech_talk"
# 목록에서 뺀 팩입니다. 이미 고른 프로젝트는 기본 팩으로 열리고, 직접 고른 색·글꼴·강조색은 그대로 둡니다.
RETIRED = {"scripture", "worship", "church_news"}


def resolve(selection: dict, color: str | None = None) -> Preset:
    pack_id = selection.get("pack_id", DEFAULT)
    if pack_id in RETIRED:
        pack_id = DEFAULT
    if pack_id not in PACKS:
        raise ProjectError("알 수 없는 EDIT 스타일 팩입니다.")
    base = PACKS[pack_id]
    # An explicit pack selects its full set. With no pack, honor the existing color preference.
    preset = Preset(pack_id, base.name_ko, selection.get("color_scheme", color if not selection and color else base.color_scheme),
                    selection.get("subtitle_font", base.subtitle_font),
                    selection.get("thumbnail_accent", base.thumbnail_accent))
    if (preset.color_scheme not in COLORS or preset.subtitle_font not in FONTS_BY_NAME
            or preset.thumbnail_accent not in ACCENTS):
        raise ProjectError("스타일 색 조합·강조색·글꼴을 확인해 주세요.")
    return preset


def font_path(name: str) -> Path:
    return FONTS / FONTS_BY_NAME[name][1]


def frame(path: Path, instant: float, destination: Path) -> None:
    ffmpeg("-ss", f"{instant:.3f}", "-i", path, "-frames:v", "1", "-update", "1", destination)


def paint_preview(frame: Image.Image, face: Image.Image | None, text: str, preset: Preset) -> Image.Image:
    width, height = 960, 540
    image = ImageOps.fit(frame.convert("RGB"), (width, height))
    image = Image.blend(image, Image.new("RGB", image.size, "#111015"), .35)
    draw = ImageDraw.Draw(image)
    _, panel, border, ink = COLORS[preset.color_scheme]
    font = font_path(preset.subtitle_font)
    if face is not None:
        pip = ImageOps.fit(face.convert("RGB"), (192, 130))
        draw.rectangle((25, 345, 221, 479), fill=border)
        image.paste(pip, (27, 347))
    draw.rounded_rectangle((24, 22, 490, 77), 10, fill=panel, outline=border, width=2)
    draw.text((43, 50), preset.name_ko, font=ImageFont.truetype(str(font), 29), fill=ink, anchor="lm")
    draw.rectangle((330, 164, 892, 275), fill=panel)
    for x, y, dx, dy in ((330, 164, 1, 1), (892, 164, -1, 1), (330, 275, 1, -1), (892, 275, -1, -1)):
        draw.line((x + dx * 22, y, x, y, x, y + dy * 22), fill=border, width=4)
    draw.text((610, 219), text[:17], font=ImageFont.truetype(str(font), 35), fill=border, anchor="mm")
    draw.text((480, 501), text[:34], font=ImageFont.truetype(str(font), 32), fill="white",
              stroke_fill="black", stroke_width=3, anchor="mm")
    return image


def recommend(raw: Path, face: Path | None, sample: str, work: Path, scratch: Path) -> list[str]:
    main_image = scratch / "style-source.png"
    frame(raw, .1, main_image)
    with Image.open(main_image) as handle:
        primary = blur_still(ImageOps.exif_transpose(handle).convert("RGB"), scratch)
    primary.save(work / "02_style_frame.jpg", quality=90)
    face_image = None
    if face:
        face_path = scratch / "style-face.png"
        frame(face, .1, face_path)
        with Image.open(face_path) as handle:
            face_image = blur_still(handle.convert("RGB"), scratch)
        face_image.save(work / "02_style_face.jpg", quality=90)
    brightness = ImageStat.Stat(primary.convert("L")).mean[0]
    keys = (DEFAULT, "dark_numbers", "glass_neon") if brightness < 105 else (
        "white_space_ui", "quiet_editorial", "cinematic_interview" if face else "glass_neon")
    for key in keys:
        paint_preview(primary, face_image, sample, PACKS[key]).save(work / f"style-{key}.jpg", quality=89)
    atomic_text(work / "02_style_recommendations.json", json_text({"recommended": list(keys), "sample": sample[:34]}))
    return list(keys)
