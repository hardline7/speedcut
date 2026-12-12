"""Opening titles shared by the animation brief and the Concat composition."""

from dataclasses import dataclass

from speedcut.film import lemo, style_names


@dataclass(frozen=True)
class Opening:
    colors: tuple[str, str]
    y: float  # first line center, relative to the center of the canvas
    size: float  # maximum font size as a fraction of canvas height
    stroke: str
    backdrop: str


DEFAULT = Opening(("#ffffff", "#ffd33f"), -.36, .059, "#11131a", "첫 장면의 명암으로 제목에 대비를 줍니다.")
NEWS = Opening(("#ffffff", "#b9dcff"), -.32, .054, "#172942", "보도 자료의 핵심 장면과 출처를 보여 줍니다.")
DATA = Opening(("#effffa", "#77f5c4"), -.19, .055, "#142d2d", "대표 수치나 비교 도해를 첫 프레임부터 보여 줍니다.")
SCREEN = Opening(("#182644", "#1f49a0"), -.36, .055, "#f7faff", "밝은 인터페이스의 제목 자리 아래에 핵심 동작을 보여 줍니다.")
PAPER = Opening(("#252225", "#a53349"), -.30, .058, "#fff3df", "밝은 종이나 삽화 위에 제목을 두고 그림의 중요한 부분을 살립니다.")
POSTER = Opening(("#fff6eb", "#ff8d79"), -.05, .063, "#392536", "스타일의 대담한 색면이나 도형을 첫 프레임에 사용합니다.")
FILM = Opening(("#fff5e4", "#ffcbab"), .10, .051, "#2a1f23", "피사체를 상단에 두고 제목 자리의 밝기만 조절합니다.")
TECH = Opening(("#ffffff", "#c2b5ff"), -.33, .054, "#171b35", "핵심 부품이나 움직이는 선을 배경에 배치합니다.")

BY_STYLE = {
    "caption-news": NEWS,
    "news-package": NEWS,
    "visual-investigation": DATA,
    "living-screencast": SCREEN,
}
BY_CATEGORY = {
    "Instruments & Evidence": TECH, "Graphic & Type": POSTER, "Film & Tape": FILM,
    "Line Diagrams": SCREEN, "3D & Miniature": POSTER, "Edit & Documentary": FILM,
    "Cartoons": POSTER, "Sketch & Board": PAPER, "Light & Lines": TECH,
    "Screens & Interfaces": SCREEN, "Data & Maps": DATA, "Painting & Illustration": PAPER,
    "Games": POSTER, "Traditional Crafts": PAPER, "Print & Printmaking": PAPER,
}


def for_style(style: str) -> Opening:
    if not style:
        return DEFAULT
    if style in BY_STYLE:
        return BY_STYLE[style]
    category = next((row["category"] for row in lemo.styles() if row["slug"] == style), None)
    return next((profile for key, profile in BY_CATEGORY.items() if style_names.CATEGORIES[key] == category), DEFAULT)
