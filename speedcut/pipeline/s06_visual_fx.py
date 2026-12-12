"""Build the editable virtual timeline and subtitle cues for the draft."""

from math import ceil
from pathlib import Path

from speedcut.edit.cuts import EditTimeline
from speedcut.subs import Cue


def chunks(frames: int, fps: int) -> list[tuple[int, int]]:
    count = max(1, ceil(frames / (30 * fps)))
    return [(index * frames // count, (index + 1) * frames // count) for index in range(count)]


def edl(track: EditTimeline, source: Path, cues: list[Cue], version: int) -> dict:
    clips = []
    placements = iter(track.retained)
    placement = next(placements, None)
    for index, (start, end) in enumerate(chunks(track.output_frames, track.fps), 1):
        while placement is not None and placement.output.start < end:
            a, b = max(start, placement.output.start), min(end, placement.output.end)
            if a < b:
                offset = placement.frames.start - placement.output.start
                clips.append({
                    "clip_id": f"C{len(clips) + 1:03d}", "chunk_id": f"CHK_{index:03d}",
                    "source": source.as_posix(),
                    "source_start": (a + offset) / track.fps,
                    "source_end": (b + offset) / track.fps,
                    "output_start": a / track.fps, "output_end": b / track.fps,
                    "role": "main",
                })
            if placement.output.end > end:
                break
            placement = next(placements, None)
    return {
        "version": version, "total_output_duration_sec": track.duration, "clips": clips,
        "pip_events": [], "zoom_events": [], "blur_masks": [], "motion_overlays": [], "chapters": [],
        "subtitles": [{
            "sub_id": index, "output_start": cue.start, "output_end": cue.end, "text": cue.text,
            "char_len": len(cue.text), "bg_contrast_ratio": 21.0, "speech_end": cue.speech_end,
        } for index, cue in enumerate(cues, 1)],
        "translations": {"en": None, "ja": None},
        "audio_mix": {"target_lufs": -11, "target_true_peak_dbtp": -1,
                      "sfx_gain_db": -3, "bgm_duck_db": -16},
    }


def read_cues(document: dict) -> list[Cue]:
    return [Cue(item["text"], item["output_start"], item["output_end"],
                item.get("speech_end", item["output_end"])) for item in document["subtitles"]]


def source_parts(track: EditTimeline) -> list[dict]:
    """Keep source-clock chunk boundaries stable when earlier cuts are restored."""
    result = []
    source_windows = chunks(track.total_frames, track.fps)
    for index, (left, right) in enumerate(source_windows, 1):
        for part in track.retained:
            start, end = max(left, part.frames.start), min(right, part.frames.end)
            if end > start:
                result.append({"chunk_id": f"CHK_{index:03d}", "role": "main",
                               "source_start": start / track.fps, "source_end": end / track.fps})
    return result


def place(parts: list[dict], fps: int) -> list[dict]:
    placed = []
    frame = 0
    for index, row in enumerate(parts, 1):
        width = round((row["source_end"] - row["source_start"]) * fps)
        if width < 1:
            continue
        placed.append({**row, "clip_id": f"C{index:03d}", "output_start": frame / fps,
                       "output_end": (frame + width) / fps})
        frame += width
    return placed


def project_intervals(records: list[dict], clips: list[dict], source: str) -> list[dict]:
    projected = []
    for clip in clips:
        if clip["source"] != source:
            continue
        offset = clip["output_start"] - clip["source_start"]
        for record in records:
            left = max(clip["source_start"], record["source_start"])
            right = min(clip["source_end"], record["source_end"])
            if right > left:
                projected.append({**record, "output_start": round(left + offset, 6),
                                  "output_end": round(right + offset, 6)})
    return projected


def hook_parts(segments: list[dict], track: EditTimeline, source: str) -> list[dict]:
    from difflib import SequenceMatcher
    from itertools import combinations
    import re

    candidates = []
    for segment in segments:
        text = segment.get("text", "").strip()
        if not text or re.match(r"^(안녕|반갑|어서 오|여러분 안녕)", text):
            continue
        start, end = float(segment["start"]), float(segment["end"])
        words = segment.get("words", [])
        if end - start > 4.2 and words:
            ends = [word["end"] for word in words if start + 2.5 <= word["end"] <= start + 4.2]
            if ends:
                end = max(ends)
        if not 1.0 <= end - start <= 4.4:
            continue
        score = len(re.findall(r"\d+|결과|핵심|바로|완료|중요|방법|먼저|확인|단축", text))
        score -= 2 * bool(re.match(r"^(이제|음|어)\s", text))
        candidates.append((score, start, end, text))
    candidates = sorted(candidates, key=lambda row: (-row[0], row[1]))[:16]
    best = []
    best_score = None
    fingerprints = {(left, right) for left in range(len(candidates)) for right in range(left + 1, len(candidates))
                    if SequenceMatcher(None, candidates[left][3], candidates[right][3], autojunk=False).ratio() >= .82}
    for size in (3, 4):
        for indices in combinations(range(len(candidates)), size):
            if any(pair in fingerprints for pair in combinations(indices, 2)):
                continue
            rows = [candidates[i] for i in indices]
            duration = sum(round(end * track.fps) - round(start * track.fps) for _, start, end, _ in rows) / track.fps
            if not 10 <= duration <= 12:
                continue
            rank = (sum(row[0] for row in rows), -abs(duration - 11), tuple(-i for i in indices))
            if best_score is None or rank > best_score:
                best_score, best = rank, rows
    return [{"source": source, "source_start": round(left * track.fps) / track.fps,
             "source_end": round(right * track.fps) / track.fps, "role": "hook",
             "chunk_id": "CHK_hook", "hook_text": text} for _, left, right, text in best]


def zooms(cues: list[Cue], duration: float) -> list[dict]:
    import re

    rows = []
    previous = -10.
    for cue in cues:
        if duration - cue.start < 3 or cue.start - previous < 8.0:
            continue
        if not re.search(r"\d|결과|먼저|확인|핵심|보세요|중요", cue.text):
            continue
        start = round(cue.start, 4)
        rows.append({"id": f"ZM_{len(rows) + 1:02}", "output_start": start, "output_end": start + 3.,
                     "scale": 1.45, "ease_sec": .5, "focus_xy": [.60, .44], "enabled": True})
        previous = start
    return rows


def chapters(cues: list[Cue], clips: list[dict], title: str, duration: float) -> list[dict]:
    rows = [{"output_start": 0., "title": "핵심 미리보기" if clips[0]["role"] == "hook" else title}]
    previous_main = False
    for clip in clips:
        if clip["role"] == "main" and not previous_main:
            previous_main = True
            if clip["output_start"] >= 3:
                rows.append({"output_start": clip["output_start"], "title": title})
        if clip["role"] == "insert":
            rows.append({"output_start": clip["output_start"], "title": clip.get("title", "삽입 영상")})
    for cue in cues:
        if cue.start < 12 or duration - cue.start < 4:
            continue
        if all(abs(cue.start - row["output_start"]) >= 12 for row in rows):
            rows.append({"output_start": cue.start, "title": cue.text[:27]})
    unique = {round(row["output_start"], 6): row for row in rows}
    return [unique[instant] for instant in sorted(unique)]


def timeline_payload(clips: list[dict], cues: list[Cue], version: int) -> dict:
    return {
        "version": version, "total_output_duration_sec": clips[-1]["output_end"], "clips": clips,
        "pip_events": [], "zoom_events": [], "blur_masks": [], "motion_overlays": [], "chapters": [],
        "subtitles": [{
            "sub_id": index, "output_start": cue.start, "output_end": cue.end, "text": cue.text,
            "char_len": len(cue.text), "bg_contrast_ratio": 21.0, "speech_end": cue.speech_end,
        } for index, cue in enumerate(cues, 1)],
        "translations": {"en": "output/final_en.srt", "ja": "output/final_ja.srt"},
        "audio_mix": {"target_lufs": -11., "target_true_peak_dbtp": -1.,
                      "sfx_gain_db": -3., "bgm_duck_db": -16.},
    }
