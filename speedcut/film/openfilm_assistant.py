"""Translate validated timeline changes into native OpenFilm edit operations."""
from __future__ import annotations

from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from speedcut.film import openfilm
from speedcut.media import probe
from speedcut.project import Project, ProjectError
from speedcut.subs import timecode

Token = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
ClipId = Annotated[str, StringConstraints(min_length=1, max_length=160)]
Seconds = Annotated[float, Field(ge=0, le=86400, allow_inf_nan=False)]
SourceSeconds = Annotated[float, Field(ge=0, le=86400, allow_inf_nan=False)]
TIMING = re.compile(r"^((?:\d+:)?\d{2}:\d{2}\.\d{3})\s+-->\s+((?:\d+:)?\d{2}:\d{2}\.\d{3})(.*)$")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClipChange(Strict):
    kind: Literal["clip"]
    id: ClipId
    at: Seconds | None = None
    start: SourceSeconds | None = None
    end: SourceSeconds | None = None
    volume: Annotated[float, Field(ge=0, le=200)] | None = None
    speed: Annotated[float, Field(ge=0.1, le=10)] | None = None


class TrackChange(Strict):
    kind: Literal["track"]
    index: Annotated[int, Field(ge=0, le=127, strict=True)]
    muted: bool


class Split(Strict):
    kind: Literal["split"]
    id: ClipId
    at: Seconds


class Remove(Strict):
    kind: Literal["remove"]
    id: ClipId


class Cut(Strict):
    kind: Literal["cut"]
    start: Seconds
    end: Seconds


class Captions(Strict):
    kind: Literal["caption"]
    index: Annotated[int, Field(ge=1, le=300, strict=True)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=240)] | None = None
    start: Seconds | None = None
    end: Seconds | None = None
    remove: bool = False


Change = Annotated[ClipChange | TrackChange | Split | Remove | Cut | Captions, Field(discriminator="kind")]


class Plan(Strict):
    summary: str = Field(min_length=1, max_length=400)
    changes: list[Change] = Field(max_length=25)


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    header: str
    settings: str
    text: str

    def line(self):
        return f"{self.header}{timecode(self.start, '.')} --> {timecode(self.end, '.')}{self.settings}\n{self.text}"


def _seconds(value):
    seconds = 0.0
    for part in value.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def read_captions(text):
    blocks = []
    for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        for offset, line in enumerate(lines[:2]):
            timing = TIMING.fullmatch(line)
            if timing and not block.startswith(("NOTE", "STYLE", "REGION", "WEBVTT")):
                blocks.append(Cue(_seconds(timing[1]), _seconds(timing[2]), f"{lines[0]}\n" if offset else "",
                                  timing[3], "\n".join(lines[offset + 1:])))
                break
        else:
            blocks.append(block)
    return blocks


def directory(project: Project) -> Path:
    return openfilm.edit_folder(project).parent / "assistant"


def snapshot_folder(folder, data, base, captions, selection):
    durations = {}
    tracks = []
    for index, track in enumerate(data["tracks"]):
        clips = []
        for clip in track.get("clips", []):
            row = {name: clip[name] for name in ("id", "src", "at", "time", "speed", "reverse", "volume") if name in clip}
            file = (folder / row["src"]).resolve()
            if not file.is_relative_to(folder / "assets") or not file.is_file():
                raise ProjectError("OpenFilm에서 사용하는 프로젝트 원본을 찾을 수 없습니다.")
            if not row.get("time") or len(row["time"]) < 2 or row["time"][1] is None:
                if file.name not in durations:
                    durations[file.name] = float(probe(file)["format"]["duration"])
                row["time"] = [(row.get("time") or [0])[0], durations[file.name]]
            row["at"] = row.get("at", 0)
            row["speed"] = row.get("speed") or 1
            row["end_at"] = round(row["at"] + (row["time"][1] - row["time"][0]) / row["speed"], 6)
            clips.append(row)
        tracks.append({"index": index, "title": track.get("attrs", {}).get("title", ""), "locked": bool(track.get("locked")),
                       "muted": bool(track.get("muted")), "hidden": bool(track.get("hidden")), "clips": clips})
    return {"base": base, "revision": openfilm.revision(folder), "tracks": tracks,
            "captions": captions, "selection": selection}


def _fields(clip, start, end, at=None):
    speed = clip["speed"]
    left, right = clip["time"]
    offset, until = (start - clip["at"]) * speed, (end - clip["at"]) * speed
    source = (right - until, right - offset) if clip.get("reverse") else (left + offset, left + until)
    values = {"start": round(source[0], 3), "end": round(source[1], 3)}
    if at is not None:
        values["at"] = round(at, 3)
    return values


def _cut_intervals(start, end, left, right):
    width = right - left
    if end <= left:
        return [(start, end, start)]
    if start >= right:
        return [(start, end, start - width)]
    kept = []
    if start < left:
        kept.append((start, left, start))
    if end > right:
        kept.append((right, end, left))
    return kept


def _clip_properties(clip_id, values):
    return {"op": "props", "edits": [
        {"clip": clip_id, "prop": prop, "value": value} for prop, value in values.items()
    ]}


def _clip_cut(clip, left, right):
    start, end = clip["at"], clip["end_at"]
    kept = [span for span in _cut_intervals(start, end, left, right) if span[1] - span[0] >= .001 / clip["speed"]]
    if not kept:
        return {"op": "remove", "clip": clip["id"]}
    if len(kept) == 2:
        return {"op": "split", "clip": clip["id"], "left": _fields(clip, *kept[0]), "right": _fields(clip, *kept[1])}
    first, last, at = kept[0]
    if (first, last) == (start, end):
        if abs(at - start) < .0005:
            return None
        return {"op": "move", "clip": clip["id"], "at": round(at, 3)}
    return _clip_properties(clip["id"], _fields(clip, first, last, at))


def prepare(request, plan):
    tracks = request["tracks"]
    clips = {clip["id"]: clip for track in tracks for clip in track["clips"]}
    locked = {clip["id"] for track in tracks if track.get("locked") for clip in track["clips"]}
    captions = read_captions(request["captions"]) if request["captions"] is not None else []
    original_cues = [i for i, block in enumerate(captions) if isinstance(block, Cue)]
    ops = []
    cuts = [action for action in plan.changes if isinstance(action, Cut)]
    if len(cuts) > 1 or cuts and any(isinstance(action, (ClipChange, Remove, Split)) and
                                   not (isinstance(action, ClipChange) and set(action.model_dump(exclude_none=True)) <= {"kind", "id", "volume"})
                                   for action in plan.changes):
        raise ProjectError("구간 삭제와 개별 클립의 위치 편집을 따로 요청해 주세요.")
    handled = set()
    for action in plan.changes:
        if isinstance(action, TrackChange):
            if action.index >= len(tracks):
                raise ProjectError("편집안의 트랙을 찾을 수 없습니다.")
            if tracks[action.index]["muted"] != action.muted:
                ops.append({"op": "track", "track": action.index, "field": "muted", "value": action.muted})
        elif isinstance(action, Captions):
            if action.index > len(original_cues) or action.index in handled:
                raise ProjectError("편집안의 자막 번호를 확인해 주세요.")
            handled.add(action.index)
            where = original_cues[action.index - 1]
            cue = captions[where]
            start = cue.start if action.start is None else action.start
            end = cue.end if action.end is None else action.end
            if not action.remove and end - start < .001:
                raise ProjectError("자막의 시작과 끝을 확인해 주세요.")
            captions[where] = None if action.remove else replace(cue, start=start, end=end,
                                                                 text=escape(" ".join(action.text.split())) if action.text else cue.text)
        elif not isinstance(action, Cut):
            clip = clips.get(action.id)
            if clip is None:
                raise ProjectError("편집안의 클립을 찾을 수 없습니다.")
            if action.id in locked:
                raise ProjectError("잠긴 클립입니다. 트랙 잠금을 풀고 다시 요청해 주세요.")
            if isinstance(action, Remove):
                ops.append({"op": "remove", "clip": action.id})
            elif isinstance(action, Split):
                if not clip["at"] + .002 < action.at < clip["end_at"] - .002:
                    raise ProjectError("클립 안의 분할 위치를 지정해 주세요.")
                ops.append({"op": "split", "clip": action.id, "left": _fields(clip, clip["at"], action.at),
                            "right": _fields(clip, action.at, clip["end_at"], action.at)})
            else:
                fields = action.model_dump(exclude={"kind", "id"}, exclude_none=True)
                if "volume" in fields:
                    fields["volume"] /= 100
                if fields:
                    ops.append(_clip_properties(action.id, fields))
    if cuts:
        cut = cuts[0]
        duration = max((clip["end_at"] for clip in clips.values()), default=0)
        if not cut.start < cut.end <= round(duration, 3) or duration - (cut.end - cut.start) < .3:
            raise ProjectError("삭제할 구간을 영상 길이 안에서 지정해 주세요. 영상은 0.3초 이상 남아야 합니다.")
        for clip in clips.values():
            if op := _clip_cut(clip, cut.start, cut.end):
                if clip["id"] in locked:
                    raise ProjectError("삭제 범위에 잠긴 트랙이 있습니다. 잠금을 풀고 다시 요청해 주세요.")
                ops.append(op)
        for index, cue in enumerate(captions):
            if isinstance(cue, Cue):
                kept = _cut_intervals(cue.start, cue.end, cut.start, cut.end)
                captions[index] = replace(cue, start=kept[0][2], end=kept[-1][2] + kept[-1][1] - kept[-1][0]) if kept else None
    updated = "\n\n".join(block.line() if isinstance(block, Cue) else block for block in captions if block is not None) + "\n"
    original = request["captions"]
    canonical = "\n\n".join(block.line() if isinstance(block, Cue) else block for block in read_captions(original)) + "\n" if original is not None else None
    changes = updated if original is not None and updated != canonical else None
    return {"base": request["base"], "revision": request["revision"], "ops": ops, "captions": changes,
            "summary": plan.summary.strip() or "편집안을 만들었습니다.", "applicable": bool(ops or changes)}
