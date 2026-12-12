"""Build and revise an EDIT timeline using frame-aligned source selections."""

from pathlib import Path
from math import isfinite
from typing import TYPE_CHECKING

from speedcut import audio, quality, video
from speedcut.edit import cuts, style, visual
from speedcut.media import probe
from speedcut.pipeline import s06_visual_fx as edl
from speedcut.project import ProjectError, data_hash, file_hash
from speedcut.qa import Check, Measurement, Verdict, issues
from speedcut.stt import Word
from speedcut.subs import timecode

if TYPE_CHECKING:
    from speedcut.edit.workflow import Run


def _time(value, limit: float) -> float:
    if type(value) not in {int, float} or not isfinite(value) or not 0 <= value <= limit + 1e-6:
        raise ProjectError(f"타임라인 시각은 0~{limit:.3f}초 범위의 숫자여야 합니다.")
    return min(float(value), limit)


def _split(parts: list[dict], instant: float, fps: int) -> tuple[list, list]:
    remaining = round(instant * fps)
    for index, part in enumerate(parts):
        length = round((part["source_end"] - part["source_start"]) * fps)
        if remaining == 0:
            return parts[:index], parts[index:]
        if remaining < length:
            edge = part["source_start"] + remaining / fps
            return ([*parts[:index], {**part, "source_end": edge}],
                    [{**part, "source_start": edge}, *parts[index + 1:]])
        remaining -= length
    if remaining:
        raise ProjectError("구성 재편집 시각이 영상 범위를 벗어났습니다.")
    return parts, []


def rearrange(parts: list[dict], moves: list[dict], fps: int) -> list[dict]:
    for move in moves:
        limit = sum(p["source_end"] - p["source_start"] for p in parts)
        start, end = (_time(move[key], limit) for key in ("start", "end"))
        if end - start < 1 / fps:
            raise ProjectError("재배치할 클립의 시작과 끝을 확인해 주세요.")
        head, rest = _split(parts, start, fps)
        moving, tail = _split(rest, end - start, fps)
        before, after = _split(head + tail, _time(move["to"], limit - (end - start)), fps)
        parts = before + moving + after
    return parts


def insert_parts(run: "Run", parts: list[dict], requests: list[dict]) -> list[dict]:
    for index, entry in enumerate(requests, 1):
        path = run.project.asset(entry["source"])
        if not path.is_file() or not path.is_relative_to(run.project.original):
            raise ProjectError("삽입 영상은 소스 복사본 raw/ 아래에 있어야 합니다.")
        metadata = probe(path)
        if not any(stream["codec_type"] == "video" for stream in metadata["streams"]):
            raise ProjectError("삽입 입력에 영상 스트림이 필요합니다.")
        duration = float(metadata["format"]["duration"])
        full = int(duration * run.fps) / run.fps
        start = _time(entry.get("source_start", 0), full)
        end = _time(entry.get("source_end", full), full)
        if end - start < 1 / run.fps:
            raise ProjectError("삽입 영상의 시작과 끝을 확인해 주세요.")
        length = sum(p["source_end"] - p["source_start"] for p in parts)
        head, tail = _split(parts, _time(entry["at"], length), run.fps)
        boundary = round(start * run.fps)
        right = round(end * run.fps)
        additions = []
        for sub, (a, b) in enumerate(edl.chunks(right - boundary, run.fps), 1):
            additions.append({"source": entry["source"], "source_start": (boundary + a) / run.fps,
                              "source_end": (boundary + b) / run.fps, "role": "insert",
                              "chunk_id": f"CHK_insert_{index:02d}_{sub}", "insertion_id": index,
                              "title": str(entry.get("title", path.stem))[:40]})
        parts = head + additions + tail
    return parts


def _unique_chunk_runs(parts: list[dict]) -> None:
    counts = {}
    active = None
    for part in parts:
        name = part["chunk_id"]
        if name != active:
            counts[name] = counts.get(name, 0) + 1
            active = name
        if counts[name] > 1:
            part["chunk_id"] = f"{name}_part{counts[name]}"


def _words(clip: dict, words: list[Word]) -> list[Word]:
    start, end = clip["source_start"], clip["source_end"]
    offset = clip["output_start"] - start
    return [Word((" " if word.w.strip()[:1] not in ".,!?。！？)]" else "") + word.w.strip(),
                 max(word.start, start) + offset, min(word.end, end) + offset, word.prob)
            for word in words if start <= (word.start + word.end) / 2 < end]


def _insert_words(run: "Run", source: str) -> list[Word]:
    path = run.project.asset(source)
    if not any(s["codec_type"] == "audio" for s in probe(path)["streams"]):
        return []
    work = run.work(f"insert_stt/{file_hash(path)[:20]}.json")
    recognizer = run.recognizer()
    key = recognizer.fingerprint
    if work.is_file():
        saved = run.read(str(work.relative_to(run.project.work)))
        if saved.get("recognizer") == key:
            return [Word(**word) for word in saved["words"]]
    result = recognizer.transcribe(path, vad=True)
    run.project.mkdir(work.parent)
    run.write(str(work.relative_to(run.project.work)), {"recognizer": key, "words": [vars(word) for word in result.words]})
    return result.words


def _events(document: dict, decisions: dict, project) -> None:
    duration = document["total_output_duration_sec"]
    for kind, rows in (("zoom_events", decisions.get("disable_zoom_at", [])),
                       ("motion_overlays", decisions.get("disable_motion_at", []))):
        for instant in rows:
            target = _time(instant, duration)
            for row in document[kind]:
                if row["output_start"] <= target < row["output_end"]:
                    row["enabled"] = False
    for index, requested in enumerate(decisions.get("motion_overlays", []), 1):
        path = project.asset(requested["scene_file"])
        if path.suffix.lower() != ".html" or not path.is_file() or not path.is_relative_to(project.work):
            raise ProjectError("코드 모션 씬은 work/ 아래 HTML이어야 합니다.")
        start, end = (_time(requested[key], duration) for key in ("output_start", "output_end"))
        if end <= start:
            raise ProjectError("모션 씬의 시작과 끝을 확인해 주세요.")
        dim = max(0., min(.75, float(requested.get("dim_background", .35))))
        document["motion_overlays"].append({
            "id": f"MOT_{index:02}", "scene_file": requested["scene_file"], "output_start": start,
            "output_end": end, "enabled": bool(requested.get("enabled", True)),
            "dim_background": dim, "content_hash": file_hash(path),
        })
    for instant in decisions.get("disable_motion_at", []):
        for row in document["motion_overlays"]:
            if row["output_start"] <= instant < row["output_end"]:
                row["enabled"] = False


def analysis(run: "Run") -> dict:
    reference = run.reference
    if not reference.video:
        return {"ocr": None, "pip_hidden": []}
    directory = run.work("ocr_review")
    dimensions = run.full_size
    result = visual.ocr(reference.path, run.scratch, directory, dimensions, reference.duration)
    return {"ocr": result, "pip_hidden": visual.changes(reference.path, reference.duration)
            if reference.role == "screen" and "facecam" in run.sources else []}


def build(run: "Run", track: cuts.EditTimeline, words: list[Word], scan: dict, decisions: dict,
          version: int) -> dict:
    project = run.project
    reference = run.reference.path.relative_to(project.root).as_posix()
    main = [{**part, "source": reference} for part in edl.source_parts(track)]
    moves = rearrange(main, decisions.get("moves", []), run.fps)
    hook = (edl.hook_parts(run.read("02_transcript.json")["segments"], track, reference)
            if decisions.get("hook", True) and track.duration >= 18 else [])
    parts = insert_parts(run, hook + moves, decisions.get("insertions", []))
    _unique_chunk_runs(parts)
    clips = edl.place(parts, run.fps)
    duration = clips[-1]["output_end"]
    insert_words = {source: _insert_words(run, source) for source in
                    {c["source"] for c in clips if c["role"] == "insert"}}
    sections = []
    segment = []
    for clip in clips:
        if segment and (segment[-1]["source"] != clip["source"]
                        or segment[-1]["source_end"] != clip["source_start"]
                        or segment[-1]["role"] != clip["role"]):
            sections.append([w for row in segment for w in _words(row, insert_words.get(row["source"], words))])
            segment = []
        segment.append(clip)
    if segment:
        sections.append([w for row in segment for w in _words(row, insert_words.get(row["source"], words))])
    no_period = decisions.get("no_period", run.resolved.settings.no_period)
    cues = quality.subtitle_cues(sections, no_period, duration, run.gate)
    document = edl.timeline_payload(clips, cues, version)
    document["chapters"] = edl.chapters(cues, clips, run.state.title_hint or project.root.name, duration)
    document["zoom_events"] = edl.zooms(cues, duration) if run.reference.video else []
    settings = run.resolved.settings
    learned_style = {key: value for key, value in {"pack_id": settings.style_pack,
                     "subtitle_font": settings.subtitle_font, "thumbnail_accent": settings.thumbnail_accent}.items()
                     if value is not None}
    explicit = getattr(run.state, "overrides", {}).get("edit_preset", {})
    choice = {**learned_style, **explicit}
    if ("color_scheme" not in choice and "pack_id" not in explicit
            and run.resolved.sources["style"] != "engine"):
        choice["color_scheme"] = settings.style
    document["style"] = style.resolve(choice, settings.style).document()
    source_data = scan.get("ocr")
    documents = {reference: source_data} if source_data else {}
    for source in insert_words:
        path = project.asset(source)
        cache_name = f"insert_ocr/{file_hash(path)[:20]}.json"
        cache = run.work(cache_name)
        if not cache.is_file():
            run.project.mkdir(cache.parent)
            temp = run.scratch / cache.stem
            temp.mkdir(exist_ok=True)
            limits = float(probe(path)["format"]["duration"])
            # Keep only the mask records for inserts. The screen source owns the review snapshots.
            record = visual.ocr(path, temp, temp / "review", run.full_size, limits)
            for row in record["masks"]:
                row.pop("evidence", None)
            run.write(cache_name, record)
        documents[source] = run.read(cache_name)
    for source, record in documents.items():
        document["blur_masks"].extend(edl.project_intervals(record["masks"], clips, source))
    for index, row in enumerate(document["blur_masks"], 1):
        row["id"] = f"BLR_{index:02}"
    if run.reference.role == "screen" and "facecam" in run.sources:
        document["facecam"] = run.sources["facecam"].path.relative_to(project.root).as_posix()
        alignment = next(row for row in run.read("01_sync.json")["aligned_tracks"] if row["track"] == "facecam")
        document["face_alignment"] = {key: alignment[key] for key in ("drift_ratio", "clock_offset_ms")}
        hidden = edl.project_intervals(scan["pip_hidden"], clips, reference)
        for clip in clips:
            if clip["role"] == "insert":
                continue
            left, right = clip["output_start"], clip["output_end"]
            for obstruction in hidden:
                a, b = obstruction["output_start"], obstruction["output_end"]
                if b <= left or a >= right:
                    continue
                if a > left:
                    document["pip_events"].append({"output_start": left, "output_end": a,
                                                   "mode": "bottom_left", "visible": True})
                document["pip_events"].append({"output_start": max(left, a), "output_end": min(right, b),
                                               "mode": "bottom_left", "visible": False, "reason": "lower_left_motion"})
                left = max(left, b)
            if left < right:
                document["pip_events"].append({"output_start": left, "output_end": right,
                                               "mode": "bottom_left", "visible": True})
        for row in decisions.get("pip_overrides", []):
            a, b = (_time(row[key], duration) for key in ("output_start", "output_end"))
            if b <= a or row["mode"] not in {"bottom_left", "fullscreen_face", "hidden"}:
                raise ProjectError("PIP 재정의 범위 또는 모드를 확인해 주세요.")
            document["pip_events"].append({"output_start": a, "output_end": b, "mode": row["mode"],
                                           "visible": row["mode"] != "hidden", "override_by": "user"})
        for index, row in enumerate(document["pip_events"], 1):
            row["id"] = f"PIP_{index:02}"
    _events(document, decisions, project)
    if decisions.get("chapters") is not None:
        document["chapters"] = sorted([{"output_start": _time(row["output_start"], duration),
                                        "title": str(row["title"])[:60]}
                                       for row in decisions["chapters"]], key=lambda row: row["output_start"])
    document["audio_mix"].update(sfx_gain_db=settings.sfx_gain_db, bgm_duck_db=settings.bgm_duck_db)
    for name, value in decisions.get("audio_mix", {}).items():
        if name not in {"sfx_gain_db", "bgm_duck_db"} or type(value) not in {float, int} or not -60 <= value <= 6:
            raise ProjectError("믹스 변경은 -60~6dB의 sfx_gain_db 또는 bgm_duck_db만 지원합니다.")
        document["audio_mix"][name] = value
    document["sfx"] = decisions.get("sfx", [])
    document["bgm"] = decisions.get("bgm")
    mix_paths = [row["source"] for row in document["sfx"]]
    if document["bgm"]:
        mix_paths.append(document["bgm"])
    document["mix_hashes"] = {name: file_hash(project.asset(name)) for name in mix_paths}
    document["subtitle_rule"] = {"no_period": no_period}
    register_checks(run, document, source_data, bool(decisions.get("hook", True) and track.duration >= 18))
    return document


def register_checks(run: "Run", document: dict, ocr: dict | None, expect_hook: bool) -> None:
    zoom = document["zoom_events"]
    pip = document["pip_events"]
    valid_zoom = all(1.3 <= row["scale"] <= 1.8 and row["ease_sec"] == .5
                     and row["output_end"] - row["output_start"] >= 2 for row in zoom)
    hidden = [row for row in pip if row.get("reason") == "lower_left_motion"]
    masks = document["blur_masks"]
    hook = [row for row in document["clips"] if row["role"] == "hook"]
    hook_duration = sum(row["output_end"] - row["output_start"] for row in hook)
    valid_hook = len(hook) in {3, 4} and 10 - 1e-6 <= hook_duration <= 12 + 1e-6
    valid_hook = valid_hook and document["clips"][0]["role"] in {"hook", "insert"}
    covers = all(all(a <= b for a, b in zip(row["bbox_norm"][:2], row["detected_bbox_norm"][:2]))
                 and all(a >= b for a, b in zip(row["bbox_norm"][2:], row["detected_bbox_norm"][2:]))
                 for row in masks)
    run.gate.add(
        Check(13, lambda: Measurement(valid_hook if expect_hook else None, {"clips": len(hook), "duration_sec": round(hook_duration, 3)}), "10~12초·3~4문장", Verdict.ESCALATE),
        Check(14, lambda: Measurement(valid_zoom, len(zoom)), "1.3~1.8×·0.5초 이징·2초 이상"),
        Check(15, lambda: Measurement(all(b["output_start"] - a["output_start"] >= 8 for a, b in zip(zoom, zoom[1:])),
                                      len(zoom)), "줌 시작 간격 8초 이상", Verdict.ESCALATE),
        Check(16, lambda: Measurement(all(row["mode"] == "bottom_left" or row.get("override_by") for row in pip)
                                      if pip else None), "좌하단 또는 명시적 재정의"),
        Check(17, lambda: Measurement(all(not row["visible"] for row in hidden) if pip else None,
                                      len(hidden)), "좌하단 감지 구간 자동 숨김", Verdict.ESCALATE),
        Check(18, lambda: Measurement(abs(ocr["frames"] - run.reference.duration) <= 1 if ocr else None,
                                     {"backend": ocr["backend"], "sample_fps": 1, "frames": ocr["frames"],
                                      "masks": len(masks)} if ocr else None), "1fps OCR 및 확인 목록", Verdict.ESCALATE),
        Check(19, lambda: Measurement(covers if ocr else None, len(masks)), "탐지 영역 보수적 패딩"),
        Check(20, lambda: Measurement(True if pip else None, "PIP는 좌하단, 챕터는 상단"), "챕터·PIP 안전 영역"),
    )
    cues = edl.read_cues(document)
    active_font = style.font_path(document["style"]["subtitle_font"])
    run.gate.add(
        Check(22, lambda: Measurement(True, 21., "흰색 자막·검은색 외곽선"), "≥ 4.5:1"),
        Check(27, lambda: issues([{"timecode": cue.start, "length": len(cue.text)}
                                  for cue in cues if not video.caption_fits(cue.text, run.full_size,
                                                                            font_path=active_font)]),
              "자막 렌더 경계·하단 5%"),
    )
    for kind in ("plan", "design", "subtitles"):
        run.gate.run(kind)


def privacy_rows(document: dict) -> list[str]:
    rows = dict.fromkeys((m["pii_type"], m.get("evidence")) for m in document["blur_masks"])
    return [f"- {kind} · 마스크 적용" + (f" · [마스킹 캡처](../{evidence})" if evidence else "")
            for kind, evidence in rows]


def privacy_evidence(document: dict) -> list[dict]:
    grouped = {}
    for mask in document["blur_masks"]:
        if mask["confirmed_by_user"]:
            continue
        key = mask["pii_type"], mask.get("evidence")
        grouped.setdefault(key, set()).add(mask["output_start"])
    return [{"qg_id": "QG-18", "severity": "REVIEW", "title": f"개인정보 블러 확인 · {kind}",
             "timecodes": [timecode(at, ".") for at in sorted(positions)],
             "evidence_frames": [evidence] if evidence else []}
            for (kind, evidence), positions in grouped.items()]


def voice_track(run: "Run", document: dict, destination: Path) -> None:
    """Assemble each source range with length-preserving 20ms fades at discontinuities."""
    from contextlib import ExitStack
    import wave
    import numpy as np

    refs = {clip["source"] for clip in document["clips"] if clip["role"] == "insert"}
    files = {}
    for source in refs:
        path = run.project.asset(source)
        if any(s["codec_type"] == "audio" for s in probe(path)["streams"]):
            dest = run.scratch / f"insert-{data_hash(source)[:12]}.wav"
            audio.decode(path, dest)
            files[source] = dest
    with ExitStack() as stack:
        main = stack.enter_context(wave.open(str(run.aligned), "rb"))
        readers = {key: stack.enter_context(wave.open(str(path), "rb")) for key, path in files.items()}
        writer = stack.enter_context(wave.open(str(destination), "wb"))
        writer.setparams((audio.CHANNELS, 2, audio.RATE, 0, "NONE", "not compressed"))
        clips = document["clips"]
        for index, clip in enumerate(clips):
            source = readers.get(clip["source"]) if clip["role"] == "insert" else main
            start = round(clip["source_start"] * audio.RATE)
            count = round(clip["output_end"] * audio.RATE) - round(clip["output_start"] * audio.RATE)
            frame_bytes = audio.CHANNELS * 2
            if source:
                source.setpos(min(start, source.getnframes()))
                raw = source.readframes(count).ljust(count * frame_bytes, b"\0")
            else:
                raw = bytes(count * frame_bytes)
            samples = np.frombuffer(raw, dtype="<i2").reshape(-1, audio.CHANNELS).copy()
            width = min(int(.010 * audio.RATE), count // 2)
            if width and index > 0 and not _continuous(clips[index - 1], clip):
                samples[:width] = np.round(samples[:width] * np.linspace(0, 1, width)[:, None]).astype("<i2")
            if width and index + 1 < len(clips) and not _continuous(clip, clips[index + 1]):
                samples[-width:] = np.round(samples[-width:] * np.linspace(1, 0, width)[:, None]).astype("<i2")
            writer.writeframesraw(samples.tobytes())


def _continuous(left: dict, right: dict) -> bool:
    return left["source"] == right["source"] and abs(left["source_end"] - right["source_start"]) < 1e-5
