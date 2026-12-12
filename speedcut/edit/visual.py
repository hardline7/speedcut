"""Source-clock OCR and lower-left motion analysis. Persist only masked OCR records."""

from collections import defaultdict
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from speedcut.core.profile import measured
from speedcut.media import ffmpeg, run
from speedcut.project import ProjectError, speedcut_home

PATTERNS = (
    ("email", re.compile(r"[\w.+-]+\s*@\s*[\w-]+(?:\s*\.\s*[\w-]+)+", re.I)),
    ("token", re.compile(r"(?:sk[-_][A-Za-z0-9_-]{12,}|(?:api.?key|token)\s*[:=]\s*\S{10,})", re.I)),
    ("phone", re.compile(r"(?<!\d)(?:\+?82[-. ]?)?(?:\(?0?1[016789]\)?|0[2-6]\d?)[-. ]\d{3,4}[-. ]\d{4}(?!\d)")),
    ("account", re.compile(r"(?:계좌|account)\s*[:：]?\s*[0-9][0-9 -]{7,23}", re.I)),
    ("name", re.compile(r"(?:이름|성명|name)\s*[:：]\s*(?:[가-힣]{2,5}|[A-Z][a-z]+ [A-Z][a-z]+)")),
)
PIP_REGION = (.02, .63, .29, .89)
PIP_FPS = 5


def pii_kind(text: str) -> str | None:
    return next((kind for kind, pattern in PATTERNS if pattern.search(text)), None)


@measured("model", "RapidOCR load")
def _rapid():
    from rapidocr_onnxruntime import RapidOCR

    model = speedcut_home() / "user_memory/models/korean_ocr.onnx"
    lexicon = model.with_suffix(".txt")
    options = {"intra_op_num_threads": 2, "inter_op_num_threads": 1}
    engine = RapidOCR(**options)
    korean = RapidOCR(**options, rec_model_path=str(model), rec_keys_path=str(lexicon)
                     ) if model.is_file() and lexicon.is_file() else None

    def scan(path: Path):
        rows, _ = engine(str(path))
        detections = list(rows or [])
        if korean:
            translations, _ = korean(str(path))
            for row in translations or []:
                if pii_kind(row[1]) and not any(pii_kind(old[1]) == pii_kind(row[1])
                        and np.max(np.abs(np.asarray(old[0]) - row[0])) < 12 for old in detections):
                    detections.append(row)
        return detections
    return scan


def _vision(path: Path):
    if not shutil.which("swift"):
        raise ProjectError("RapidOCR을 로드할 수 없고 macOS Vision도 사용할 수 없습니다.")
    script = '''
import AppKit
import Vision
import Foundation
let url = URL(fileURLWithPath: CommandLine.arguments[1])
let request = VNRecognizeTextRequest()
request.recognitionLanguages = ["ko-KR", "en-US"]
request.recognitionLevel = .accurate
try VNImageRequestHandler(url: url).perform([request])
let output: [[Any]] = (request.results ?? []).compactMap { row in
    guard let candidate = row.topCandidates(1).first else { return nil }
    let b = row.boundingBox
    return [[[b.minX, 1-b.maxY], [b.maxX, 1-b.maxY],
             [b.maxX, 1-b.minY], [b.minX, 1-b.minY]], candidate.string, candidate.confidence]
}
let bytes = try JSONSerialization.data(withJSONObject: output)
FileHandle.standardOutput.write(bytes)
'''
    import json
    with NamedTemporaryFile(suffix=".swift", dir=path.parent) as source:
        source.write(script.encode())
        source.flush()
        return json.loads(run("swift", source.name, path).stdout)


def _bbox(points, width, height, normalized=False):
    xs, ys = zip(*points)
    if not normalized:
        xs = [x / width for x in xs]
        ys = [y / height for y in ys]
    return [max(0, min(xs)), max(0, min(ys)), min(1, max(xs)), min(1, max(ys))]


def _margin(box, size):
    dx, dy = (12 / dimension for dimension in size)
    x0, y0, x1, y1 = box
    return [max(0., x0 - dx), max(0., y0 - dy), min(1., x1 + dx), min(1., y1 + dy)]


def ocr(source: Path, scratch: Path, sample_dir: Path, size: tuple[int, int], duration: float) -> dict:
    sample_dir.mkdir(parents=True, exist_ok=True)
    output = scratch / "ocr"
    output.mkdir()
    ffmpeg("-i", source, "-vf", "fps=1:start_time=0:round=up,scale='min(1280,iw)':-2",
           "-start_number", "0", output / "%06d.png")
    method = "RapidOCR"
    try:
        scan = _rapid()
    except (ImportError, OSError, RuntimeError, ValueError):
        method, scan = "macOS Vision", _vision
    sightings = defaultdict(list)
    frames = sorted(output.glob("*.png"))
    for image in frames:
        at = int(image.stem)
        with Image.open(image) as picture:
            found = []
            for polygon, value, score in scan(image):
                kind = pii_kind(value)
                if kind and score >= .40:
                    box = _bbox(polygon, *picture.size, normalized=method != "RapidOCR")
                    if box[2] > box[0] and box[3] > box[1]:
                        found.append((kind, box))
            if not found:
                continue
            preview = picture.convert("RGB")
            for kind, box in found:
                padded = _margin(box, size)
                pixels = tuple(round(coord * preview.size[i % 2]) for i, coord in enumerate(padded))
                preview.paste(preview.crop(pixels).filter(ImageFilter.GaussianBlur(24)), pixels[:2])
                ImageDraw.Draw(preview).rectangle(pixels, outline="#f5b82e", width=2)
                sightings[kind].append((at, box))
            preview.thumbnail((768, 512))
            preview.save(sample_dir / f"{at:06d}.jpg", quality=88)
    masks = []
    for kind, rows in sightings.items():
        for at, bbox in rows:
            # Pad on both temporal ends; adjacent sightings form one continuous mask.
            earlier = next((row for row in reversed(masks) if row["pii_type"] == kind
                            and row["source_end"] >= at - .5
                            and max(abs(a - b) for a, b in zip(bbox, row["detected_bbox_norm"])) < .045), None)
            if earlier:
                bbox = [min(bbox[0], earlier["detected_bbox_norm"][0]), min(bbox[1], earlier["detected_bbox_norm"][1]),
                        max(bbox[2], earlier["detected_bbox_norm"][2]), max(bbox[3], earlier["detected_bbox_norm"][3])]
                earlier.update(source_end=min(duration, at + 1.), bbox_norm=_margin(bbox, size), detected_bbox_norm=bbox)
            else:
                masks.append({"source_start": max(0., at - 1.), "source_end": min(duration, at + 1.),
                              "bbox_norm": _margin(bbox, size), "detected_bbox_norm": bbox, "pii_type": kind,
                              "detected_text_masked": f"[{kind} 마스킹]", "confirmed_by_user": False,
                              "evidence": f"work/ocr_review/{at:06d}.jpg"})
    return {"backend": method, "sample_fps": 1, "frames": len(frames), "masks": masks}


def blur_still(picture: Image.Image, scratch: Path) -> Image.Image:
    """Mask a representative still before offering it to the local dashboard."""
    path = scratch / "privacy-still.png"
    picture.save(path)
    try:
        scan = _rapid()
        method = "rapid"
    except (ImportError, OSError, RuntimeError, ValueError):
        scan, method = _vision, "vision"
    for polygon, text, _ in scan(path):
        if pii_kind(text):
            box = _margin(_bbox(polygon, *picture.size, normalized=method == "vision"), picture.size)
            pixels = tuple(round(value * picture.size[index % 2]) for index, value in enumerate(box))
            picture.paste(picture.crop(pixels).filter(ImageFilter.GaussianBlur(24)), pixels[:2])
    return picture


def changes(source: Path, duration: float) -> list[dict]:
    width, height = 96, 54
    raw = ffmpeg("-i", source, "-vf", f"fps={PIP_FPS},scale={width}:{height}", "-pix_fmt", "rgb24",
                 "-f", "rawvideo", "pipe:1").stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)
    x0, y0, x1, y1 = PIP_REGION
    patch = frames[:, round(y0 * height):round(y1 * height), round(x0 * width):round(x1 * width)]
    ratios = (np.abs(np.diff(patch.astype(np.int16), axis=0)) > 24).mean(axis=(1, 2, 3))
    spans = []
    for index, ratio in enumerate(ratios, 1):
        if ratio < .23:
            continue
        start, end = max(0., (index - 1) / PIP_FPS), min(duration, (index + 1) / PIP_FPS)
        if spans and start <= spans[-1]["source_end"] + .21:
            spans[-1]["source_end"] = end
        else:
            spans.append({"source_start": start, "source_end": end})
    return spans


def ocr_identity() -> list:
    model = speedcut_home() / "user_memory/models/korean_ocr.onnx"
    return [(part.name, part.stat().st_mtime_ns) for part in (model, model.with_suffix(".txt")) if part.is_file()]


def install_korean(source: Path | None = None) -> None:
    from tempfile import TemporaryDirectory
    from urllib.request import urlopen

    from speedcut.project import file_hash

    base = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0"
    assets = {
        "korean_ocr.onnx": ("onnx/PP-OCRv4/rec/korean_PP-OCRv4_rec_mobile.onnx",
                            "ab151ba9065eccd98f884cf4d927db091be86137276392072edd4f9d43ad7426"),
        "korean_ocr.txt": ("paddle/PP-OCRv4/rec/korean_PP-OCRv4_rec_mobile/korean_dict.txt",
                           "aa1fdc8ae8f7cd40a0ec4edb472eb0421e11427e6ccfee9915440742c18b0a20"),
    }
    root = speedcut_home() / "user_memory/models"
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as work:
        for name, (artifact, digest) in assets.items():
            staged = Path(work) / name
            if source:
                shutil.copyfile(source / name, staged)
            else:
                with urlopen(f"{base}/{artifact}", timeout=60) as result, staged.open("wb") as file:
                    shutil.copyfileobj(result, file)
            if file_hash(staged) != digest:
                raise ProjectError("한국어 RapidOCR 모델의 SHA-256을 확인해 주세요.")
        for name in assets:
            (Path(work) / name).replace(root / name)
