"""Replace speech in an existing Concat version while copying the finished picture stream."""

import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
from tempfile import TemporaryDirectory

from speedcut.film import concat_footage, concat_native
from speedcut.film.concat_edit import Mcp
from speedcut.media import ffmpeg, probe
from speedcut.project import atomic_text, data_hash, file_hash, json_text

TICKS = 705_600_000
VOICE = re.compile(r"voice-(\d+)\.wav")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def changed_voice(original, revised):
    if not original or original.get("hook_title") != revised.get("hook_title"):
        return set()
    if len(original["lines"]) != len(revised["lines"]):
        return set()
    changed = set()
    for left, right in zip(original["lines"], revised["lines"], strict=True):
        if any(left.get(key) != right.get(key) for key in ("id", "caption", "visual", "clip")):
            return set()
        if (left.get("tts") or left["narration"]) != (right.get("tts") or right["narration"]):
            changed.add(right["id"])
    return changed


def _audio_inputs(doc, roles, snapshot):
    result = []
    for item in doc["items"].values():
        reference = item["content"].get("media")
        if not reference:
            continue
        media = doc["media"][reference["media"]]
        track = doc["lanes"][item["lane"]]
        sound = item.get("sound", {})
        gain = sound.get("volume", 1)
        if gain <= 0 or sound.get("muted") or track.get("muted") or not media.get("has_sound", False):
            continue
        # Preserve more complex hand-edited mixes by leaving them to the native renderer.
        if set(sound) - {"volume", "muted"} or set(reference) != {"media"} or set(track) - {"sequence", "order", "muted", "name"}:
            return None
        if roles.get(item["lane"]) not in {"narration", "music", "effects", "source"}:
            return None
        relative = Path(media["path"])
        if relative.parent != Path("assets") or not (snapshot / relative).is_file():
            return None
        match = VOICE.fullmatch(media.get("name", "")) if roles.get(item["lane"]) == "narration" else None
        result.append({"voice": int(match[1]) if match else None, "begin": item["start"] / TICKS,
                       "seconds": item["len"] / TICKS, "gain": gain, "asset": snapshot / relative})
    return result


def apply(project, original, script, take, *, log):
    changed = changed_voice(original, script)
    active = concat_footage.current(project)
    composer = shutil.which(os.environ.get("SPEEDCUT_CONCAT_COMPOSER", ""))
    if not changed or not active or not composer or active["narration_muted"]:
        return None
    old = concat_footage.directory(project) / active["version"]
    with TemporaryDirectory(prefix="script-audio-") as temporary:
        stage = Path(temporary)
        snapshot = stage / "edit"
        shutil.copytree(old / "project", snapshot)
        shutil.copyfile(old / "roles.json", stage / "roles.json")
        document = snapshot / "project.concat"
        doc = _read(document)
        audio = _audio_inputs(doc, _read(stage / "roles.json"), snapshot)
        replacements = [row for row in audio or [] if row["voice"] in changed]
        if len(replacements) != len(changed) or {row["voice"] for row in replacements} != changed:
            return None
        durations = take["durations"]
        if any(not .55 <= durations[str(row["voice"])] / row["seconds"] <= 1.35 for row in replacements):
            return None
        hashes = []
        for row in replacements:
            line, seconds = row["voice"], row["seconds"]
            speed = max(1, durations[str(line)] / seconds)
            fixed = stage / f"voice-{line}.wav"
            ffmpeg("-i", project.root / "film" / "voice" / f"{line}.wav", "-af", f"atempo={speed:.6f},apad",
                   "-t", seconds, "-ar", 24_000, "-ac", 1, "-c:a", "pcm_s16le", fixed)
            fixed.replace(row["asset"])
            hashes.append((line, file_hash(row["asset"])))

        args, filters, pads = [], [], []
        for index, row in enumerate(audio, 1):
            args += ["-i", row["asset"]]
            label = f"a{index}"
            delay_samples = round(row["begin"] * 48_000)
            filters.append(f"[{index}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                           f"atrim=duration={row['seconds']},volume={row['gain']},adelay={delay_samples}S:all=1[{label}]")
            pads.append(f"[{label}]")
        duration = active["duration"]
        filters.append("".join(pads) + f"amix=inputs={len(pads)}:normalize=0,apad,atrim=duration={duration}[audio]")
        final = stage / "final.mp4"
        ffmpeg("-i", old / "final.mp4", *args, "-filter_complex", ";".join(filters),
               "-map", "0:v:0", "-map", "[audio]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", final)
        if not math.isclose(float(probe(final)["format"]["duration"]), duration, abs_tol=.08):
            return None

        concat_native.relink_snapshot(snapshot, str(snapshot))
        with Mcp(composer, stage) as mcp:
            path = str(snapshot)
            mcp.call("project_open", path=path)
            try:
                timeline = mcp.call("timeline_read", path=path)["timeline"]
            finally:
                mcp.call("project_close", path=path, save=False)
        atomic_text(document, json_text(doc))
        base = data_hash([active["base"], sorted(hashes)])
        previous_path = PureWindowsPath(active["path"]) if PureWindowsPath(active["path"]).drive else Path(active["path"])
        destination = previous_path.with_name("타임라인-" + base[:16])
        atomic_text(stage / "receipt.json", json_text({"path": str(destination), "timeline": timeline,
                   "base": base, "document": file_hash(document)}))
        log(f"바뀐 음성 {len(changed)}줄만 교체했습니다. 기존 영상 프레임을 그대로 사용합니다.")
        return concat_footage._commit(project, stage, final, active["worker"], base)
