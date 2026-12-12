"""YouTube metadata rules shared by upload, publication and the dashboard."""

from functools import lru_cache
import math
import re

from speedcut.media import probe
from speedcut.project import ProjectError
from speedcut.film.ranking import MAX_ITEMS as MAX_RANK_ITEMS

SHORTS = re.compile(r"(?<![\w])#?shorts(?![\w])", re.I)
TIMESTAMP = re.compile(r"^(\d{1,3}(?::\d{2}){1,2})\s+(\S.*)$")
SRT = re.compile(r"^(\d{2}:\d{2}:\d{2})[,.]\d{3}\s+-->\s+(\d{2}:\d{2}:\d{2})[,.]\d{3}[^\n]*\n([^\n]+)", re.M)


def plain(value, limit):
    return " ".join(re.sub(r"[<>\x00-\x1f]+", " ", str(value or "")).split())[:limit].strip()


def description(value):
    text = re.sub(r"[<>\x00]", "", str(value or "")).strip()
    return text.encode("utf-8")[:5000].decode("utf-8", "ignore").rstrip()


def tag_length(tags):
    return sum(len(tag) + 2 * (" " in tag) for tag in tags) + max(0, len(tags) - 1)


def tags(values):
    found, seen = [], set()
    for value in values:
        tag = plain(value, 100).strip("# ,")
        key = tag.casefold()
        if not key or (len(tag) == 1 and ord(tag) <= 255) or key in seen or tag_length([*found, tag]) > 500:
            continue
        found.append(tag)
        seen.add(key)
        if len(found) == 15:
            break
    return found


def time_seconds(value):
    parts = [int(part) for part in value.split(":")]
    return sum(part * 60 ** index for index, part in enumerate(reversed(parts)))


@lru_cache(maxsize=128)
def _video(path, modified, size):
    try:
        data = probe(path)
        stream = next(row for row in data["streams"] if row.get("codec_type") == "video")
        duration = float(data["format"]["duration"])
        if math.isfinite(duration) and duration > 0:
            return duration, stream["height"] >= stream["width"]
    except (ProjectError, KeyError, ValueError, StopIteration):
        pass
    return None, None


def _subtitle(project):
    path = project.output / "final.srt"
    try:
        if path.stat().st_size > 2_000_000:
            return b"", []
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except (OSError, UnicodeError):
        return b"", []
    cues = [(time_seconds(start), plain(label, 65)) for start, end, label in SRT.findall(text)
            if time_seconds(end) >= time_seconds(start)]
    return (raw, cues) if cues else (b"", [])


def context(project, info, copy):
    brief, script = info["brief"], info["script"]
    video = project.output / "final.mp4"
    duration, vertical = None, None
    if video.is_file():
        stat = video.stat()
        duration, vertical = _video(str(video), stat.st_mtime_ns, stat.st_size)
    if vertical is None:
        vertical = brief.get("aspect", "9:16") == "9:16"
    shorts = vertical and (duration or brief.get("seconds") or 60) <= 180
    raw, cues = _subtitle(project)
    if brief.get("ranking"):
        cues = [(at, f"{label.split('위', 1)[0]}위 공개") for at, label in cues
                if re.match(rf"^[1-{MAX_RANK_ITEMS}]위\b", label)]
    possible_keywords = [copy.get("primary_keyword"), *(script.get("keywords") or []), brief.get("title")]
    primary = next((plain(word, 30).strip(" ?,!·") for word in possible_keywords if word), "")
    if not copy.get("primary_keyword") and primary == plain(brief.get("title"), 30).strip(" ?,!·"):
        primary = re.split(r"[,!?…]|\s[|–—]", primary, maxsplit=1)[0].strip()
    return {"duration": duration, "shorts": shorts, "keyword": primary, "cues": cues, "caption": raw}


def title(value, keyword, shorts, *, improve=False, ensure_keyword=False):
    value = plain(value, 100)
    if (improve or ensure_keyword) and keyword and not 0 <= value.casefold().find(keyword.casefold()) < 30:
        value = f"{keyword} | {value}"
    suffix = " | Shorts" if shorts and not SHORTS.search(value) else ""
    limit = (70 if improve else 100) - len(suffix)
    value = value[:limit].rstrip(" ,|·-")
    if shorts and not suffix and not SHORTS.search(value):
        suffix = " | Shorts"
        value = value[:limit - len(suffix)].rstrip(" ,|·-")
    return value + suffix


def _chapter_rows(text):
    return [(time_seconds(match[1]), match[2]) for line in text.splitlines()
            if (match := TIMESTAMP.fullmatch(line.strip()))]


def valid_chapters(rows, duration):
    return bool(duration and len(rows) >= 3 and rows[0][0] == 0 and duration - rows[-1][0] >= 10
                and all(right[0] - left[0] >= 10 for left, right in zip(rows, rows[1:])))


def _chapters(ctx, copy):
    cues, duration = ctx["cues"], ctx["duration"]
    if not duration or duration < 30 or len(cues) < 3:
        return []
    picked = [(0, plain(copy.get("chapter_opening"), 55) or cues[0][1])]
    cursor = 0
    for proposal in copy.get("chapters") or []:
        index, label = proposal["cue"], proposal["label"]
        if 1 <= index <= len(cues) and cues[index - 1][0] >= cursor + 10 and cues[index - 1][0] <= duration - 10:
            cursor = cues[index - 1][0]
            picked.append((cursor, label))
    if valid_chapters(picked, duration):
        return picked
    candidates = [(at, label) for at, label in cues if 10 <= at <= duration - 10 and label]
    pairs = [(first, last) for index, first in enumerate(candidates) for last in candidates[index + 1:]
             if last[0] - first[0] >= 10]
    if not pairs:
        return []
    first, last = min(pairs, key=lambda pair: abs(pair[0][0] - duration / 3) + abs(pair[1][0] - 2 * duration / 3))
    return [picked[0], first, last]


def _clock(seconds):
    hours, rest = divmod(seconds, 3600)
    minutes, ss = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{ss:02d}" if hours else f"{minutes:02d}:{ss:02d}"


def chapter_text(text, ctx, copy):
    existing = _chapter_rows(text)
    if valid_chapters(existing, ctx["duration"]):
        return text
    rows = _chapters(ctx, copy)
    if not rows:
        return text
    if existing:
        text = "\n".join(line for line in text.splitlines()
                         if not TIMESTAMP.fullmatch(line.strip()) and line.strip() != "챕터").strip()
    # Place chapter metadata before the body so truncation never drops the ending chapters.
    first, separator, rest = text.partition("\n\n")
    block = "챕터\n" + "\n".join(f"{_clock(at)} {label}" for at, label in rows)
    return "\n\n".join(part for part in (first, block, rest if separator else "") if part)


def checks(ctx, meta):
    return {"shorts": ctx["shorts"], "duration": ctx["duration"], "keyword": ctx["keyword"],
            "chapters": valid_chapters(_chapter_rows(meta["description"]), ctx["duration"]),
            "can_chapter": bool(_chapters(ctx, {})), "caption_available": bool(ctx["caption"]),
            "tag_chars": tag_length(meta["tags"])}
