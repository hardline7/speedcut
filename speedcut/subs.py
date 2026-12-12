"""Storyboard text alignment, subtitle grouping and SRT formatting."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from itertools import accumulate
import re

from speedcut.stt import Word
from speedcut.timeline import Span

MAX_CHARS = 34
SHORT_GAP = 0.3
SENTENCE_END = re.compile(r"""[.!?。！？다요죠]['"”’)]*$""")
SPOKEN_TERMS = {"command": "커맨드", "shift": "시프트", "control": "컨트롤", "option": "옵션",
                "tab": "탭", "space": "스페이스", "esc": "이에스씨", "t": "티"}
DIGITS = str.maketrans("0123456789", "영일이삼사오육칠팔구")


@dataclass(frozen=True)
class Cue:
    text: str
    start: float
    end: float
    speech_end: float


def align_narration(text: str, speech: Span, recognized: list[Word]) -> list[Word]:
    tokens = re.findall(r"\S+", text)
    char_total = sum(map(len, tokens))
    weights = list(accumulate(len("".join(word.w.split())) for word in recognized))
    use_stt = bool(weights and weights[-1])

    def at(count: int, is_end: bool) -> float:
        ratio = count / char_total
        if not use_stt:
            return speech.start + ratio * (speech.end - speech.start)
        position = ratio * weights[-1]
        index = (bisect_left if is_end else bisect_right)(weights, position)
        index = min(index, len(weights) - 1)
        base = weights[index - 1] if index else 0
        weight = weights[index] - base
        word = recognized[index]
        within = min(1, max(0, (position - base) / max(1, weight)))
        timestamp = word.start + within * (word.end - word.start)
        return min(speech.end, max(speech.start, timestamp))

    words = []
    pos = 0
    for token in tokens:
        prefix = " " if words else ""
        words.append(Word(prefix + token, at(pos, False), at(pos + len(token), True)))
        pos += len(token)
    return words


def _spoken_key(text: str) -> str:
    key = "".join(char for char in text.casefold() if char.isalnum())
    if key in SPOKEN_TERMS:
        return SPOKEN_TERMS[key]
    if re.fullmatch(r"[0-9](위)?", key):
        return key.translate(DIGITS)
    return key


def align_spoken(text: str, speech: Span, recognized: list[Word]) -> list[Word]:
    """Match spoken tokens to STT anchors, preserving pauses between phrases."""
    tokens = re.findall(r"\S+", text)
    expected = [_spoken_key(token) or token for token in tokens]
    found = [_spoken_key(word.w) for word in recognized]
    offsets = list(accumulate(map(len, found)))
    if not offsets or not offsets[-1]:
        return align_narration(text, speech, recognized)
    matcher = SequenceMatcher(None, "".join(expected), "".join(found), autojunk=False)
    mapping = {left + k: right + k for left, right, size in matcher.get_matching_blocks() for k in range(size)}
    if not mapping:
        return align_narration(text, speech, recognized)
    matched = sorted(mapping)
    length = sum(map(len, expected))

    def position(i: int) -> float:
        if i in mapping:
            return mapping[i]
        right = bisect_right(matched, i)
        left_key = matched[right - 1] if right else -1
        right_key = matched[right] if right < len(matched) else length
        low = mapping.get(left_key, -1)
        high = mapping.get(right_key, offsets[-1])
        return min(offsets[-1] - 1, max(0, low + (high - low) * (i - left_key) / (right_key - left_key)))

    def at(count: float, *, end: bool) -> float:
        index = min((bisect_left if end else bisect_right)(offsets, count), len(recognized) - 1)
        word = recognized[index]
        first = offsets[index - 1] if index else 0
        ratio = (count - first) / max(1, len(found[index]))
        return min(speech.end, max(speech.start, word.start + ratio * (word.end - word.start)))

    result = []
    total = 0
    for token, key in zip(tokens, expected):
        initial = at(position(total), end=False)
        total += len(key)
        final = at(position(total - 1) + 1, end=True)
        result.append(Word((" " if result else "") + token, initial, max(initial, final)))
    if any(a.end > b.start + 1e-6 for a, b in zip(result, result[1:])):
        # An unmatched token can share one short recognized word with its neighbor.
        for i in range(len(result) - 1):
            result[i] = replace(result[i], end=min(result[i].end, result[i + 1].start))
    return result


def _chunks(words: list[Word], no_period: bool, max_chars: int) -> list[Word]:
    chunks = []
    for word in words:
        text = word.w.translate({ord("."): None, ord("。"): None}) if no_period else word.w
        token = text.strip()
        if not token:
            continue
        prefix = " " if text[0].isspace() else ""
        # A long unbroken token can still use balanced, legal cue lengths.
        count = (len(token) + max_chars - 1) // max_chars
        for index in range(count):
            left = len(token) * index // count
            right = len(token) * (index + 1) // count
            length = word.end - word.start
            chunks.append(Word(
                (prefix if index == 0 else "") + token[left:right],
                word.start + left / len(token) * length,
                word.start + right / len(token) * length,
            ))
    return chunks


def _join(words: list[Word]) -> str:
    return "".join(word.w for word in words).strip()


def split_cues(words: list[Word], *, no_period: bool = False,
               prefer_sentences: bool = True, max_chars: int = MAX_CHARS) -> list[Cue]:
    chunks = _chunks(words, no_period, max_chars)
    groups = []
    start = 0
    while start < len(chunks):
        end = start + 1
        length = len(chunks[start].w.strip())
        while end < len(chunks) and length + len(chunks[end].w) <= max_chars:
            length += len(chunks[end].w)
            end += 1
        if prefer_sentences:
            for boundary in range(end, start, -1):
                candidate = _join(chunks[start:boundary])
                if len(candidate) >= 3 and SENTENCE_END.search(candidate):
                    end = boundary
                    break
        groups.append(chunks[start:end])
        start = end

    for index in range(len(groups) - 1, 0, -1):
        previous, current = groups[index - 1:index + 1]
        if len(_join(current)) > 2:
            continue
        if len(_join(previous + current)) <= max_chars:
            previous.extend(current)
            groups.pop(index)
        elif len(previous) > 1 and len(_join(previous[-1:] + current)) <= max_chars:
            current.insert(0, previous.pop())
        elif len(previous[-1].w.strip()) >= 5 and len(_join(current)) + 2 <= max_chars:
            word = previous[-1]
            text = word.w.rstrip()
            split = len(text) - 2
            time = word.start + (word.end - word.start) * split / len(text)
            previous[-1] = replace(word, w=text[:split], end=time)
            current.insert(0, replace(word, w=text[split:], start=time))

    return [Cue(_join(group), group[0].start, group[-1].end, group[-1].end) for group in groups]


def connect_short_gaps(cues: list[Cue]) -> list[Cue]:
    connected = []
    for index, cue in enumerate(cues):
        if index + 1 < len(cues):
            following = cues[index + 1]
            if 0 <= following.start - cue.end < SHORT_GAP - 1e-9:
                cue = replace(cue, end=following.start)
        connected.append(cue)
    return connected


def timecode(seconds: float, decimal: str = ",") -> str:
    milliseconds = max(0, round(1000 * seconds))
    minutes, ms = divmod(milliseconds, 60_000)
    hours, minutes = divmod(minutes, 60)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{decimal}{ms:03d}"


def srt(cues: list[Cue]) -> str:
    return "".join(
        f"{index}\n{timecode(cue.start)} --> {timecode(cue.end)}\n{cue.text}\n\n"
        for index, cue in enumerate(cues, 1)
    )


def timing_errors(cues: list[Cue], raw: list[Cue], duration: float) -> list[dict]:
    expected = connect_short_gaps(raw)
    if len(cues) != len(expected):
        return [{"timecode": 0, "reason": "정렬된 큐 개수 불일치"}]
    return [
        {"timecode": cue.start, "text": cue.text}
        for index, (cue, target) in enumerate(zip(cues, expected))
        if (cue.start != target.start or cue.end != target.end
            or not 0 <= cue.start < cue.end <= duration + 1e-6
            or (index > 0 and cues[index - 1].end > cue.start + 1e-6))
    ]


def similarity_issues(cues: list[Cue], words: list[Word], minimum: float) -> list[dict]:
    def normalize(text: str) -> str:
        return "".join(_spoken_key(token) for token in text.split())

    issues = []
    for cue in cues:
        heard = " ".join(
            word.w.strip() for word in words
            if cue.start - 0.08 <= (word.start + word.end) / 2 < cue.speech_end + 0.08
        )
        expected, actual = normalize(cue.text), normalize(heard)
        if not expected:
            continue
        score = SequenceMatcher(None, expected, actual, autojunk=False).ratio()
        if score < minimum:
            issues.append({
                "timecode": cue.start, "text": cue.text,
                "heard": heard.strip(), "similarity": round(score, 3),
            })
    return issues
