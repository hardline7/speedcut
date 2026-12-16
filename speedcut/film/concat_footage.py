"""Build and keep editable Concat versions of animation and Shorts projects."""

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile

from PIL import Image, ImageDraw, ImageFont

from speedcut import renderq
from speedcut.film import captions as subtitles, concat_native, footage, ranking, timeline
from speedcut.media import ffmpeg, probe
from speedcut.project import FONTS, ProjectError, atomic_text, data_hash, file_hash, json_text


def directory(project):
    return project.work / "concat"


def current(project) -> dict | None:
    path = directory(project) / "current.json"
    return timeline.read(path) if path.is_file() else None


def eligible(state) -> bool:
    return timeline.eligible(state) or (state.model_extra.get("film_brief") or {}).get("presentation") == "animation"


def _asset(source: Path, target: Path) -> str:
    if not source.is_file():
        raise ProjectError(f"Concat으로 보낼 원본 파일이 없습니다 · {source.name}")
    if not target.is_file():
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
    return target.name


def _seal(staging: Path, composition: dict) -> str:
    files = staging / "assets"
    base = data_hash([composition, [(p.name, file_hash(p)) for p in sorted(files.iterdir())]])
    atomic_text(staging / "native.json", json_text({"base": base, "composition": composition}))
    return base


def _media(kind, file, start, end, at, gain=1, **props):
    return {"kind": kind, "file": file, "in": start, "out": end, "at": at, "gain": gain, **props}


def _picture(width, height, size, window, crop):
    cropped_w = width * (1 - crop["left"] - crop["right"])
    cropped_h = height * (1 - crop["top"] - crop["bottom"])
    frame_w, frame_h = size
    fit = min(frame_w / cropped_w, frame_h / cropped_h)
    scale = min(frame_w / cropped_w, window[1] / cropped_h) / fit
    return {"crop": crop, "scale": scale, "offset_y": (window[0] + window[1] / 2) / frame_h - .5}


def _ranking_titles(edit):
    plan = edit.ranking
    frame = plan.frame
    seconds = timeline.duration(edit) / timeline.FPS
    overlays = []
    title_font = "BlackHanSans" if frame.font == "display" else "Pretendard"
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    for index, line in enumerate(plan.headline):
        if line:
            title, font = footage._fit(draw, line, frame.scale_title(frame.size), frame.scale_title(46), 875,
                                       bold=frame.font == "display")
            color = frame.accent if index == 1 and not frame.highlight else frame.text_color
            overlays.append({"text": title, "role": "title", "start": 0, "end": seconds,
                             "font": title_font, "max_width": .935,
                             "y": frame.scale_title(271 + index * 119) / footage.HEIGHT - .5,
                             "size": font.size / footage.HEIGHT, "color": color,
                             "align": frame.align, "outline": frame.outline / footage.HEIGHT,
                             "stroke": frame.outline_color, "highlight": frame.highlight,
                             "highlight_color": frame.accent})
    style = ranking.OVERLAY
    top, height = frame.window
    gap = min(style["rowGap"], (height - 2 * style["top"]) // max(1, len(plan.items) - 1))
    for _, item, start, _ in ranking.spans(edit):
        y = (top + style["top"] + (item.rank - 1) * gap) / footage.HEIGHT - .5
        common = {"y": y, "end": seconds, "outline": style["outline"] / footage.HEIGHT,
                  "stroke": style["outlineColor"], "align": "left"}
        number = f"{item.rank}."
        overlays.append({**common, "role": "rank-number", "text": number, "start": 0,
                         "x": style["numberX"] / footage.WIDTH - .5, "font": "BlackHanSans",
                         "size": style["numberSize"] / footage.HEIGHT, "color": style["colors"][item.rank - 1]})
        overlays.append({**common, "role": "rank-label", "text": item.label, "start": start / timeline.FPS,
                         "x": style["labelX"] / footage.WIDTH - .13, "font": "Pretendard", "max_width": .87,
                         "size": style["labelSize"] / footage.HEIGHT, "color": style["labelColor"]})
    return overlays


def _animation_titles(script, width, height, duration):
    from speedcut.film import opening

    lines = [" ".join(line.split()) for line in (script.get("hook_title") or [script["title"]])[:2] if line.strip()]
    if not lines:
        return []
    profile = opening.for_style((script.get("styles") or [""])[0])
    maximum = int(height * profile.size)
    font = ImageFont.truetype(str(FONTS / "NanumBarunGothic.ttf"), maximum)
    longest = max(1, max(font.getlength(line) for line in lines))
    # Leave room for the outline and the native renderer's font metrics before its automatic line wrap.
    size = min(maximum, int(maximum * (width * .82) / longest)) / height
    return [{"text": line, "role": "title", "start": 0, "end": min(duration, 2),
             "y": profile.y + index * profile.size * 1.4, "size": size, "max_width": .92,
             "color": profile.colors[index], "stroke": profile.stroke} for index, line in enumerate(lines)]


def _reuse_opening(project, rows, files, width, height, duration):
    active = current(project)
    if not active:
        return rows
    folder = directory(project) / active["version"]
    try:
        doc = timeline.read(folder / "project/project.concat")
        roles = timeline.read(folder / "roles.json")
        old = sorted((item for item in doc["items"].values() if roles.get(item["lane"]) == "title" and item["start"] == 0),
                     key=lambda item: item.get("picture", {}).get("offset_y", 0))
        prior = [(item, item["content"]["title"]) for item in old]
    except (OSError, KeyError, TypeError, ValueError):
        return rows
    if len(prior) != len(rows):
        return rows
    for row, (item, text) in zip(rows, prior, strict=True):
        family = text.get("font_family", concat_native.FONT)
        if family not in concat_native.FONTS:
            family = concat_native.FONT
        filename, _ = concat_native.FONTS[family]
        _asset(FONTS / filename, files / filename)
        max_size = max(1, round(text.get("font_size", row["size"]) * height))
        font = ImageFont.truetype(str(FONTS / filename), max_size)
        size = min(max_size, math.floor(max_size * width * .85 / max(1, font.getlength(row["text"])))) / height
        row.update(font=family, size=size, y=item.get("picture", {}).get("offset_y", row["y"]),
                   end=min(duration, item["len"] / 705_600_000), color=text.get("color", row["color"]),
                   max_width=text.get("max_width", .92), stroke=text.get("stroke_color", "#11131a"),
                   outline=text.get("stroke_width", .003), weight=text.get("font_weight", 700))
    return rows


def prepare(project, state, draft, staging, *, log=print):
    catalog = timeline.assets(state)
    edit = timeline.checked(timeline.Edit.model_validate(draft["edit"]), catalog, bool(timeline.bed_path(project, draft["bed"])))
    script = timeline.read(project.work / "film_script.json")
    voice = timeline.read(project.work / "film_voice.json")
    research = timeline.read(project.work / "film_research.json")
    layout = ((research.get("edit_reference") or {}).get("analysis") or {}).get("layout") or {}
    window = edit.ranking.frame.window if edit.ranking else footage.frame_window(layout, script["hook_title"])
    brief = state.model_extra["film_brief"]
    fps = timeline.FPS
    length = timeline.duration(edit)
    film = project.root / "film"
    files = staging / "assets"
    files.mkdir()
    _asset(FONTS / "NanumBarunGothic.ttf", files / "NanumBarunGothic.ttf")
    rows, position, shots, used = [], 0, [], {}

    def add(kind, file, start, end, at, gain=1, **props):
        rows.append(_media(kind, file, start, end, at, gain, **props))

    for row in edit.clips:
        clip = catalog[row.asset]
        if edit.ranking:
            item = edit.ranking.items[row.asset]
            clip = {**clip, **item.crop.model_dump(), "credit": item.credit}
        used[row.asset] = clip
        path = film / "clips" / clip["file"]
        streams = probe(path)["streams"]
        info = next((v for v in streams if v["codec_type"] == "video"), None)
        if not info:
            raise ProjectError("원본 영상에서 영상 트랙을 찾을 수 없습니다.")
        source = _asset(path, files / (file_hash(path)[:16] + path.suffix))
        width, height = footage.display_size(info)
        framing = "contain" if edit.ranking else brief.get("framing", "center")
        crop = {key: value / 100 for key, value in footage.frame_crop(clip, width, height, window, framing).items()}
        add("video", source, row.start / fps, min(row.end / fps, clip["duration"]), position / fps,
            0, **_picture(width, height, (footage.WIDTH, footage.HEIGHT), window, crop))
        if clip.get("audio_file"):
            audio = film / "clips" / clip["audio_file"]
            audio_name = _asset(audio, files / (file_hash(audio)[:16] + audio.suffix))
        elif any(stream["codec_type"] == "audio" for stream in streams):
            audio_name = Path(source).stem + "-source.m4a"
            if not (files / audio_name).is_file():
                ffmpeg("-i", path, "-map", "0:a:0", "-vn", "-c:a", "aac", files / audio_name)
        else:
            audio_name = None
        if audio_name:
            add("source", audio_name, row.start / fps, min(row.end / fps, clip["duration"]), position / fps,
                int(brief["audio_mode"] == "source"))
        shots.append({"clip": row.asset, "start": position / fps, "end": (position + row.end - row.start) / fps})
        position += row.end - row.start

    if brief["audio_mode"] == "narration":
        if edit.ranking:
            key, ranking_voice = ranking.make_voice(project, edit.ranking, brief["voice"], log)
            voice_dir = ranking.voice_folder(project, key)
            cues = ranking.voice_cues(edit, ranking_voice, fps)
        else:
            voice_dir = film / "voice"
            source_frames = sum(frames for _, frames in footage.source_timeline(list(catalog.values())))
            cues = timeline.narrator_cues(voice, script, source_frames)
        for cue in cues:
            if cue["start_frame"] >= length:
                continue
            path = voice_dir / f"{int(cue['id'])}.wav"
            file = _asset(path, files / f"voice-{int(cue['id'])}.wav")
            add("narration", file, 0, (min(cue["end_frame"], length) - cue["start_frame"]) / fps,
                cue["start_frame"] / fps, int(not edit.narration_muted))
    if edit.music.enabled:
        bed = timeline.bed_path(project, draft["bed"])
        seconds = (edit.music.end - edit.music.start) / fps
        ffmpeg("-stream_loop", "-1", "-i", bed, "-t", seconds, "-vn", "-c:a", "aac", "-b:a", "192k", files / "bgm.m4a")
        add("music", "bgm.m4a", 0, seconds, edit.music.start / fps, edit.music.volume / 100)
    elif brief["audio_mode"] == "music":
        raise ProjectError("배경 음악을 선택한 뒤 Concat에서 렌더해 주세요.")

    composition = {
        "video": {"width": footage.WIDTH, "height": footage.HEIGHT, "rateNum": fps, "rateDen": 1},
        "media": rows, "duration": length / fps, "title": "\n".join(script["hook_title"]),
        "channel": brief.get("channel_label") or "",
        "captions": [{"start": cue.start / fps, "end": cue.end / fps, "text": cue.text} for cue in edit.captions],
    }
    if edit.ranking:
        for family in ("BlackHanSans", "Pretendard"):
            filename, _ = concat_native.FONTS[family]
            _asset(FONTS / filename, files / filename)
        composition.update(background=edit.ranking.frame.background, overlays=_ranking_titles(edit),
                           captions=[{"start": row["start_frame"] / fps, "end": row["end_frame"] / fps, "text": row["caption"]}
                                     for row in ranking.captions(edit)] if edit.ranking.frame.captions else [])
    composition["captions"] = subtitles.concat_cues(composition["captions"], footage.WIDTH, footage.HEIGHT, fps)
    composition["caption_size"] = subtitles.CONCAT_SIZE
    return _seal(staging, composition), list(used.values()), shots


def _legacy_target(worker):
    """Use the known storage root of an existing Windows app-connected worker."""
    composer = shutil.which(os.environ.get("SPEEDCUT_CONCAT_COMPOSER", ""))
    if not composer or worker["mode"] != "window" or worker["version"] != "0.2.13":
        return None
    try:
        roots = json.loads(os.environ.get("SPEEDCUT_CONCAT_LEGACY_ROOTS", "{}"))
        root = PureWindowsPath(roots[worker["name"]])
    except (KeyError, TypeError, ValueError):
        return None
    if not root.is_absolute() or ".." in root.parts:
        return None
    return composer, root


def workers(*, scenes=False):
    return [row for row in renderq.concat_workers()
            if row["layered"] and (not scenes or row.get("scenes") or _legacy_target(row))]


def _render(project, staging, base, worker, *, log, scenes=False):
    if not renderq.enabled():
        raise ProjectError("Concat PC 렌더 워커 연결을 먼저 설정해 주세요.")
    machine = next((row for row in workers(scenes=scenes) if row["name"] == worker), None)
    if not machine:
        raise ProjectError("Concat 앱과 PC 워커 연결을 확인해 주세요.")
    try:
        if scenes and not machine.get("scenes"):
            composer, root = _legacy_target(machine)
            destination = root / f"SpeedCut-{project.root.name}" / ("타임라인-" + base[:16])
            with TemporaryDirectory(prefix="concat-prepared-") as temp:
                package = Path(temp)
                log(f"스피드컷에서 편집 타임라인을 준비해 {worker}의 Concat 앱으로 보냅니다.")
                concat_native.prepare_snapshot(composer, staging, package, destination)
                return _dispatch(project, package, base, worker, base, log)
        request = f"scene:{base}" if scenes else base
        return _dispatch(project, staging, base, worker, request, log)
    except (KeyError, ValueError, OSError) as exc:
        raise ProjectError("Concat에서 받은 편집 프로젝트와 영상을 확인해 주세요.") from exc


def _dispatch(project, staging, base, worker, request, log):
    final = renderq.wait(staging, concat_native.KIND, "codex", request, project=project.root.name,
                         target_worker=worker, what="Concat 타임라인 렌더", log=log)
    return _commit(project, staging, final, worker, base)


def initial(project, state, draft, *, log):
    online = workers(scenes=timeline.brief_ranking(state))
    if not online:
        raise ProjectError("Concat 앱과 PC 워커가 연결되면 제작을 이어서 해 주세요.")
    preferred = (current(project) or {}).get("worker")
    worker = preferred if preferred in {item["name"] for item in online} else online[0]["name"]
    with TemporaryDirectory(prefix="concat-native-") as tmp:
        staging = Path(tmp)
        base, catalog, shots = prepare(project, state, draft, staging, log=log)
        result = _render(project, staging, base, worker, log=log, scenes=timeline.brief_ranking(state))
        footage._write_credits(project.root / "film", catalog, shots)
        return result


def _animation_background(staging, visual, source_length, length, fps, crop, segments, patches):
    files = staging / "assets"
    name = _asset(visual, files / "배경-애니메이션.mp4")
    traits = {"crop": crop, "scale": 1, "offset_y": 0}
    if not segments:
        segments = [{"start": 0, "end": length, "source_start": 0, "source_end": source_length}]
    rows = []
    for index, segment in enumerate(segments, 1):
        source = segment.get("source")
        if source:
            patch, source_duration = patches[source]
            asset = _asset(patch, files / f"부분-애니메이션-{source}.mp4")
        else:
            patch, source_duration, asset = visual, source_length, name
        at = round(segment["start"] * fps)
        last = round(segment["end"] * fps) if index < len(segments) else round(length * fps)
        source_start = round(segment["source_start"] * fps)
        available = min(round(segment["source_end"] * fps), round(source_duration * fps)) - source_start
        moving = max(0, min(last - at, available))
        if moving:
            rows.append(_media("video", asset, source_start / fps, (source_start + moving) / fps, at / fps, 0, **traits))
        if last - at > moving:
            frame = staging / f"hold-{index}.png"
            hold = files / f"마무리-배경-{index}.mp4"
            sample = max(0, min(source_duration - .12, (source_start + max(0, moving - 2)) / fps))
            ffmpeg("-ss", sample, "-i", patch, "-frames:v", 1, "-threads", 1, frame)
            ffmpeg("-loop", 1, "-framerate", fps, "-i", frame, "-frames:v", last - at - moving,
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", hold)
            frame.unlink()
            rows.append(_media("video", hold.name, 0, (last - at - moving) / fps, (at + moving) / fps, 0, **traits))
    return rows


def prepare_animation(project, script, voice, manifest, track, staging):
    film = project.root / "film"
    visual = film / "concat-visual.mp4"
    if not visual.is_file():
        raise ProjectError("제목·자막을 분리한 애니메이션 배경 영상(concat-visual.mp4)이 없습니다.")
    meta = probe(visual)
    stream = next(row for row in meta["streams"] if row["codec_type"] == "video")
    w, h = stream["width"], stream["height"]
    fps = timeline.FPS
    source_length = float(stream.get("duration") or meta["format"]["duration"])
    last = manifest["cues"][-1]
    ending = last["line"] == script.get("ending_line_id")
    content_end = manifest["cues"][-2]["end"] if ending and len(manifest["cues"]) > 1 else last["end"]
    segments = manifest.get("visual_segments")
    if not segments and source_length + 1 / fps < content_end:
        raise ProjectError("애니메이션 배경 영상이 내레이션보다 짧습니다.")
    if segments:
        length = math.ceil(segments[-1]["end"] * fps) / fps
    elif ending:
        length = max(source_length, math.ceil((last["end"] + .25) * fps) / fps)
    else:
        length = source_length
    files = staging / "assets"
    files.mkdir()
    _asset(FONTS / "NanumBarunGothic.ttf", files / "NanumBarunGothic.ttf")
    empty_crop = dict.fromkeys(("top", "right", "bottom", "left"), 0)
    patches = {}
    if segments:
        from speedcut.film.script_scenes import patch_folder

        for key in dict.fromkeys(segment["source"] for segment in segments if segment.get("source")):
            patch = patch_folder(film, key) / "concat-visual.mp4"
            if not patch.is_file():
                raise ProjectError("부분 렌더 작업에서 저장한 장면을 찾을 수 없습니다.")
            patches[key] = (patch, float(probe(patch)["format"]["duration"]))
    rows = _animation_background(staging, visual, source_length, length, fps, empty_crop, segments, patches)
    captions = []
    lines = {row["id"]: row for row in script["lines"]}
    for cue in manifest["cues"]:
        index = cue["line"]
        file = _asset(film / "voice" / f"{index}.wav", files / f"voice-{index}.wav")
        end = min(cue["end"], length)
        rows.append(_media("narration", file, 0, end - cue["start"], cue["start"]))
        captions.append({"start": cue["start"], "end": end, "text": lines[index]["caption"]})
    effects = film / "sfx.wav"
    if segments:
        for segment in segments:
            key = segment.get("source")
            audio = patches[key][0].with_name("sfx.wav") if key else effects
            if not audio.is_file():
                continue
            start = segment["source_start"]
            available = patches[key][1] if key else source_length
            end = min(segment["source_end"], available, start + segment["end"] - segment["start"])
            if end - start >= 1 / fps:
                name = _asset(audio, files / (f"부분-효과음-{key}.wav" if key else "효과음.wav"))
                rows.append(_media("effects", name, start, end, segment["start"], .5))
    elif effects.is_file():
        rows.append(_media("effects", _asset(effects, files / "효과음.wav"), 0, source_length, 0, .5))
    if track:
        ffmpeg("-stream_loop", "-1", "-i", track, "-t", length, "-vn", "-c:a", "aac", "-b:a", "192k", files / "bgm.m4a")
        rows.append(_media("music", "bgm.m4a", 0, length, 0, .25))
    overlays = _animation_titles(script, w, h, length)
    if manifest.get("reuse_layout"):
        overlays = _reuse_opening(project, overlays, files, w, h, length)
    if h > w and script.get("keywords"):
        overlays.append({"text": " · ".join(script["keywords"][:3]), "role": "ending", "start": max(0, length - .8),
                         "end": length, "y": 0, "size": .047, "color": "#ffd33f"})
    composition = {"video": {"width": w, "height": h, "rateNum": fps, "rateDen": 1}, "media": rows,
                   "duration": length, "overlays": overlays, "caption_y": .34, "caption_size": subtitles.CONCAT_SIZE,
                   "captions": subtitles.concat_cues(captions, w, h, fps)}
    return _seal(staging, composition)


def animation(project, script, voice, manifest, track, *, log):
    online = workers(scenes=True)
    configured = [] if online else [row for row in renderq.concat_workers(configured=True)
                                     if row["layered"] and row["scenes"]]
    choices = online or configured
    if not choices:
        raise ProjectError("배경 영상은 저장했습니다. 애니메이션 합성을 지원하는 Concat PC 워커를 연결해 주세요.")
    with TemporaryDirectory(prefix="concat-animation-") as temp:
        staging = Path(temp)
        base = prepare_animation(project, script, voice, manifest, track, staging)
        preferred = (current(project) or {}).get("worker")
        machine = next((row for row in choices if row["name"] == preferred), choices[0])
        worker = machine["name"]
        if machine["scenes"]:
            if not online:
                log(f"{worker}의 Concat 앱 연결 대기 · 배경 영상 준비 완료 · 연결되면 합성을 자동으로 시작합니다.")
            result = _dispatch(project, staging, base, worker, f"scene:{base}", log)
        else:
            result = _render(project, staging, base, worker, log=log, scenes=True)
        return result


def editable_version(project, version):
    for row in versions(project):
        if row["version"] == version:
            if row["superseded"]:
                raise ProjectError("같은 PC 폴더에 더 새 편집본이 있습니다. 이 버전은 ZIP 백업을 이용해 주세요.")
            return row
    raise ProjectError("저장된 Concat 버전을 찾을 수 없습니다.")


def rerender(project, expected, worker, *, log, source=None, editor=None, local_revision=None, cached=False):
    latest = current(project)
    if not latest or expected != latest["version"]:
        raise ProjectError("최신 Concat 편집 버전을 새로고침해 주세요.")
    if local_revision:
        from speedcut.film import concat_sync
        version = source or expected
        if not editor or not any(v["version"] == version and v["worker"] == worker for v in versions(project)):
            raise ProjectError("원본 버전과 렌더 PC를 확인해 주세요.")
        with TemporaryDirectory(prefix="concat-local-") as tmp:
            staging = Path(tmp)
            base = concat_sync.stage(project, version, editor, local_revision, staging, cached=cached)
            log(f"이 PC의 저장본 {local_revision[:8]}을 {worker}에서 새 버전으로 렌더합니다.")
            return _render(project, staging, base, worker, log=log)
    active = editable_version(project, source or expected)
    if active["worker"] != worker:
        raise ProjectError("편집 프로젝트를 저장한 PC에 연결해 주세요.")
    with TemporaryDirectory(prefix="concat-native-") as tmp:
        staging = Path(tmp)
        snapshot = directory(project) / active["version"]
        shutil.copytree(snapshot / "project", staging / "project")
        concat_native.relink_snapshot(staging / "project", active["path"])
        shutil.copyfile(snapshot / "roles.json", staging / "roles.json")
        atomic_text(staging / "native.json", json_text({"base": active["base"]}))
        return _render(project, staging, active["base"], worker, log=log)


def _commit(project, staging, final, worker, base):
    receipt = timeline.read(staging / "receipt.json")
    roles = timeline.read(staging / "roles.json")
    snapshot = staging / "edit"
    if receipt["base"] != base or not (snapshot / "concat.json").is_file() or file_hash(snapshot / "project.concat") != receipt["document"]:
        raise ProjectError("Concat 편집 프로젝트 버전이 렌더 결과와 일치하지 않습니다.")
    clips = receipt["timeline"]["clips"]
    tracks = {row["id"]: row for row in receipt["timeline"]["tracks"]}
    captions = [{"id": c["id"], "start_frame": round(c["start"] * timeline.FPS),
                 "end_frame": round(c["end"] * timeline.FPS), "caption": c["text"]}
                for c in clips if (roles.get(c["track"]) == "captions" or c.get("caption")) and c.get("text")]
    narration = [c for c in clips if roles.get(c["track"]) == "narration"]
    muted = not any(c.get("volume", 1) > 0 and not c.get("muted") and not tracks[c["track"]].get("muted") for c in narration)
    has_music = any(roles.get(c["track"]) == "music" and c.get("volume", 1) > 0
                    and not c.get("muted") and not tracks[c["track"]].get("muted") for c in clips)
    version = uuid4().hex
    result = {"version": version, "base": base, "worker": worker, "path": receipt["path"],
              "duration": receipt["timeline"]["duration"], "captions": captions, "narration_muted": muted,
              "has_music": has_music, "created": datetime.now(timezone.utc).isoformat()}
    root = directory(project)
    project.mkdir(root)
    with TemporaryDirectory(prefix="new-version-", dir=root) as tmp:
        temp = Path(tmp)
        shutil.move(snapshot, temp / "project")
        shutil.copyfile(staging / "roles.json", temp / "roles.json")
        shutil.copyfile(final, temp / "final.mp4")
        with ZipFile(temp / "edit.zip", "w", compression=ZIP_STORED) as archive:
            for asset in sorted((temp / "project").rglob("*")):
                if asset.is_file():
                    archive.write(asset, asset.relative_to(temp / "project").as_posix())
            assets = temp / "project" / "assets"
            for name, (filename, license_file) in concat_native.FONTS.items():
                if (assets / f"font-{filename}").is_file():
                    archive.write(FONTS / license_file, f"assets/{name}-OFL.txt")
        atomic_text(temp / "version.json", json_text(result))
        temp.rename(root / version)
    with TemporaryDirectory(prefix="concat-final-", dir=project.output) as tmp:
        ready = Path(tmp) / "video.mp4"
        shutil.copyfile(root / version / "final.mp4", ready)
        timeline.replace_video(project, ready)
    atomic_text(root / "current.json", json_text(result))
    return result


def versions(project):
    root = directory(project)
    if not root.is_dir():
        return []
    versions = [timeline.read(p / "version.json") for p in root.iterdir()
                if re.fullmatch(r"[a-f0-9]{32}", p.name) and (p / "version.json").is_file()]
    versions.sort(key=lambda row: row["created"], reverse=True)
    # Renders from the same editable timeline share a mutable folder on the PC.
    seen = set()
    for row in versions:
        key = row["worker"], PureWindowsPath(row["path"])
        row["superseded"] = key in seen
        seen.add(key)
    return versions
