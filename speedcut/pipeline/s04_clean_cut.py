"""Create deterministic automatic decisions and preserve screen-reference words."""

from pathlib import Path

from speedcut.edit import checks, cuts, media
from speedcut.qa import Gate
from speedcut.stt import Transcript, Word


def propose(audio: Path, transcript: Transcript, custom: list[str], duration: float, fps: int,
            seed: cuts.Plan, source_hash: str, gate: Gate) -> tuple[cuts.Plan, list[Word]]:
    silence = media.detect_silence(audio, transcript.words, duration)
    words = media.refine_word_edges(transcript.words, silence.spans)
    fillers = cuts.filler_proposals(words, custom, duration)
    pauses = cuts.silence_proposals(words, silence.spans)
    plan = cuts.update_plan(seed, fillers + pauses, source_hash)
    checks.plan_gates(gate, plan, words, silence, fillers, duration, fps, include_ratio=False)
    return plan, words
