"""Whisper transcript contract and the compact review view."""

from difflib import SequenceMatcher
import json
from pathlib import Path

from speedcut.edit.cuts import token
from speedcut.stt import Transcript, Word
from speedcut.subs import timecode


def glossary(path: Path, extra: str | None) -> list[str]:
    entries = []
    if path.is_file():
        source = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(source, dict):
            source = source.get("terms", list(source))
        if isinstance(source, list):
            for item in source:
                if isinstance(item, dict):
                    item = item.get("term") or item.get("name")
                if isinstance(item, str) and item.strip():
                    entries.append(item.strip())
    if extra:
        entries.extend(part.strip() for part in extra.split(",") if part.strip())
    return list(dict.fromkeys(entries))


def contract(transcript: Transcript, model: str, hints: list[str]) -> dict:
    segments = [{
        "seg_id": f"S{index:03d}", **segment, "words": [],
    } for index, segment in enumerate(transcript.segments, 1)]
    segment_index = 0
    for index, word in enumerate(transcript.words, 1):
        while (segment_index + 1 < len(segments)
               and (word.start + word.end) / 2 > segments[segment_index]["end"] + 1e-5):
            segment_index += 1
        segments[segment_index]["words"].append({
            "w_id": f"W{index:04d}", "word": word.w.strip(),
            "start": word.start, "end": word.end, "prob": word.prob,
        })
    return {"model": f"faster-whisper-{Path(model).name}", "language": "ko",
            "glossary_hints": hints, "segments": segments}


def unpack(data: dict) -> Transcript:
    segments = data["segments"]
    return Transcript(
        [Word(item["word"], item["start"], item["end"], item["prob"])
         for segment in segments for item in segment["words"]],
        [{field: segment[field] for field in ("start", "end", "text")} for segment in segments],
    )


def compact(data: dict) -> str:
    return "".join(
        f"{timecode(row['start'], '.')}-{timecode(row['end'], '.')}\t{row['text']}\n"
        for row in data["segments"]
    )


def hint_issues(transcript: Transcript, hints: list[str]) -> list[dict]:
    words = [(token(word.w), word.start) for word in transcript.words if token(word.w)]
    joined = "".join(word for word, _ in words)
    result = []
    for term in hints:
        expected = token(term)
        if len(expected) < 2 or expected in joined:
            continue
        possibilities = []
        for index, (word, start) in enumerate(words):
            for last in range(index + 1, min(len(words), index + 4) + 1):
                actual = "".join(part for part, _ in words[index:last])
                if not max(2, len(expected) - 2) <= len(actual) <= len(expected) + 2:
                    continue
                score = SequenceMatcher(None, expected, actual, autojunk=False).ratio()
                if score >= 0.60:
                    possibilities.append((score, start, actual))
        if possibilities:
            score, at, actual = max(possibilities)
            result.append({"term": term, "heard": actual, "similarity": round(score, 3),
                           "timecode": at})
    return result
