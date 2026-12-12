"""Balance subtitle lines before the renderer applies its own wrapping."""

from collections.abc import Callable
import re

from PIL import ImageFont

from speedcut.project import FONTS

CONCAT_SIZE = .0375
SAFE_WIDTH = .82


def balanced_lines(text: str, limit: float, measure: Callable[[str], float]) -> list[str]:
    text = " ".join(text.split())
    if not text:
        return []
    if measure(text) <= limit:
        return [text]

    stops = {0, len(text)}
    words = list(re.finditer(r"\S+", text))
    for word in words:
        stops.add(word.end())
        if measure(word.group()) > limit:
            stops.update(range(word.start() + 1, word.end()))

    score, lines = _wrap(text, stops, limit, measure)
    if score[1]:
        # A long Korean compound can share the next line with a short trailing word.
        extra = {pos for word in words if re.fullmatch(r"[가-힣]{4,}", word.group())
                 for pos in range(word.start() + 2, word.end() - 1)}
        alternative, revised = _wrap(text, stops | extra, limit, measure)
        if alternative[:2] < score[:2]:
            return revised
    return lines


def _wrap(text, stops, limit, measure):
    stops = sorted(stops)
    best = {len(text): ((0, 0, 0.), [])}
    for i in range(len(stops) - 2, -1, -1):
        start = stops[i]
        alternatives = []
        for stop in stops[i + 1:]:
            line = text[start:stop].strip()
            width = measure(line)
            # A single glyph can still be shown if a caller requests an unusually narrow box.
            if width > limit and len(line) > 1:
                break
            if stop not in best:
                continue
            (rows, short, slack), later = best[stop]
            count = len(re.sub(r"[^\w]", "", line))
            score = (rows + 1, short + int(count <= 3), slack + (limit - width) ** 2)
            alternatives.append((score, [line, *later]))
        if alternatives:
            best[start] = min(alternatives, key=lambda value: value[0])
    return best[0]


def concat_cues(rows: list[dict], width: int, height: int, fps: int) -> list[dict]:
    font = ImageFont.truetype(str(FONTS / "NanumBarunGothic.ttf"), round(height * CONCAT_SIZE))
    result = []
    for row in rows:
        lines = balanced_lines(row["text"], width * SAFE_WIDTH, font.getlength)
        if not lines:
            continue
        blocks = ["\n".join(lines[index:index + 2]) for index in range(0, len(lines), 2)]
        start, end = row["start"], row["end"]
        if len(blocks) == 1:
            result.append({**row, "text": blocks[0]})
            continue
        anchor, last = round(start * fps), round(end * fps)
        first = anchor
        if last - first < len(blocks):
            result.append({**row, "text": "\n".join(lines)})
            continue
        weights = [len(block) for block in blocks]
        total = sum(weights)
        elapsed = 0
        for index, (block, weight) in enumerate(zip(blocks, weights, strict=True)):
            elapsed += weight
            ideal = round(anchor + (last - anchor) * elapsed / total)
            remaining = len(blocks) - index - 1
            stop = min(last - remaining, max(first + 1, ideal))
            stop_time = end if remaining == 0 else stop / fps
            result.append({**row, "start": start, "end": stop_time, "text": block})
            first, start = stop, stop_time
    return result
