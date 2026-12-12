"""Pinpoint scopes for verified final-picture and final-audio changes."""

from speedcut.edit import layers
from speedcut.media import ffmpeg
from speedcut.pipeline.s07_10_render import group_clips
from speedcut.project import data_hash
from speedcut.stt import Word
from speedcut.timeline import Span

FRAME_BUFFER = .6
SPEECH_BUFFER = .8
EVENTS = ("blur_masks", "zoom_events", "pip_events", "motion_overlays", "chapters")


def group_windows(document: dict) -> dict:
    return {
        name: {"start": rows[0]["output_start"], "end": rows[-1]["output_end"],
               "key": data_hash([(row["source"], round(row["source_start"], 6), round(row["source_end"], 6),
                                  row["role"], row.get("insertion_id")) for row in rows])}
        for name, rows in group_clips(document).items()
    }


def span_of(row: dict) -> Span:
    return Span(row["start"], row["end"])


def merge(spans: list[Span], buffer: float, duration: float) -> list[Span]:
    windows = []
    for span in sorted(spans, key=lambda span: span.start):
        padded = span.padded(buffer, duration)
        if padded.end <= padded.start:
            continue
        if windows and windows[-1].end >= padded.start:
            windows[-1] = Span(windows[-1].start, max(windows[-1].end, padded.end))
        else:
            windows.append(padded)
    return windows


def visual_signature(document: dict, size, fps: int) -> dict:
    duration = document["total_output_duration_sec"]
    return {"clocks": group_windows(document), "events": layers.local_events(document, 0., duration),
            "identity": data_hash([size, fps, document.get("facecam"), document.get("face_alignment"),
                                   document["style"]])}


def picture_scopes(old: dict | None, new: dict, duration: float) -> list[Span]:
    if not old or old.get("identity") != new["identity"]:
        return [Span(0., duration)]
    before, after = old["clocks"], new["clocks"]
    if before != after:
        changed = [span_of(row) for name, row in after.items() if before.get(name, {}).get("key") != row["key"]]
        # A removed chunk can change the transition even when its neighbors kept their content.
        changed.extend(Span(min(duration, row["start"]), min(duration, row["start"]))
                       for name, row in before.items() if name not in after)
        return merge(changed, FRAME_BUFFER, duration)
    delta = []
    for kind in EVENTS:
        a = {data_hash(row): row for row in old["events"].get(kind, [])}
        b = {data_hash(row): row for row in new["events"].get(kind, [])}
        delta.extend(span_of((a | b)[key]) for key in a.keys() ^ b.keys())
    return merge(delta, FRAME_BUFFER, duration)


def speech_clips(document: dict) -> list[dict]:
    fields = ("source", "source_start", "source_end", "output_start", "output_end", "role", "insertion_id")
    return [{field: row.get(field) for field in fields} for row in document["clips"]]


def restored_speech(before: list[dict], after: list[dict]) -> tuple[list[tuple[Span, float]], list[Span]]:
    """Map retained source spans into their new clock, accepting only insertion-only edits."""
    identity = ("source", "role", "insertion_id")
    tolerance = .001
    retained = []
    old_end = new_end = 0.
    gaps = []
    for old in before:
        covered = old["source_start"]
        for new in after:
            if any(old[field] != new[field] for field in identity):
                continue
            start = max(old["source_start"], new["source_start"])
            end = min(old["source_end"], new["source_end"])
            if end - start <= tolerance:
                continue
            old_at = old["output_start"] + start - old["source_start"]
            new_at = new["output_start"] + start - new["source_start"]
            if (abs(start - covered) > tolerance or abs(old_at - old_end) > tolerance
                    or new_at < new_end - tolerance):
                return [], []
            if new_at > new_end + tolerance:
                gaps.append(Span(new_end, new_at))
            old_end, new_end = old_at + end - start, new_at + end - start
            retained.append((Span(old_at, old_end), new_at - old_at))
            covered = end
        if abs(covered - old["source_end"]) > tolerance:
            return [], []
    if after[-1]["output_end"] > new_end + tolerance:
        gaps.append(Span(new_end, after[-1]["output_end"]))
    return retained, gaps


def speech_words(previous: dict, current: dict, recognizer, master, scratch, duration: float,
                 *, restore_only: bool = False) -> tuple[list[Word], list[Span]]:
    before, after = previous.get("clocks", {}), current["clocks"]
    if not before or previous.get("model") != current["model"] or previous.get("source") != current["source"]:
        return recognizer.transcribe(master).words, [Span(0., duration)]
    before_clips, after_clips = previous.get("speech_clips"), current["speech_clips"]
    retained, changed = restored_speech(before_clips, after_clips) if before_clips and after_clips else ([], [])
    if not changed and restore_only:
        return recognizer.transcribe(master).words, [Span(0., duration)]
    if not changed:
        changed = [span_of(row) for name, row in after.items() if before.get(name, {}).get("key") != row["key"]]
        changed.extend(Span(min(duration, row["start"]), min(duration, row["start"]))
                       for name, row in before.items() if name not in after)
        retained = [(span_of(before[key]), row["start"] - before[key]["start"])
                    for key, row in after.items() if key in before and row["key"] == before[key]["key"]]
    scopes = merge(changed, SPEECH_BUFFER, duration)
    if not scopes or (len(scopes) == 1 and scopes[0].start == 0 and scopes[0].end == duration):
        return recognizer.transcribe(master).words, [Span(0., duration)]
    old_words = [Word(**row) for row in previous["words"]]
    words = [word.shifted(offset) for old, offset in retained for word in old_words
             if old.start <= (word.start + word.end) / 2 < old.end
             and not any(scope.start <= (word.start + word.end) / 2 + offset < scope.end for scope in scopes)]
    for i, scope in enumerate(scopes, 1):
        target = scratch / f"pinpoint-audio-{i}.wav"
        # The recognition context extends beyond the measured scope, avoiding clipped boundary words.
        context = scope.padded(.5, duration)
        ffmpeg("-ss", f"{context.start:.6f}", "-i", master, "-t", f"{context.duration:.6f}",
               "-ar", "16000", "-ac", "1", "-vn", target)
        words.extend(word.shifted(context.start) for word in recognizer.transcribe(target).words
                     if scope.start <= (word.start + word.end) / 2 + context.start < scope.end)
    return sorted(words, key=lambda word: (word.start, word.end)), scopes
