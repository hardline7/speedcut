"""Materialize the v2.1 cut contract and apply explicit content decisions."""

import json
from pathlib import Path

from speedcut.edit import checks, cuts
from speedcut.project import data_hash
from speedcut.stt import Word
from speedcut.subs import timecode
from speedcut.timeline import Span


def key(cut: cuts.Cut) -> str:
    return cut.decision_key or data_hash(cuts.identity(cut.span, cut.type))


def make_plan(auto: cuts.Plan, decisions: dict, takes: dict) -> cuts.Plan:
    result = auto.model_copy(deep=True)
    next_id = max((item.id for item in result.cuts), default=0) + 1
    sources = list(decisions.get("content", []))
    selected = [take for row in takes["script_lines"] for take in row["candidates"]
                if take["take_id"] == row.get("selected_take_id")]
    for line in takes["script_lines"]:
        choice = line.get("selected_take_id")
        if not choice:
            continue
        for candidate in line["candidates"]:
            span = Span(candidate["start"], candidate["end"])
            # Avoid deleting ambiguous matches or footage another script line selected.
            if (candidate["take_id"] != choice and candidate["similarity"] >= 0.82
                    and not any(span.intersects(Span(item["start"], item["end"])) for item in selected)):
                sources.append({"start": span.start, "end": span.end,
                                "reason": f"대본 {line['line_no']}행에서 선택하지 않은 중복 테이크",
                                "type": "content"})
    seen = set()
    for item in sources:
        cut = cuts.Cut(id=next_id, **item)
        if key(cut) not in seen:
            result.cuts.append(cut)
            seen.add(key(cut))
            next_id += 1
    restored = set(decisions.get("restored", []))
    for item in result.cuts:
        item.decision_key = key(item)
        item.enabled = item.enabled and item.decision_key not in restored
    return result


def v21(plan: cuts.Plan, track: cuts.EditTimeline, words: list[Word],
        length: float, verified: bool, voluntary: list[str]) -> dict:
    rows = []
    for cut in plan.cuts:
        overlapped = [] if cut.type == "silence" else [
            word.w.strip() for word in words if cut.span.intersects(Span(word.start, word.end))
        ]
        rows.append({
            "cut_id": cut.id, "category": cut.type, "source_start": cut.start,
            "source_end": cut.end, "duration_sec": cut.span.duration, "text": " ".join(overlapped),
            "reason": cut.reason, "action": "CUT" if cut.enabled else "KEEP",
            "restored": key(cut) in voluntary, "end_word_verified": verified and cut.enabled,
            "decision_key": key(cut),
        })
    next_id = max((cut.id for cut in plan.cuts), default=0) + 1
    for index, word in enumerate(checks.protected_words(words), next_id):
        rows.append({
            "cut_id": index, "category": "deictic_warning", "source_start": word.start,
            "source_end": word.end, "duration_sec": word.end - word.start, "text": word.w.strip(),
            "reason": "화면 지시어 확인", "action": "KEEP_FLAGGED", "restored": False,
        })
    contents = cuts.timeline([cut for cut in plan.cuts if cut.type in {"content", "manual"}],
                             length, track.fps)
    return {"source_duration_sec": length, "content_cut_ratio": contents.cut_ratio,
            "max_content_cut_ratio": cuts.MAX_CUT_RATIO, "total_cut_ratio": track.cut_ratio,
            "cuts": rows}


def load_plan(path: Path) -> cuts.Plan:
    result = []
    for row in json.loads(path.read_text(encoding="utf-8"))["cuts"]:
        if row["category"] == "deictic_warning":
            continue
        result.append(cuts.Cut(id=row["cut_id"], type=row["category"], start=row["source_start"],
                               end=row["source_end"], reason=row["reason"],
                               enabled=row["action"] == "CUT" and not row["restored"],
                               decision_key=row.get("decision_key")))
    return cuts.Plan(cuts=result)


def review_rows(document: dict) -> tuple[list[str], list[str]]:
    cuts_list, protected = [], []
    for row in document["cuts"]:
        start = timecode(row["source_start"], ".")
        end = timecode(row["source_end"], ".")
        if row["action"] == "KEEP_FLAGGED":
            protected.append(f"- {start} · {row['text']} 확인")
        else:
            action = "삭제" if row["action"] == "CUT" and not row["restored"] else "유지"
            reason = row["reason"].replace("\n", " ")
            cuts_list.append(f"- #{row['cut_id']:02d} · {start}–{end} · "
                             f"{row['duration_sec']:.3f}s · {action} · {reason}")
    return protected, cuts_list
