"""Plan and publish a source-footage vertical edit alongside an approved longform."""

from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
import json
from math import ceil, floor
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

from speedcut import quality, subs, video
from speedcut.core.state_manager import StateManager
from speedcut.edit import media
from speedcut.gen import captions
from speedcut.media import VIDEO_CODEC, ffmpeg, probe, send_frames
from speedcut.project import Project, ProjectError, atomic_text, data_hash, file_hash, json_text
from speedcut.qa import Check, Gate, Measurement
from speedcut.stt import Word
from speedcut.timeline import FrameRange, Span


SIZE = (1080, 1920)
HOOK_SECONDS = 1.2
SAFE = {"avoid_top_px": 220, "avoid_bottom_px": 420, "avoid_right_px": 160, "track_face_bbox": True}
PLAN = "shorts_plan.json"
EVENT = re.compile(r"끝냈|완성|절감|줄였|해결|승인|비교|저장|만들|찾았|제거|복원|확인|바뀌|됩니다|했습니다")
CONTEXT = re.compile(r"^(?:지금 화면에서|여기에서|이렇게|먼저|다음으로) ")
PRIVATE = re.compile(r"\S+@\S+|(?:\d[ .-]?){8,}")


def _inputs(project: Project):
    state = StateManager(project).load()
    timeline = project.asset("work/06_edit_timeline.json")
    audit = project.asset("work/09_caption_audit.json")
    report = state.steps.get("12_report")
    if (state.mode == "gen" or not report or report.status != "DONE"
            or not all(path.is_file() for path in (timeline, audit, project.asset("output/final.mp4")))):
        raise ProjectError("EDIT 본편을 완성한 후 세로 쇼츠를 만들 수 있습니다.")
    document = json.loads(timeline.read_text(encoding="utf-8"))
    recognition = json.loads(audit.read_text(encoding="utf-8"))
    stream = next(row for row in probe(project.asset("output/final.mp4"))["streams"] if row["codec_type"] == "video")
    fps = round(Fraction(stream["r_frame_rate"]))
    return document, recognition, fps


def _sentences(document: dict, fps: int) -> list[dict]:
    main = [row for row in document["clips"] if row["role"] == "main"]
    if not main:
        return []
    lower, upper = main[0]["output_start"], main[-1]["output_end"]
    result = []
    for row in document["subtitles"]:
        text = re.sub(r"\s+", " ", row["text"]).strip()
        start, end = row["output_start"], row.get("speech_end", row["output_end"])
        if start < lower or end > upper or end <= start or not text or PRIVATE.search(text):
            continue
        if result and (start - result[-1]["end"] < 1 / fps or not subs.SENTENCE_END.search(result[-1]["text"])):
            result[-1]["text"] += " " + text
            result[-1]["end"] = end
        else:
            result.append({"text": text, "start": start, "end": end})
    return result


def _ranges(sentences: list[dict], fps: int, duration: float) -> list[FrameRange]:
    result = []
    for sentence in sentences:
        start = max(0, round((sentence["start"] - .15) * fps))
        end = min(round(duration * fps), round((sentence["end"] + .15) * fps))
        if result and result[-1].end >= start:
            result[-1] = FrameRange(result[-1].start, max(end, result[-1].end), fps)
        else:
            result.append(FrameRange(start, end, fps))
    return result


def _recommend(project: Project, document: dict, fps: int) -> dict:
    suggestions = _sentences(document, fps)
    candidates = []
    for index, entry in enumerate(suggestions):
        opening = CONTEXT.sub("", entry["text"]).rstrip(" .。")
        if not EVENT.search(opening) or not (8 <= len(opening) <= 44):
            continue
        sequence = []
        for sentence in suggestions[index:]:
            if sequence and sentence["start"] - sequence[-1]["end"] > 6:
                break
            extended = _ranges([*sequence, sentence], fps, document["total_output_duration_sec"])
            if sum(item.count for item in extended) > 60 * fps:
                break
            sequence.append(sentence)
        if len(sequence) < 2:
            continue
        spans = _ranges(sequence, fps, document["total_output_duration_sec"])
        seconds = sum(item.count for item in spans) / fps
        if seconds < 8:
            continue
        output_clocks = []
        for sentence in sequence:
            elapsed = 0.
            for span in spans:
                if span.time.start <= sentence["start"] < span.time.end:
                    output_clocks.append((elapsed + sentence["start"] - span.time.start,
                                          elapsed + sentence["end"] - span.time.start))
                    break
                elapsed += span.time.duration
        pauses = [max(0., b[0] - a[1]) for a, b in zip(output_clocks, output_clocks[1:])]
        candidates.append({"source_start": spans[0].time.start, "source_end": spans[-1].time.end,
                           "target_duration_sec": seconds, "opening_text": opening,
                           "ranges": [[row.start, row.end] for row in spans],
                           "pauses_sec": [round(pause, 3) for pause in pauses],
                           "sentences": sequence})
    ranked = sorted(candidates, key=lambda row: (-row["target_duration_sec"], row["source_start"]))
    picked = []
    for row in ranked:
        if all(abs(row["source_start"] - item["source_start"]) >= 3 for item in picked):
            picked.append(row)
        if len(picked) == 3:
            break
    if not picked:
        raise ProjectError("쇼츠로 만들 연속 발화와 사건형 첫 문장을 찾지 못했습니다.")
    for index, row in enumerate(picked, 1):
        row["id"] = index
    plan = {"source_longform_id": project.root.name, "source_hash": data_hash(document), "fps": fps,
            "face_safe_zones": SAFE, "recommendations": picked}
    plan.update(_selected(plan, 1))
    atomic_text(project.asset(f"work/{PLAN}"), json_text(plan))
    return plan


def _selected(plan: dict, candidate: int) -> dict:
    row = next((item for item in plan["recommendations"] if item["id"] == candidate), None)
    if row is None:
        raise ProjectError("현재 추천 목록에서 쇼츠 번호를 선택해 주세요.")
    seconds = row["target_duration_sec"]
    return {"shorts_id": f"{plan['source_longform_id']}-short-{candidate:02}", "selected_id": candidate,
            "opening_text": row["opening_text"], "opening_text_type": "EVENT",
            "target_duration_sec": seconds, "first_visual_change_sec": HOOK_SECONDS,
            "beats": [{"beat_id": "B01", "start": 0., "end": HOOK_SECONDS, "visual": "hook_panel",
                       "text": row["opening_text"]},
                      {"beat_id": "B02", "start": HOOK_SECONDS, "end": seconds, "visual": "tracked_footage"}]}


def recommend(project: Project) -> Path:
    with project.locked():
        document, _, fps = _inputs(project)
        _recommend(project, document, fps)
    return project.work / PLAN


def _pieces(document: dict, spans: list[FrameRange], fps: int):
    for span in spans:
        for clip in document["clips"]:
            start = max(span.start, round(clip["output_start"] * fps))
            end = min(span.end, round(clip["output_end"] * fps))
            if end > start:
                yield clip["source"], clip["source_start"] + start / fps - clip["output_start"], start, end


def _script(sentences: list[dict], spans: list[FrameRange], recognition: dict) -> list[list[Word]]:
    result = []
    words = [Word(**row) for row in recognition["words"]]
    for sentence in sentences:
        offset = 0.
        for part in spans:
            span = part.time
            if span.start <= sentence["start"] < sentence["end"] <= span.end + .001:
                aligned = subs.align_spoken(sentence["text"], Span(sentence["start"], sentence["end"]),
                                            [word for word in words if word.start < sentence["end"]
                                             and word.end > sentence["start"]])
                result.append([word.shifted(offset - span.start) for word in aligned])
                break
            offset += span.duration
    return result


def overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@dataclass
class Tracker:
    x: float = .5
    y: float = .5
    previous: object = None
    faces: tuple = ()
    last_face_frame: int = -1000
    contained: int = 0
    detected: int = 0
    focus: list | None = None

    def frame(self, raw, i, overlays, detector, cv2, np):
        width, height = SIZE
        sh, sw = raw.shape[:2]
        sample = cv2.resize(raw, (320, max(1, round(sh * 320 / sw))), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
        if i % 5 == 0:
            equalized = cv2.equalizeHist(gray)
            found = detector.detectMultiScale(equalized, scaleFactor=1.15, minNeighbors=5, minSize=(24, 24))
            if len(found):
                self.faces = tuple((x * sw / 320, y * sh / len(gray), (x + w) * sw / 320, (y + h) * sh / len(gray))
                                   for x, y, w, h in (map(int, row) for row in found))
                self.last_face_frame = i
            elif i - self.last_face_frame > 15:
                self.faces = ()
            detail = cv2.convertScaleAbs(cv2.Laplacian(gray, cv2.CV_16S))
            weight = detail.astype(np.float32) * .25
            if self.previous is not None and self.previous.shape == gray.shape:
                weight += cv2.absdiff(gray, self.previous) * 2
            moments = cv2.moments(weight)
            if self.faces:
                face = max(self.faces, key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
                desired = ((face[0] + face[2]) / (2 * sw), (face[1] + face[3]) / (2 * sh))
            elif moments["m00"] > 0:
                desired = (moments["m10"] / moments["m00"] / 320, moments["m01"] / moments["m00"] / len(gray))
            else:
                desired = (.5, .5)
            self.x += .22 * (desired[0] - self.x)
            self.y += .22 * (desired[1] - self.y)
            self.previous = gray
        cw, ch = min(sw, round(sh * width / height)), min(sh, round(sw * height / width))
        left = min(sw - cw, max(0, round(self.x * sw - cw / 2)))
        top = min(sh - ch, max(0, round(self.y * sh - ch / 2)))
        scale_x, scale_y = width / cw, height / ch
        faces = [((x0 - left) * scale_x, (y0 - top) * scale_y,
                  (x1 - left) * scale_x, (y1 - top) * scale_y) for x0, y0, x1, y1 in self.faces]
        margin = 22
        content = (0, 0, width, height)
        contain = any(not (0 <= face[0] < face[2] <= width and 0 <= face[1] < face[3] <= height)
                      or any(overlaps(face, (o[0]-margin, o[1]-margin, o[2]+margin, o[3]+margin)) for o in overlays)
                      for face in faces)
        if contain:
            fit = min(920 / sw, 610 / sh)
            w, h = round(sw * fit), round(sh * fit)
            x, y = (920 - w) // 2, 520 + (610 - h) // 2
            canvas = np.empty((height, width, 3), dtype=np.uint8)
            canvas[:] = (23, 19, 17)
            canvas[y:y + h, x:x + w] = cv2.resize(raw, (w, h), interpolation=cv2.INTER_LINEAR)
            faces = [(x + a * w / sw, y + b * h / sh, x + c * w / sw, y + d * h / sh)
                     for a, b, c, d in self.faces]
            content = (x, y, x + w, y + h)
            self.contained += 1
        else:
            canvas = cv2.resize(raw[top:top + ch, left:left + cw], SIZE, interpolation=cv2.INTER_LINEAR)
        self.detected += bool(faces)
        if self.focus is not None and i % 5 == 0:
            self.focus.append({"frame": i, "crop": [left, top, cw, ch], "content": content,
                               "faces": [[round(v, 2) for v in box] for box in faces], "contain": contain})
        return canvas, faces


def _hook(text: str, layout: video.GenCaptionLayout):
    words = [Word(word, 0., 0.) for word in text.split()]
    lines = captions.lines_for(words, 19, layout)
    if len(lines) > 3 or not all(layout.line_fits(line) for line in lines):
        raise ProjectError("쇼츠 첫 문장을 3줄 이내로 넣을 수 없습니다.")
    image = Image.new("RGBA", (760, len(lines) * 74 + 42))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, image.width - 1, image.height - 1), 27, fill="#16121c", outline="#ffbf57", width=4)
    font = video.caption_font(60)
    for i, line in enumerate(lines):
        draw.text((380, 57 + 74 * i), line, fill="white", font=font, anchor="mm")
    return image, (100, 238)


def _mask(raw, active, cv2):
    height, width = raw.shape[:2]
    for row in active:
        a, b, c, d = row["bbox_norm"]
        left, top = max(0, floor(a * width)), max(0, floor(b * height))
        right, bottom = min(width, ceil(c * width)), min(height, ceil(d * height))
        roi = raw[top:bottom, left:right]
        if roi.size:
            small = cv2.resize(roi, (max(1, (right-left)//32), max(1, (bottom-top)//32)),
                               interpolation=cv2.INTER_AREA)
            roi[:] = cv2.resize(small, (right-left, bottom-top), interpolation=cv2.INTER_NEAREST)


def _render_frames(project, document, spans, layout, cues, effects, opening, tracker, metrics):
    import cv2
    import numpy as np

    cv2.setNumThreads(2)
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if detector.empty():
        raise ProjectError("OpenCV 얼굴 검출 모델을 찾을 수 없습니다.")
    fps = spans[0].fps
    hook = _hook(opening, layout)
    first_change = round(HOOK_SECONDS * fps)
    masks = [row for row in document["blur_masks"] if row.get("enabled", True)]
    i = cue_id = 0
    previous = None
    caption_layer = None
    for path, source_start, start, end in _pieces(document, spans, fps):
        capture = cv2.VideoCapture(str(project.asset(path)))
        if not capture.isOpened():
            capture.release()
            raise ProjectError(f"쇼츠 원본 영상을 열 수 없습니다. {Path(path).name}")
        try:
            source_fps = capture.get(cv2.CAP_PROP_FPS) or fps
            frame_number = round(source_start * source_fps)
            capture.set(cv2.CAP_PROP_POS_FRAMES, frame_number)
            raw = None
            tracker.previous = None
            tracker.faces = ()
            tracker.last_face_frame = -1000
            for source_frame in range(start, end):
                needed = round((source_start + (source_frame - start) / fps) * source_fps)
                if raw is None or frame_number <= needed:
                    while frame_number < needed:
                        capture.grab()
                        frame_number += 1
                    ok, frame = capture.read()
                    frame_number += 1
                    if ok:
                        raw = frame
                    elif raw is None:
                        raise ProjectError(f"쇼츠 원본 프레임을 읽지 못했습니다. {Path(path).name} {needed}")
                frame = raw.copy()
                t = source_frame / fps
                active = [row for row in masks if row["output_start"] <= t < row["output_end"]]
                _mask(frame, active, cv2)
                metrics["masked_frames"] += bool(active)
                while cue_id < len(cues) and i / fps >= cues[cue_id].end:
                    cue_id += 1
                cue = cues[cue_id] if cue_id < len(cues) and cues[cue_id].start <= i / fps else None
                key = None
                if cue:
                    token = next((row["range"] for row in reversed(effects[cue_id]["words"]) if row["start"] <= i / fps), None)
                    key = (cue.text, tuple(token) if token else None)
                if key != previous:
                    caption_layer = None
                    if key:
                        with Image.open(BytesIO(layout.frame(*key, "#ffbf57", 1))) as image:
                            box = image.getbbox()
                            if box:
                                caption_layer = (image.crop(box), (box[0], layout.band[0] + box[1]))
                    previous = key
                layers = [item for item in (hook if i < first_change else None, caption_layer) if item]
                boxes = [(x, y, x + item.width, y + item.height) for item, (x, y) in layers]
                canvas, faces = tracker.frame(frame, i, boxes, detector, cv2, np)
                metrics["face_overlaps"] += sum(overlaps(face, box) for face in faces for box in boxes)
                metrics["safe_violations"] += sum(
                    a < 0 or b < SAFE["avoid_top_px"] or c > SIZE[0] - SAFE["avoid_right_px"]
                    or d > SIZE[1] - SAFE["avoid_bottom_px"] for a, b, c, d in boxes)
                for image, (x, y) in layers:
                    overlay = np.asarray(image, dtype=np.float32)
                    alpha = overlay[:, :, 3:] / 255
                    area = canvas[y:y + image.height, x:x + image.width]
                    area[:] = alpha * overlay[:, :, 2::-1] + (1 - alpha) * area
                if i in (first_change - 1, first_change):
                    sample = cv2.resize(canvas[238:515, 100:860], (190, 69)).astype(np.int16)
                    if i == first_change:
                        metrics["hook_difference"] = round(float(np.abs(sample - last_hook).mean()), 2)
                    else:
                        last_hook = sample
                i += 1
                yield canvas.tobytes()
        finally:
            capture.release()


def render(project: Project, candidate: int = 1) -> Path:
    with project.locked():
        document, recognition, fps = _inputs(project)
        plan_path = project.asset(f"work/{PLAN}")
        plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.is_file() else {}
        if plan.get("source_hash") != data_hash(document):
            plan = _recommend(project, document, fps)
        selected = _selected(plan, candidate)
        row = next(item for item in plan["recommendations"] if item["id"] == candidate)
        spans = [FrameRange(start, end, fps) for start, end in row["ranges"]]
        count = sum(item.count for item in spans)
        snapshot = project.snapshot_original()
        with TemporaryDirectory(prefix=".shorts-", dir=project.work) as directory:
            scratch = Path(directory)
            gate = Gate(scratch, workflow="edit")
            layout = video.GenCaptionLayout(SIZE, True)
            script = _script(row["sentences"], spans, recognition)
            cues, effects = captions.build(script, ["word_highlight"] * len(script), 18,
                                            layout, document["subtitle_rule"]["no_period"], count / fps, gate)
            voice = scratch / "voice.wav"
            media.splice_pcm(project.asset("work/08_final_voice.wav"), voice, spans)
            audio = quality.master_audio(voice, scratch, gate, peak_guard=True)
            picture = scratch / "picture.mp4"
            metrics = {"face_overlaps": 0, "masked_frames": 0, "safe_violations": 0, "hook_difference": 0}
            tracker = Tracker(focus=[])
            send_frames(["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1080x1920", "-framerate", fps,
                         "-i", "pipe:0", "-an", *VIDEO_CODEC, picture],
                        _render_frames(project, document, spans, layout, cues, effects,
                                       selected["opening_text"], tracker, metrics))
            target = scratch / "shorts_edit.mp4"
            media.mux(picture, audio, target)
            valid, info = video.stream_integrity(target, SIZE, fps, cues, expected_frames=count)
            metrics.update({"tracked_face_frames": tracker.detected, "contain_frames": tracker.contained,
                            "external_pip_excluded": bool(document.get("facecam"))})
            gate.add(
                Check(1, lambda: quality.unchanged(project, snapshot), "촬영 원본 해시"),
                Check(20, lambda: Measurement(metrics["face_overlaps"] == metrics["safe_violations"] == 0, metrics),
                      "추적 얼굴·하단·우측 UI에 겹치는 그래픽 0"),
                Check(39, lambda: Measurement(bool(EVENT.search(selected["opening_text"]))
                          and .5 <= HOOK_SECONDS <= 2 and metrics["hook_difference"] >= 3 and count <= 60 * fps
                          and all(pause <= .35 for pause in row["pauses_sec"]),
                          {"type": "EVENT", "change_sec": HOOK_SECONDS, "frame_difference": metrics["hook_difference"],
                           "speech_pauses_sec": row["pauses_sec"], "duration": count / fps}),
                      "사건형 첫 화면 · 0.5~2초 전환 · 문장 무음 ≤0.35초 · 60초 이하"),
                Check("OUTPUT", lambda: Measurement(valid and bool(cues), info), "1080×1920 · A/V · 자막 길이"),
            )
            for stage in ("design", "package", "verify", "publish"):
                gate.run(stage)
            qa = gate.report()[0]
            atomic_text(scratch / "shorts_edit.srt", subs.srt(cues))
            atomic_text(scratch / "shorts_edit_qa.json", json_text({**qa, "tracking": tracker.focus}))
            ffmpeg("-i", target, "-frames:v", "1", scratch / "shorts_edit_cover.png")
            if (existing := project.asset("output/shorts_edit.mp4")).is_file() and file_hash(existing) != file_hash(target):
                project.backup([existing, project.asset("output/shorts_edit.srt"),
                                project.asset("output/shorts_edit_cover.png"), project.asset("output/shorts_edit_qa.json")])
            for name in ("shorts_edit.mp4", "shorts_edit.srt", "shorts_edit_cover.png", "shorts_edit_qa.json"):
                (scratch / name).replace(project.asset(f"output/{name}"))
            atomic_text(plan_path, json_text({**plan, **selected}))
            print(f"EDIT 쇼츠 · {count / fps:.3f}초 · {qa['passed']}/{qa['total']} 통과")
    return project.output / "shorts_edit.mp4"
