"""Quality checks for cuts, silence and splice boundaries."""

from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path
import wave

from speedcut import audio
from speedcut.edit import cuts, media
from speedcut.project import ProjectError
from speedcut.qa import Check, Gate, Measurement, Verdict, issues
from speedcut.stt import Recognizer, Word
from speedcut.subs import timecode
from speedcut.timeline import Span


def protected_words(words: list[Word]) -> list[Word]:
    return [word for word in words if cuts.token(word.w) in cuts.PROTECTED]


def plan_gates(gate: Gate, plan: cuts.Plan, words: list[Word], silence: media.Silence,
               fillers: list[cuts.Proposal], duration: float, fps: int, *,
               include_ratio: bool = True) -> cuts.EditTimeline:
    def matching_failures(kind: str, valid: Callable[[cuts.Cut], bool]) -> Measurement:
        return issues([
            {"id": cut.id, "timecode": cut.start, "reason": cut.reason}
            for cut in plan.cuts if cut.enabled and cut.type == kind and not valid(cut)
        ])

    def disable(measurement: Measurement) -> None:
        ids = {row["id"] for row in measurement.value}
        for cut in plan.cuts:
            if cut.id in ids:
                cut.enabled = False

    def valid_filler(cut: cuts.Cut) -> bool:
        return any(cut.start >= item.span.start - 1e-5 and cut.end <= item.span.end + 1e-5
                   for item in fillers)

    def quiet(cut: cuts.Cut) -> bool:
        return any(span.start - 1e-5 <= cut.start < cut.end <= span.end + 1e-5
                   for span in silence.spans)

    def pause_compliant(cut: cuts.Cut) -> bool:
        gap = next(((left, right) for left, right in zip(words, words[1:])
                    if left.end + cuts.BEFORE - 1e-5 <= cut.start
                    and cut.end <= right.start - cuts.AFTER + 1e-5), None)
        if not gap:
            return False
        left, right = gap
        kept = right.start - left.end - cut.span.duration
        return abs(kept - cuts.pause_length(left, right)) <= 1e-4

    def rule_10db() -> Measurement:
        result = matching_failures("silence", quiet)
        if result.passed:
            return Measurement(True, {"speech_dbfs": round(silence.reference_db, 2),
                                      "quiet_threshold_dbfs": round(silence.threshold_db, 2)})
        return result

    protected = protected_words(words)

    def protected_check() -> Measurement:
        return issues([
            {"id": cut.id, "timecode": word.start, "word": word.w.strip()}
            for cut in plan.cuts if cut.enabled and cut.type in {"filler", "silence"}
            for word in protected if cut.span.intersects(Span(word.start, word.end))
        ], "화면 지시어와 겹치는 자동 컷을 확인해 주세요.")

    def ratio() -> Measurement:
        value = cuts.timeline(plan.cuts, duration, fps).cut_ratio
        return Measurement(value <= cuts.MAX_CUT_RATIO, round(value, 6),
                           "프레임 단위 컷 합집합 비율")

    caps = []

    def cap(_: Measurement) -> None:
        enabled = {cut.id for cut in plan.cuts if cut.enabled}
        cuts.cap_silence(plan.cuts, duration, fps)
        caps.extend(cut.id for cut in plan.cuts if cut.id in enabled and not cut.enabled)

    gate.add(
        Check(6, lambda: matching_failures("filler", valid_filler),
              "등록된 습관어·연속 반복어만", Verdict.ESCALATE, disable),
        Check(7, protected_check, "자동 삭제 0건", Verdict.ESCALATE),
        Check(8, rule_10db, "발화 RMS보다 10 dB 이상 낮음", Verdict.ESCALATE, disable),
        Check(9, lambda: matching_failures("silence", pause_compliant),
              "0.3s / 0.5s / 0.8s 유지", Verdict.ESCALATE, disable),
    )
    if include_ratio:
        gate.add(Check(11, ratio, "≤ 25%", Verdict.BLOCK, cap))
    gate.run("plan")
    if caps:
        print(f"컷 25% 상한 · 비활성화한 무음 컷 {', '.join(map(str, caps))}")
    return cuts.timeline(plan.cuts, duration, fps)


def partial_words(track: cuts.EditTimeline, words: list[Word], scopes: list[Span]) -> list[dict]:
    faults = []
    for item in track.removed:
        part = item.frames.time
        output = track.output_time(part.start)
        if not _in_scope(output, scopes):
            continue
        for word in words:
            if word.end <= part.start:
                continue
            if word.start >= part.end:
                break
            overlap = min(part.end, word.end) - max(part.start, word.start)
            kept_left = part.start - word.start
            kept_right = word.end - part.end
            if overlap < 0.035 or max(kept_left, kept_right) < 0.045:
                continue
            faults.append({
                "timecode": output, "source_timecode": word.start,
                "word": word.w.strip(), "cut_ids": list(item.ids),
                "extend_left_to": word.end + 0.04 if kept_left >= 0.045 else None,
                "extend_right_to": word.start - 0.04 if kept_right >= 0.045 else None,
            })
    return faults


def preserve_speech(plan: cuts.Plan, faults: list[dict]) -> None:
    for fault in faults:
        for cut in plan.cuts:
            if cut.id not in fault.get("cut_ids", ()) or cut.type in {"manual", "content"}:
                continue
            start, end = cut.start, cut.end
            if fault.get("extend_left_to") is not None:
                start = max(start, fault["extend_left_to"])
            if fault.get("extend_right_to") is not None:
                end = min(end, fault["extend_right_to"])
            if fault.get("extra_margin"):
                start += 0.04
                end -= 0.04
            if start < end:
                cut.start, cut.end = start, end
            else:
                cut.enabled = False


def boundary_audio(recognizer: Recognizer, source: Path, edited: Path, scratch: Path,
                   track: cuts.EditTimeline, words: list[Word], scopes: list[Span]) -> Measurement:
    failures = []
    tested = 0
    inconclusive = []
    expected_groups = track.remap_words(words)
    expected = [word for group in expected_groups for word in group]
    for index, join in enumerate(track.joins):
        if not _in_scope(join, scopes):
            continue
        window = Span(join, join).padded(0.3, track.duration)
        excerpt = scratch / "boundary.wav"
        _excerpt(edited, excerpt, window)
        heard = _recognize(recognizer, excerpt)
        if not heard:
            inconclusive.append(timecode(join, "."))
            continue
        tested += 1
        source_boundary = track.retained[index + 1].frames.time.start
        source_offset = source_boundary - join
        candidates = [
            word for word in expected
            if word.start >= window.start + 0.01 and word.end <= window.end - 0.01
            and word.start >= join - 0.01 and word.start < join + 0.12
            and word.end - word.start >= 0.12 and word.prob >= 0.55
        ]
        for word in candidates:
            phrase = cuts.token(word.w)
            if len(phrase) < 2 or phrase in heard or _best_similarity(phrase, heard) >= 0.6:
                continue
            source_window = Span(source_boundary, window.end + source_offset)
            _excerpt(source, excerpt, source_window)
            if phrase in _recognize(recognizer, excerpt):
                related = [item for item in track.removed
                           if abs(item.frames.time.end - source_boundary) <= 1e-6]
                failures.append({
                    "timecode": join, "source_timecode": source_boundary,
                    "word": word.w.strip(), "heard": heard, "extra_margin": True,
                    "cut_ids": [cut_id for item in related for cut_id in item.ids],
                })
    if failures:
        return issues(failures, "컷 뒤 발화가 원본 짧은 구간에서만 확인됩니다.")
    return Measurement(
        True, {"retranscribed": tested, "insufficient_speech": inconclusive},
        "짧은 구간에서 발화를 확인할 수 없는 지점은 원본 단어 시각으로 검사했습니다."
        if inconclusive else "",
    )


def _in_scope(time: float, scopes: list[Span]) -> bool:
    return any(span.start <= time <= span.end for span in scopes)


def _recognize(recognizer: Recognizer, path: Path) -> str:
    try:
        return cuts.token("".join(word.w for word in recognizer.transcribe(path).words))
    except ProjectError:
        return ""


def _best_similarity(word: str, heard: str) -> float:
    width = len(word)
    candidates = [heard[index:index + width] for index in range(max(1, len(heard) - width + 1))]
    return max(SequenceMatcher(None, word, candidate, autojunk=False).ratio()
               for candidate in candidates)


def _excerpt(source: Path, output: Path, window: Span) -> None:
    with wave.open(str(source)) as reader, wave.open(str(output), "wb") as writer:
        writer.setparams(reader.getparams())
        start = min(round(window.start * audio.RATE), reader.getnframes())
        reader.setpos(start)
        writer.writeframes(reader.readframes(max(0, round(window.duration * audio.RATE))))
