"""Rebuild the changed animation scenes and splice them into the existing footage."""

import json
import math
import re
import shutil

from speedcut.film import direct
from speedcut.media import probe
from speedcut.project import ProjectError, atomic_text, data_hash, file_hash, json_text


SCENE_FIELDS = ("visual", "clip")
PATCH_ID = re.compile(r"[a-f0-9]{64}")


def patch_folder(film, key):
    if not PATCH_ID.fullmatch(key):
        raise ProjectError("부분 렌더 장면 파일을 확인해 주세요.")
    return film / "scene-patches" / key


def cues(script, voice):
    at = .3
    rows = []
    for line in script["lines"]:
        seconds = float(voice["durations"][str(line["id"])])
        if not math.isfinite(seconds) or seconds <= 0:
            raise ProjectError("장면에 사용할 음성 길이를 확인해 주세요.")
        rows.append({"line": line["id"], "start": round(at, 3), "end": round(at + seconds, 3)})
        at += seconds + .15
    return rows


def boundaries(rows):
    return [0., *[(left["end"] + right["start"]) / 2 for left, right in zip(rows, rows[1:])], rows[-1]["end"] + .4]


TIMING_FILE = "animation-timing.json"


def previous_timing(film):
    for path in (film / TIMING_FILE, film / "broll" / "manifest.json"):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved = saved.get("timing", saved)
            if saved.get("cues"):
                return {key: saved[key] for key in ("cues", "visual_segments") if key in saved}
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return None


def _retime(previous, script, voice, matching, *, split):
    revised = cues(script, voice)
    result = {"cues": revised, "reuse_layout": True}
    if not (split or revised != previous["cues"] or previous.get("visual_segments")):
        return result
    old_bounds = boundaries(previous["cues"])
    new_bounds = boundaries(revised)
    old_segments = previous.get("visual_segments") or [
        {"line": row["line"], "source_start": old_bounds[index], "source_end": old_bounds[index + 1]}
        for index, row in enumerate(previous["cues"])
    ]
    by_line = {matching[row["line"]]: row for row in old_segments if row["line"] in matching}
    layouts = []
    for index, cue in enumerate(revised):
        row = by_line.get(cue["line"], {})
        segment = {"line": cue["line"], "source_start": row.get("source_start", 0),
                   "source_end": row.get("source_end", 0), "start": new_bounds[index], "end": new_bounds[index + 1]}
        if row.get("source"):
            segment["source"] = row["source"]
        layouts.append(segment)
    result["visual_segments"] = layouts
    return result


def plan(previous, original, script, voice, positions, *, style, log):
    old_lines = {row["id"]: row for row in original["lines"]}
    new_lines = {row["id"]: row for row in script["lines"]}
    matching = {int(old): new for old, new in positions.items()
                if all(old_lines[int(old)].get(key) == new_lines[new].get(key) for key in SCENE_FIELDS)}
    changed = set(new_lines).difference(matching.values())
    # The ending shares its shot with the previous beat. Update it when that beat was replaced or moved.
    ending = script.get("ending_line_id")
    if ending and len(script["lines"]) > 1:
        previous_line = script["lines"][-2]["id"]
        old_preceding = original["lines"][-2]["id"] if len(original["lines"]) > 1 else None
        if previous_line in changed or matching.get(old_preceding) != previous_line:
            matching = {old: new for old, new in matching.items() if new != ending}
            changed.add(ending)
    result = _retime(previous, script, voice, matching, split=bool(changed))
    if not changed:
        log("기존 장면을 재사용합니다. 바뀐 내레이션 시각과 자막을 합성합니다.")
        return result

    lines = [row for row in script["lines"] if row["id"] in changed]
    durations = {str(row["id"]): voice["durations"][str(row["id"])] for row in lines}
    local_cues = cues({"lines": lines}, {"durations": durations})
    local_bounds = boundaries(local_cues)
    key = data_hash(["script-scenes-v2", style, lines, durations])
    for index, cue in enumerate(local_cues):
        segment = next(row for row in result["visual_segments"] if row["line"] == cue["line"])
        segment.update(source=key, source_start=local_bounds[index], source_end=local_bounds[index + 1])
    result["scene_patch"] = {"source": key, "cues": local_cues}
    log(f"수정된 장면 {len(changed)}개를 렌더할 준비를 마쳤습니다. 기존 장면 {len(matching)}개를 재사용합니다.")
    return result


def render(project, brief, script, voice, style, notes, manifest, *, log):
    patch = manifest.get("scene_patch")
    if not patch:
        return
    film = project.root / "film"
    folder = patch_folder(film, patch["source"])
    output = folder / "concat-visual.mp4"
    validated = folder / ".complete"
    local = patch["cues"]
    expected_end = local[-1]["end"]
    if validated.is_file() and output.is_file() and validated.read_text(encoding="utf-8") == file_hash(output):
        return

    ids = {cue["line"] for cue in local}
    lines = [row for row in script["lines"] if row["id"] in ids]
    patch_script = {**script, "lines": lines, "closing_line_ids": None,
                    "ending_line_id": script.get("ending_line_id") if script.get("ending_line_id") in ids else None}
    durations = {str(row["id"]): voice["durations"][str(row["id"])] for row in lines}
    take = {**voice, "durations": durations, "total_sec": round(sum(durations.values()), 3)}
    audio = folder / "voice"
    audio.mkdir(parents=True, exist_ok=True)
    for row in lines:
        name = f"{row['id']}.wav"
        shutil.copyfile(film / "voice" / name, audio / name)
    atomic_text(audio / "dur.json", json_text(durations))
    atomic_text(audio / "lines.json", json_text([
        {"id": row["id"], "text": row["caption"], "say": row.get("tts") or row["narration"], "voice": voice["voice"]}
        for row in lines
    ]))
    if (poster := film / "poster.jpg").is_file():
        shutil.copyfile(poster, folder / "reference.jpg")
    instructions = (
        "# 일부 장면만 렌더\n"
        "아래 명세는 수정할 장면만 포함합니다. 전체 영상을 새로 만들지 마세요. "
        "장면 번호는 원래 영상의 번호입니다. 파일을 찾을 때도 그 번호를 사용하세요. "
        "이어 붙일 편집용 배경에서는 첫 장면을 특별한 오프닝으로 연출하지 않습니다. "
        "reference.jpg가 있으면 기존 영상의 색·구도 참고 자료로 보세요. "
        "아래 타임코드는 이 부분 영상에서 쓰는 시각입니다. 각 장면의 전환은 "
        "앞 음성이 끝나고 다음 음성이 시작하기 전의 중간 지점을 사용하세요.\n\n"
    )
    doc = direct.brief_markdown({**brief.model_dump(), "seconds": expected_end}, patch_script, take, style,
                                notes, {"cues": local})
    direct.render(folder, instructions + doc, lead=brief.agent, log=log, concat_visual=True, project_id=project.root.name)
    video = next((row for row in probe(output)["streams"] if row["codec_type"] == "video"), None)
    canvas = (1080, 1920) if brief.aspect == "9:16" else (1920, 1080)
    if not video or (video["width"], video["height"]) != canvas or float(video.get("duration") or 0) + .04 < expected_end:
        raise ProjectError("부분 렌더 영상의 크기나 길이가 수정한 장면과 맞지 않습니다.")
    atomic_text(validated, file_hash(output))
