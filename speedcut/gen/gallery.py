"""Render contact-sheet source previews using the production template clock."""
from pathlib import Path
from tempfile import TemporaryDirectory

from speedcut.gen.beats import Slice
from speedcut.media import ffmpeg
from speedcut.motion import beats, renderer
from speedcut.project import ENGINE, atomic_text, data_hash, json_text

GALLERY = ENGINE / "speedcut" / "motion" / "templates" / "_gallery"
DEMO = {
    "title": {"headline": "작은 변화, 큰 차이", "sub": "단축키부터 시작하기"},
    "bullets": {"heading": "세 가지 기억하기", "items": ["이름을 찾기", "범위를 고르기", "한 번 더 써 보기"]},
    "number": {"value": "30분", "label": "매일 아낀 시간"},
    "quote": {"text": "반복은 기억보다 빠릅니다.", "by": "스피드컷"},
    "hook": {"line": "아직도 마우스로 찾으세요?", "emphasis": "마우스"},
    "kinetic": {"word": "바로 검색", "line": "손이 먼저 기억합니다."},
    "rank": {"rank": 1, "title": "빠른 검색", "keys": ["⌘", "Space"]},
    "compare": {"left": {"label": "마우스", "note": "메뉴 탐색"}, "right": {"label": "단축키", "note": "즉시 실행"}, "winner": "right"},
    "checklist": {"items": ["하나만 선택", "열 번 반복", "내일 하나 더"]},
    "chart_bar": {"bars": [{"label": "전", "value": 45}, {"label": "후", "value": 12}], "unit": "초", "highlight": "후"},
    "chart_line": {"points": [{"label": "월", "value": 4}, {"label": "화", "value": 6}, {"label": "수", "value": 9}]},
    "timeline": {"heading": "오전 루틴", "entries": ["받은 편지함", "작업 시작", "검토"]},
    "steps": {"heading": "세 번의 입력", "items": ["검색 열기", "이름 입력", "실행"]},
    "media": {"caption_box": "이미지와 영상 소재"},
    "screen_focus": {"title": "화면 속 핵심만 확대"},
    "split": {"title": "한 화면, 두 단서", "caption": "소재와 설명을 함께 봅니다."},
    "icon_burst": {"title": "오늘 배운 한 가지"},
    "cta": {"line": "다음 편도 함께", "action": "팔로우"},
    "loop_end": {"line": "다시 첫 질문으로"},
}


def generate(root: Path, profiles: list[str]) -> None:
    palette = renderer.PALETTES["A"]
    root.mkdir(parents=True, exist_ok=True)
    revision = data_hash([DEMO, *(path.read_text(encoding="utf-8") for path in
                                 (beats.CSS_PATH, beats.CLOCK_PATH, Path(beats.__file__)))])
    for mode in profiles:
        folder = root / mode
        folder.mkdir(exist_ok=True)
        size = (540, 960) if mode == "shorts" else (960, 540)
        marker = folder / ".revision"
        if (marker.is_file() and marker.read_text(encoding="utf-8") == revision and
                all((folder / f"{name}.{suffix}").is_file() for name in DEMO for suffix in ("png", "mp4"))):
            continue
        metrics = []
        with TemporaryDirectory(prefix="preview-", dir=root, ignore_cleanup_errors=True) as directory:
            scratch = Path(directory)
            for name, data in DEMO.items():
                html = beats.body([Slice(0, 48, "", name, data, None, None)], 24, None, {},
                                  "아직도 마우스로 찾으세요?", portrait_safe=mode == "shorts")
                css = renderer.stylesheet(palette, authored=True)
                video = scratch / f"{name}.mp4"
                rendered = renderer.capture_scene(video, html, css, 24, 48, revision,
                                              canvas=palette.bg, size=size, temporary=scratch)
                metrics.extend(rendered.layout_metrics)
                image = scratch / f"{name}.png"
                ffmpeg("-ss", "0.7", "-i", video, "-frames:v", "1", image)
                video.replace(folder / video.name)
                image.replace(folder / image.name)
                print(f"{mode} · {name}", flush=True)
        atomic_text(folder / "layout.json", json_text(metrics))
        atomic_text(marker, revision)
    atomic_text(root / "index.json", json_text({
        "templates": list(DEMO),
        "profiles": sorted(folder.name for folder in root.iterdir()
                           if folder.is_dir() and folder.name in {"shorts", "longform"}
                           and (folder / ".revision").is_file()
                           and (folder / ".revision").read_text(encoding="utf-8") == revision),
    }))
