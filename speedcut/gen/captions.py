"""Wrap GEN captions at whole written phrases and keep shortcut chords intact."""
import re

from speedcut import subs, video
from speedcut.qa import Check, Gate, Measurement, Verdict, issues
from speedcut.stt import Word

COUNT = re.compile(r"(?:[0-9]+(?:[.,][0-9]+)?|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|스무|스물|백|천)")
UNIT = re.compile(r"(?:개|번|초|분|시간|위|명|장|회|쪽|일|살|가지)(?:만|도|씩|에|은|는|을|를|이|가|의|까지|마다|부터)*[.,!?。！？]?")
MODIFIER = re.compile(r"[⌘⇧⌥⌃⎋]+")
KEY = re.compile(r"(?:[A-Za-z][A-Za-z0-9]*|[0-9]+|[←→↑↓⏎␣])[.,!?。！？]?")


def groups(words: list[Word], no_period: bool = False) -> list[Word]:
    cleaned = []
    for word in words:
        text = word.w.strip()
        if no_period:
            text = text.replace(".", "").replace("。", "")
        if text:
            cleaned.append(Word(text, word.start, word.end, word.prob))
    result = []
    start = 0
    while start < len(cleaned):
        end = start + 1
        token = cleaned[start].w
        if COUNT.fullmatch(token) and end < len(cleaned) and UNIT.fullmatch(cleaned[end].w):
            end += 1
        elif MODIFIER.fullmatch(token):
            while end < len(cleaned) and MODIFIER.fullmatch(cleaned[end].w):
                end += 1
            if end < len(cleaned) and KEY.fullmatch(cleaned[end].w):
                end += 1
        segment = cleaned[start:end]
        result.append(Word(" ".join(word.w for word in segment), segment[0].start, segment[-1].end))
        start = end
    return result


def lines_for(atoms: list[Word], maximum: int, layout: video.GenCaptionLayout) -> list[str]:
    result: list[str] = []
    for atom in atoms:
        line = f"{result[-1]} {atom.w}" if result else atom.w
        if result and len(line) <= maximum and layout.line_fits(line):
            result[-1] = line
        else:
            result.append(atom.w)
    return result


def _pack(atoms: list[Word], maximum: int, layout: video.GenCaptionLayout) -> list[list[Word]]:
    result = []
    start = 0
    while start < len(atoms):
        end = start + 1
        while end < len(atoms) and len(lines_for(atoms[start:end + 1], maximum, layout)) <= 2:
            end += 1
        if end < len(atoms):
            sentence = next((i for i in range(end, start + 1, -1) if subs.SENTENCE_END.search(atoms[i - 1].w)), None)
            end = sentence or end
        result.append(atoms[start:end])
        start = end

    if len(result) >= 2 and sum(len(atom.w) for atom in result[-1]) <= 2:
        previous, last = result[-2:]
        if len(lines_for(previous + last, maximum, layout)) <= 2:
            previous.extend(last)
            result.pop()
        elif len(previous) > 1 and len(lines_for(previous[-1:] + last, maximum, layout)) <= 2:
            last.insert(0, previous.pop())
    return result


def build(aligned: list[list[Word]], styles: list[str], maximum: int, layout: video.GenCaptionLayout,
          no_period: bool, duration: float, gate: Gate) -> tuple[list[subs.Cue], list[dict]]:
    raw: list[subs.Cue] = []
    effects = []
    orphans = []
    for words, style in zip(aligned, styles):
        packed = _pack(groups(words, no_period), maximum, layout)
        for index, part in enumerate(packed):
            text = "\n".join(lines_for(part, maximum, layout))
            cue = subs.Cue(text, part[0].start, part[-1].end, part[-1].end)
            if index > 0 and index == len(packed) - 1 and len(text.strip()) <= 2:
                orphans.append({"timecode": cue.start, "text": text})
            raw.append(cue)
            tokens = []
            cursor = 0
            for atom in part:
                start = text.index(atom.w, cursor)
                cursor = start + len(atom.w)
                tokens.append({"w": atom.w, "start": atom.start, "range": [start, cursor]})
            effects.append({"style": style, "words": tokens})
    cues = subs.connect_short_gaps(raw)
    longest = max((len(line) for cue in cues for line in cue.text.splitlines()), default=0)
    bad_layout = []
    boxes = []
    for cue, effect in zip(cues, effects):
        boxes.extend(layout.ink_boxes(cue.text))
        if not layout.fits(cue.text) or (effect["style"] == "pop" and
                any(not layout.fits(token["w"], pop=True) for token in effect["words"])):
            bad_layout.append({"timecode": cue.start, "text": cue.text})
    ink = {"min_font_px": layout.font_px if cues else None,
           "max_lines": max((len(cue.text.splitlines()) for cue in cues), default=0),
           "top_px": min((box[1] for box in boxes), default=None),
           "bottom_px": max((box[3] for box in boxes), default=None),
           "violations": bad_layout}
    gate.add(
        Check(21, lambda: Measurement(longest <= maximum, longest), f"줄당 ≤ {maximum}자 · 어절 유지"),
        Check(23, lambda: issues(orphans, "마지막 큐에 남은 짧은 어절을 확인해 주세요."),
              "불필요한 1~2자 마지막 큐 0건", Verdict.ESCALATE),
        Check(24, lambda: Measurement(all("." not in cue.text and "。" not in cue.text for cue in cues))
              if no_period else Measurement(None, detail="마침표 제거 옵션 꺼짐"), "마침표 0건", Verdict.ESCALATE),
        Check(25, lambda: issues(subs.timing_errors(cues, raw, duration)), "발화 정렬 · 0.3s 미만 간격만 연결"),
        Check(27, lambda: Measurement(not bad_layout, ink, "고정 크기 자막의 줄과 세이프존을 확인합니다."),
              "68px · 최대 2줄 · 화면 높이 62–72%" if layout.portrait else "52px · 최대 2줄 · 하단 5% 밖"),
    )
    gate.run("subtitles")
    return cues, effects
