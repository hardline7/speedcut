"""Cut decisions in source time and their frame-accurate output mapping."""

from dataclasses import dataclass
from math import ceil, floor
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from speedcut.project import ProjectError, Text
from speedcut.stt import Word
from speedcut.subs import SENTENCE_END
from speedcut.timeline import FrameRange, Span

FILLERS = frozenset({"어", "음", "그", "뭐", "이제"})
PROTECTED = frozenset({"지금", "이렇게", "여기"})
MAX_CUT_RATIO = 0.25
BEFORE = 0.06
AFTER = 0.04
CutType = Literal["filler", "silence", "content", "manual"]


class Cut(BaseModel):
    id: int = Field(ge=1)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    type: CutType
    reason: Text
    enabled: bool = True
    source: Text = "primary"
    decision_key: str | None = None

    @model_validator(mode="after")
    def forward(self):
        if self.start >= self.end:
            raise ValueError("컷 종료 시각은 시작 시각 뒤여야 합니다.")
        return self

    @property
    def span(self) -> Span:
        return Span(self.start, self.end)


class Plan(BaseModel):
    cuts: list[Cut]
    source_hash: str | None = None

    @model_validator(mode="after")
    def unique_ids(self):
        if len({cut.id for cut in self.cuts}) != len(self.cuts):
            raise ValueError("컷 번호가 중복됩니다.")
        return self


@dataclass(frozen=True)
class Proposal:
    span: Span
    type: CutType
    reason: str


@dataclass(frozen=True)
class Removed:
    frames: FrameRange
    ids: tuple[int, ...]


@dataclass(frozen=True)
class Placement:
    source: str
    frames: FrameRange
    output_start: int

    @property
    def output(self) -> FrameRange:
        return FrameRange(self.output_start, self.output_start + self.frames.count, self.frames.fps)


@dataclass(frozen=True)
class EditTimeline:
    retained: list[Placement]
    removed: list[Removed]
    total_frames: int
    fps: int

    @property
    def saved(self) -> int:
        return sum(clip.frames.count for clip in self.removed)

    @property
    def cut_ratio(self) -> float:
        return self.saved / self.total_frames

    @property
    def output_frames(self) -> int:
        return self.total_frames - self.saved

    @property
    def duration(self) -> float:
        return self.output_frames / self.fps

    @property
    def joins(self) -> list[float]:
        return [clip.output_start / self.fps for clip in self.retained[1:]]

    def output_time(self, timestamp: float) -> float:
        position = timestamp * self.fps
        removed = sum(
            max(0, min(position, item.frames.end) - item.frames.start)
            for item in self.removed
        )
        return min(self.duration, max(0, (position - removed) / self.fps))

    def remap_words(self, words: list[Word]) -> list[list[Word]]:
        result = []
        for clip in self.retained:
            source = clip.frames.time
            group = []
            offset = clip.output.start / self.fps - source.start
            for word in words:
                if not source.intersects(Span(word.start, word.end)):
                    continue
                # Omit partial words deleted by an explicit cut.
                if word.start < source.start - 0.02 or word.end > source.end + 0.02:
                    continue
                if group and word.start + offset - group[-1].end > 0.55:
                    result.append(group)
                    group = []
                group.append(Word(
                    " " + word.w.strip(),
                    max(source.start, word.start) + offset,
                    min(source.end, word.end) + offset,
                    word.prob,
                ))
            if group:
                result.append(group)
        return result


def token(word: str) -> str:
    return "".join(char for char in word if char.isalnum()).casefold()


def filler_proposals(words: list[Word], custom: list[str], duration: float) -> list[Proposal]:
    accepted = (FILLERS | {token(word) for word in custom}) - PROTECTED
    result = []
    for index, word in enumerate(words):
        name = token(word.w)
        if not name or name in PROTECTED:
            continue
        left = words[index - 1] if index else None
        right = words[index + 1] if index + 1 < len(words) else None
        repeated = right and token(right.w) == name and right.start - word.end <= 0.5
        if name not in accepted and not repeated:
            continue
        start = max(word.start - BEFORE, left.end + BEFORE if left else 0)
        end = min(word.end + AFTER, right.start - AFTER if right else duration)
        if end <= start:
            continue
        overlap = max(0, min(end, word.end) - max(start, word.start))
        if overlap < (word.end - word.start) * 0.7:
            continue
        reason = f"습관어 '{name}'" if name in accepted else f"연속 반복 '{name}'의 첫 단어"
        result.append(Proposal(Span(start, end), "filler", reason))
    return result


def pause_length(left: Word, right: Word) -> float:
    if right.start - left.end >= 2:
        return 0.8
    return 0.5 if SENTENCE_END.search(left.w.strip()) else 0.3


def silence_proposals(words: list[Word], quiet: list[Span], *, pause_scale: float = 1.0,
                      allow_partial: bool = False) -> list[Proposal]:
    result = []
    quiet_index = 0
    for left, right in zip(words, words[1:]):
        gap = right.start - left.end
        retained = pause_length(left, right) * pause_scale
        remove = gap - retained
        if remove < 0.07:
            continue
        first = left.end + BEFORE
        last = right.start - AFTER
        preferred = left.end + retained / 2
        while quiet_index < len(quiet) and quiet[quiet_index].end <= first:
            quiet_index += 1
        idx = quiet_index
        longest = None
        while idx < len(quiet) and quiet[idx].start < last:
            section = quiet[idx]
            lo, hi = max(first, section.start), min(last, section.end) - remove
            if lo <= hi + 1e-6:
                start = min(hi, max(lo, preferred))
                result.append(Proposal(
                    Span(start, start + remove), "silence",
                    f"무음 {gap:.3f}s 중 {retained:.1f}s 유지",
                ))
                break
            if allow_partial:
                available = Span(lo, min(last, section.end))
                if available.duration >= .07 and (longest is None or available.duration > longest.duration):
                    longest = available
            idx += 1
        else:
            # A breath can split a pause. A more aggressive setting must not skip the whole gap.
            if longest is not None:
                result.append(Proposal(longest, "silence", f"구간 안의 무음 {longest.duration:.3f}s 제거"))
    return result


def update_plan(previous: Plan, proposals: list[Proposal], source_hash: str) -> Plan:
    existing = {identity(cut.span, cut.type): cut for cut in previous.cuts}
    next_id = max((cut.id for cut in previous.cuts), default=0) + 1
    cuts = [cut for cut in previous.cuts if cut.type in {"manual", "content"}]
    for proposal in sorted(proposals, key=lambda item: (item.span.start, item.type)):
        matched = existing.get(identity(proposal.span, proposal.type))
        if matched is None:
            matched = Cut(id=next_id, start=proposal.span.start, end=proposal.span.end,
                          type=proposal.type, reason=proposal.reason)
            next_id += 1
        cuts.append(matched)
    return Plan(cuts=sorted(cuts, key=lambda item: item.id), source_hash=source_hash)


def identity(span: Span, kind: CutType) -> tuple:
    return kind, round(span.start, 5), round(span.end, 5)


def timeline(cuts: list[Cut], duration: float, fps: int) -> EditTimeline:
    total = ceil(duration * fps - 1e-6)
    if total < 1:
        raise ProjectError("원본 영상 길이가 1프레임보다 짧습니다.")
    ranges = []
    for cut in cuts:
        if not cut.enabled:
            continue
        if cut.source != "primary" or cut.end > duration + 1e-5:
            raise ProjectError(f"원본 범위를 벗어난 컷입니다. #{cut.id}")
        start = max(0, ceil(cut.start * fps - 1e-6))
        end = min(total, floor(cut.end * fps + 1e-6))
        if cut.end >= duration - 1e-5:
            end = total
        if start < end:
            ranges.append((start, end, cut.id))

    removed: list[Removed] = []
    for start, end, cut_id in sorted(ranges):
        if removed and start <= removed[-1].frames.end:
            previous = removed.pop()
            removed.append(Removed(
                FrameRange(previous.frames.start, max(end, previous.frames.end), fps),
                (*previous.ids, cut_id),
            ))
        else:
            removed.append(Removed(FrameRange(start, end, fps), (cut_id,)))

    retained = []
    start = output = 0
    for part in removed:
        end = part.frames.start
        if start < end:
            retained.append(Placement("primary", FrameRange(start, end, fps), output))
            output += end - start
        start = part.frames.end
    if start < total:
        retained.append(Placement("primary", FrameRange(start, total, fps), output))
    return EditTimeline(retained, removed, total, fps)


def cap_silence(cuts: list[Cut], duration: float, fps: int) -> EditTimeline:
    output = timeline(cuts, duration, fps)
    candidates = sorted(
        (cut for cut in cuts if cut.enabled and cut.type == "silence"),
        key=lambda cut: (cut.span.duration, cut.id),
    )
    for cut in candidates:
        if output.cut_ratio <= MAX_CUT_RATIO:
            break
        cut.enabled = False
        output = timeline(cuts, duration, fps)
    return output
