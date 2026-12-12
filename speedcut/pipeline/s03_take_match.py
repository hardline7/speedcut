"""Rank possible recordings of each script line; only explicit choices are applied."""

from difflib import SequenceMatcher
from pathlib import Path
import re

from speedcut.edit.cuts import FILLERS, token
from speedcut.stt import Transcript, Word

MIN_SCORE = 0.42


def script_lines(path: Path | None) -> list[tuple[int, str]]:
    if path is None:
        return []
    return [(index, text) for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if (text := line.strip()) and not text.startswith(("<!--", "```")) and token(text)]


def match(lines: list[tuple[int, str]], transcript: Transcript, decisions: dict) -> dict:
    markers = [sentence for segment in transcript.segments for sentence in _sentences(segment, transcript.words)]
    result = []
    for number, line in lines:
        expected = token(line)
        candidates = []
        for index, (start, _, _) in enumerate(markers):
            text = ""
            for end_at in range(index, min(len(markers), index + 3)):
                _, end, piece = markers[end_at]
                text += " " + piece
                candidate = token(text)
                if not candidate or len(candidate) > len(expected) * 2.0 + 4:
                    break
                a, b = set(re.findall(r"\w+", line)), set(re.findall(r"\w+", text))
                overlap = len(a & b) / max(1, len(a | b))
                score = 0.85 * SequenceMatcher(None, expected, candidate, autojunk=False).ratio() + 0.15 * overlap
                if score >= MIN_SCORE:
                    stumbles = sum(token(word.w) in FILLERS
                                   for word in transcript.words if start <= word.start < end)
                    candidates.append({
                        "take_id": f"T{index + 1}_{end_at + 1}", "start": start, "end": end,
                        "similarity": round(score, 4), "stumble_count": stumbles,
                        "speech_clarity": round(_clarity(transcript.words, start, end), 3),
                        "duration_sec": round(end - start, 3),
                    })
        best = []
        for item in sorted(candidates, key=lambda take: (
            -take["similarity"], take["stumble_count"], -take["speech_clarity"], take["start"],
        )):
            if not any(_overlap(item, other) > 0.65 for other in best):
                best.append(item)
            if len(best) == 3:
                break
        for index, item in enumerate(best):
            item["recommended"] = index == 0
        decision = decisions.get(str(number), {})
        choice = None
        if decision.get("text") == line:
            choice = decision.get("choice")
            if choice != "KEEP" and not any(
                item["take_id"] == choice and item["start"] == decision.get("start")
                and item["end"] == decision.get("end") for item in best
            ):
                choice = None
        result.append({
            "line_no": number, "script_text": line, "candidates": best,
            "selected_take_id": choice if choice != "KEEP" else None,
            "confirmed": choice is not None,
        })
    return {"script_lines": result}


def _sentences(segment: dict, words: list[Word]) -> list[tuple[float, float, str]]:
    selected = [word for word in words if segment["start"] <= (word.start + word.end) / 2 <= segment["end"]]
    parts = []
    buffer = []
    for word in selected:
        buffer.append(word)
        if word.w.strip().endswith((".", "!", "?", "。")):
            parts.append((buffer[0].start, word.end, " ".join(item.w.strip() for item in buffer)))
            buffer = []
    if buffer:
        parts.append((buffer[0].start, buffer[-1].end, " ".join(item.w.strip() for item in buffer)))
    return parts or [(segment["start"], segment["end"], segment["text"])]


def _clarity(words: list[Word], start: float, end: float) -> float:
    values = [word.prob for word in words if start <= word.start < end]
    return sum(values) / len(values) if values else 0.0


def _overlap(a: dict, b: dict) -> float:
    common = min(a["end"], b["end"]) - max(a["start"], b["start"])
    return common / max(1e-6, min(a["end"] - a["start"], b["end"] - b["start"]))
