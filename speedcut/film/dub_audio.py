"""Cut the recorded dub before allocating captions or camera footage."""
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from speedcut.edit import cuts, media
from speedcut.film.dub_plan import FPS, normalized
from speedcut.timeline import Span

Strength = Literal["off", "light", "normal", "strong"]
PAUSE_SCALE = {"light": 1.5, "normal": 1.0, "strong": 0.6}


def _extra_fillers(words, lines, duration):
    """Never drop a scripted filler or an intentional repetition."""
    candidates = cuts.filler_proposals(words, [], duration)
    if not candidates:
        return []
    script = normalized("".join(lines))
    tokens = [normalized(w.w) for w in words]
    speech = "".join(tokens)
    matches = SequenceMatcher(None, script, speech, autojunk=False).get_matching_blocks()
    protected = {i for block in matches for i in range(block.b, block.b + block.size)}
    if len(protected) < .6 * len(script):
        return []
    extra = set()
    pos = 0
    for word, token in zip(words, tokens):
        end = pos + len(token)
        # An insertion must be bounded by recognized script or a recording edge.
        if (token and word.prob >= .55 and word.end > word.start
                and (pos == 0 or pos-1 in protected) and (end == len(speech) or end in protected)
                and protected.isdisjoint(range(pos, end))):
            extra.add((word.start, word.end))
        pos = end
    return [p for p in candidates if any(p.span.start <= a and b <= p.span.end for a, b in extra)]


def _pauses(words, quiet, duration, scale):
    proposals = cuts.silence_proposals(words, quiet, pause_scale=scale, allow_partial=True)
    # Trim only measured silence outside the first and last spoken words.
    if quiet and quiet[0].start <= .01:
        end = min(quiet[0].end, words[0].start) - .15 * scale
        if end >= .07:
            proposals.append(cuts.Proposal(Span(0, end), "silence", "시작 무음"))
    if quiet and quiet[-1].end >= duration - 1 / FPS:
        start = max(quiet[-1].start, words[-1].end) + .3 * scale
        if duration - start >= .07:
            proposals.append(cuts.Proposal(Span(start, duration), "silence", "끝 무음"))
    return proposals


def clean(path, lines, words, frames, strength: Strength, fillers: bool):
    """Return edited timestamps and length in frames. Keep original uploads intact."""
    counts = {"silence": 0, "filler": 0, "saved_frames": 0}
    if not words or (strength == "off" and not fillers):
        return words, frames, counts
    words = [w for w in words if 0 <= w.start < w.end <= frames/FPS]
    if not words:
        return [], frames, counts
    quiet = media.detect_silence(path, words, frames/FPS).spans
    words = media.refine_word_edges(words, quiet)
    for kind in ("filler", "silence"):
        if kind == "filler":
            if not fillers:
                continue
            proposals = _extra_fillers(words, lines, frames/FPS)
        else:
            if strength == "off":
                continue
            if counts["filler"]:
                quiet = media.detect_silence(path, words, frames/FPS).spans
            proposals = _pauses(words, quiet, frames/FPS, PAUSE_SCALE[strength])
        if not proposals:
            continue
        plan = cuts.update_plan(cuts.Plan(cuts=[]), proposals, "dub")
        track = cuts.timeline(plan.cuts, frames/FPS, FPS)
        if not track.saved or track.output_frames < max(len(lines), FPS):
            continue
        mapped = [w for group in track.remap_words(words) for w in group]
        expected = len(words) - (len(track.removed) if kind == "filler" else 0)
        if not mapped or len(mapped) != expected:
            continue
        with TemporaryDirectory(dir=path.parent) as folder:
            edited = Path(folder) / "clean.wav"
            media.splice_pcm(path, edited, [part.frames for part in track.retained])
            edited.replace(path)
        counts[kind] = len(track.removed)
        counts["saved_frames"] += track.saved
        words, frames = mapped, track.output_frames
    return words, frames, counts
