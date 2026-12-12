"""Project-local handoff from the approved EDIT timeline to the editorial writer."""

from pathlib import Path
import json

from speedcut.pipeline.s02_transcribe import glossary
from speedcut.project import Project, ProjectError, atomic_text, data_hash, json_text, speedcut_home
from speedcut.subs import timecode

TIMELINE = "06_edit_timeline.json"
PACKAGE_INPUT = "11_package_input.json"


def read(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ProjectError(f"{path.name}에 JSON 객체가 필요합니다.")
    return data


def cue_rows(document: dict) -> list[dict]:
    subtitles = document["subtitles"]
    return [{
        "id": row["sub_id"], "start": row["output_start"], "end": row["output_end"], "text": row["text"],
        "previous": subtitles[index - 1]["text"] if index else None,
        "next": subtitles[index + 1]["text"] if index + 1 < len(subtitles) else None,
    } for index, row in enumerate(subtitles)]


def chapter_rows(document: dict) -> list[dict]:
    return [{"id": index, "start": row["output_start"], "timecode": timecode(row["output_start"], "."),
             "context": row["title"]} for index, row in enumerate(document["chapters"], 1)]


def cue_hash(rows: list[dict]) -> str:
    return data_hash([[row[key] for key in ("id", "start", "end", "text")] for row in rows])


def package_hash(document: dict) -> str:
    return data_hash([document["total_output_duration_sec"], chapter_rows(document)])


def export(project: Project, *, package: bool) -> Path:
    with project.locked():
        path = project.work / TIMELINE
        if not path.is_file():
            raise ProjectError("가편집 또는 본편 타임라인을 먼저 만들어 주세요.")
        doc = read(path)
        rows = cue_rows(doc)
        if package:
            transcript = project.work / "02_transcript_compact.txt"
            note = speedcut_home() / "user_memory" / "my_style_note.md"
            chapters = chapter_rows(doc)
            payload = {
                "source_hash": package_hash(doc),
                "duration_sec": doc["total_output_duration_sec"],
                "transcript": transcript.read_text(encoding="utf-8") if transcript.is_file() else "",
                "chapters": chapters, "style": doc["style"],
                "style_note": note.read_text(encoding="utf-8") if note.is_file() else "",
                "input_format": {
                    "source_hash": package_hash(doc),
                    "titles": ["제목 1", "제목 2", "제목 3"], "description": "설명",
                    "chapters": [{"id": row["id"], "title": "작성한 챕터 제목"} for row in chapters],
                    "thumbnails": [{"lead": "흰색 문구", "accent": "강조 문구", "score": 90}],
                    "hashtags": ["#편집"],
                },
                "requirements": ["제목 3개", "챕터 id 유지", "썸네일 문구 10개와 0~100 점수"],
            }
            output = project.work / "11_package_context.json"
        else:
            transcript_path = project.work / "02_transcript.json"
            hints = read(transcript_path).get("glossary_hints", []) if transcript_path.is_file() else []
            payload = {
                "source_hash": cue_hash(rows), "language": "ko", "cues": rows,
                "glossary": list(dict.fromkeys([*glossary(speedcut_home() / "user_memory" / "glossary.json", None), *hints])),
                "terms": {"가편집": {"en": "rough cut", "ja": "仮編集"}},
                "input_format": {"source_hash": cue_hash(rows), "source_language": "ko", "language": "en 또는 ja",
                                 "cues": [{**{k: r[k] for k in ("id", "start", "end")}, "text": "번역"}
                                          for r in rows[:1]]},
            }
            output = project.work / "cues_ko.json"
        atomic_text(output, json_text(payload))
        return output


def preview_frame(project: Project, document: dict, instant: float, output: Path, *, size: tuple[int, int]) -> dict:
    """Take a source-only still, applying the privacy mask before it can reach thumbnails."""
    from tempfile import TemporaryDirectory

    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    from speedcut.edit import style

    with TemporaryDirectory(dir=output.parent) as directory:
        clip = next(clip for clip in document["clips"] if clip["output_start"] <= instant < clip["output_end"])
        source = project.asset(clip["source"])
        from speedcut.media import probe

        if any(stream["codec_type"] == "video" for stream in probe(source)["streams"]):
            when = clip["source_start"] + instant - clip["output_start"]
            original = Path(directory) / "source.png"
            style.frame(source, when, original)
            with Image.open(original) as raw:
                frame = raw.convert("RGB")
            for row in document["blur_masks"]:
                if row["output_start"] <= instant < row["output_end"]:
                    box = tuple(round(value * frame.size[i % 2]) for i, value in enumerate(row["bbox_norm"]))
                    if box[0] < box[2] and box[1] < box[3]:
                        frame.paste(frame.crop(box).filter(ImageFilter.GaussianBlur(max(16, frame.height / 21))), box[:2])
            frame = ImageOps.pad(frame, size, color="#171519")
        else:
            frame = Image.new("RGB", size, "#171519")
            draw = ImageDraw.Draw(frame)
            for n in range(41):
                center = size[1] // 2
                height = 8 + ((n * 47 + n*n) % 91)
                x = int(size[0] * (.14 + .018 * n))
                draw.line((x, center-height, x, center+height), fill="#ded1b0", width=3)
        frame.save(output)
    return {"layer": "source_before_overlays", "burned_subtitles": 0,
            "output_time": round(instant, 4), "file": output.name}


RECEIPT = "11_editorial_receipt.json"


def normalized(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def same_speech(rows: list, approved: list) -> bool:
    return (len(rows) == len(approved) and
            all(normalized(a["text"]) == normalized(b["text"]) for a, b in zip(rows, approved, strict=True)))
