"""EDIT 08–13, from approved assembly to the manual upload checklist."""

import json
from pathlib import Path
from shutil import copyfile
from typing import TYPE_CHECKING

from PIL import Image

from speedcut import audio, quality, subs, video
from speedcut.edit import audit, composition, cuts, editorial, media, package, translation
from speedcut.media import ffmpeg
from speedcut.motion import renderer
from speedcut.pipeline import s05_content_cut as content, s06_visual_fx as edl, s07_10_render as render
from speedcut.project import ProjectError, atomic_text, data_hash, file_hash, json_text
from speedcut.qa import Check, Measurement, Verdict, issues
from speedcut.stt import Word
from speedcut.timeline import Span

if TYPE_CHECKING:
    from speedcut.edit.workflow import Run

ASSEMBLE = "08_reedit"
VERIFY = "09_verify"
FINAL = "10_final_render"
PACKAGE = "11_package"
REPORT = "12_report"
UPLOAD = "13_upload"
TIMELINE = "06_edit_timeline.json"
DRAFT_TIMELINE = "06_draft_timeline.json"
REVISIONS = "08_revisions.json"


def revisions(run: "Run") -> dict:
    return run.read(REVISIONS) if run.work(REVISIONS).is_file() else {}


def revision_inputs(run: "Run", decisions: dict) -> list:
    paths = []
    for field, path_key in (("insertions", "source"), ("motion_overlays", "scene_file"), ("sfx", "source")):
        paths.extend(row[path_key] for row in decisions.get(field, []))
    if decisions.get("bgm"):
        paths.append(decisions["bgm"])
    return [(name, file_hash(run.project.asset(name))) for name in dict.fromkeys(paths)]


def _clear(run: "Run", *ids) -> None:
    for number in ids:
        run.gate.results.pop(number, None)
        run.gate.registry.pop(number, None)


def assemble(run: "Run") -> None:
    changes = revisions(run)
    plan = run.work("04_05_cut_plan.json")
    baseline = run.work(DRAFT_TIMELINE)
    full = run.work(TIMELINE)
    voice = run.work("08_final_voice.wav")
    key = data_hash([2, file_hash(baseline), changes, revision_inputs(run, changes)])
    if changes:
        _clear(run, *range(13, 26), 27)
    with run.manager.step(run.state, ASSEMBLE, key, [full, voice], gate=run.gate) as cached:
        if not cached:
            if not changes:
                copyfile(baseline, full)
                copyfile(run.work("06_draft_voice.wav"), voice)
            else:
                track = cuts.timeline(content.load_plan(plan).cuts, run.reference.duration, run.fps)
                words = [Word(**row) for row in run.read("04_clean_cut.json")["words"]]
                document = composition.build(run, track, words, run.read("06_source_analysis.json"),
                                             changes, run.read(DRAFT_TIMELINE)["version"] + 1)
                run.write(TIMELINE, document)
                base = run.read(DRAFT_TIMELINE)
                if [(row["source"], row["source_start"], row["source_end"]) for row in document["clips"]] == [
                    (row["source"], row["source_start"], row["source_end"]) for row in base["clips"]
                ]:
                    copyfile(run.work("06_draft_voice.wav"), voice)
                else:
                    composition.voice_track(run, document, voice)
    document = run.read(TIMELINE)
    run.gate.review_sections = [("개인정보 블러", composition.privacy_rows(document)),
                                *[section for section in run.gate.review_sections if section[0] != "개인정보 블러"]]


def _mix(run: "Run", document: dict, voice: Path) -> Path:
    mixed = voice
    options = document["audio_mix"]
    duration = document["total_output_duration_sec"]
    if document.get("bgm"):
        bed, mixed = run.scratch / "edit-bed.wav", run.scratch / "edit-bgm.wav"
        music = run.project.asset(document["bgm"])
        audio.duck_bgm(voice, music, bed, duration, duck_db=options["bgm_duck_db"])
        audio.mix_bgm(voice, bed, mixed)
    if effects := document.get("sfx"):
        inputs = ["-i", mixed]
        filters = []
        for index, row in enumerate(effects, 1):
            time = composition._time(row["at"], duration)
            inputs.extend(["-i", run.project.asset(row["source"])])
            filters.append(f"[{index}:a]volume={options['sfx_gain_db']}dB,adelay={round(time*1000)}:all=1[fx{index}]")
        joined = "".join(f"[fx{i}]" for i in range(1, len(effects) + 1))
        filters.append(f"[0:a]{joined}amix=inputs={len(effects)+1}:duration=first:normalize=0[a]")
        mixed = run.scratch / "edit-mixed.wav"
        ffmpeg(*inputs, "-filter_complex", ";".join(filters), "-map", "[a]",
               "-ar", audio.RATE, "-ac", audio.CHANNELS, "-c:a", "pcm_s16le", mixed)
    return mixed


def _picture(run: "Run", document: dict, cues: list, target: Path) -> list[Path]:
    files = render.render_chunks(run.project, document, cues, run.reference.path,
                                 run.reference.video, run.work("08_final_voice.wav"), run.full_size,
                                 run.fps, run.scratch, run.log, draft=False)
    picture_index = run.work("09_picture_inputs.json")
    signature = [file_hash(f) for f in files]
    previous = json.loads(picture_index.read_text()) if picture_index.is_file() else {}
    if previous.get("chunks") != signature or not target.is_file() or file_hash(target) != previous.get("sha256"):
        staged = run.scratch / "final-picture.mp4"
        video.concat(files, run.scratch, staged)
        staged.replace(target)
        atomic_text(picture_index, json_text({"chunks": signature, "sha256": file_hash(target)}))
    else:
        run.log("VIDEO COPY · 청크 변경 없음")
    return files


def _master(run: "Run", document: dict, target: Path) -> None:
    voice = run.work("08_final_voice.wav")
    mix = {key: document.get(key) for key in ("audio_mix", "sfx", "bgm", "mix_hashes")}
    key = data_hash([2, file_hash(voice), mix])
    sidecar = run.work("09_master_cache.json")
    record = run.read(sidecar.name) if sidecar.is_file() else {}
    cached = record.get("key") == key and target.is_file() and record.get("sha256") == file_hash(target)
    if cached:
        run.gate.restore(record["checks"])
        run.log("AUDIO MASTER HIT")
        return
    mixed = _mix(run, document, voice)
    enabled = bool(document.get("bgm") or document.get("sfx"))
    run.gate.add(Check(31, lambda: Measurement(True if enabled else None, mix["audio_mix"],
                                               "BGM 사이드체인·SFX 게인 적용"),
                       "음성 우선 믹스"))
    run.gate.run("mix")
    result = quality.master_audio(mixed, run.scratch, run.gate, peak_guard=True)
    result.replace(target)
    atomic_text(sidecar, json_text({"key": key, "sha256": file_hash(target),
                                   "checks": [run.gate.results[n] for n in (29, 30, 31)]}))


def _contact(run: "Run", picture: Path, output: Path, duration: float) -> None:
    ffmpeg("-i", picture, "-vf", f"fps={9/max(1.,duration):.9f},scale=320:-2,tile=3x3",
           "-frames:v", 1, "-update", "1", output)


def _editorial_receipt(run: "Run") -> dict:
    path = run.work(editorial.RECEIPT)
    return editorial.read(path) if path.is_file() else {}


def verify(run: "Run") -> None:
    timeline = run.read(TIMELINE)
    authored = package.load(run.work(editorial.PACKAGE_INPUT), timeline, _editorial_receipt(run))
    document = package.with_chapters(timeline, authored)
    cues = edl.read_cues(document)
    duration = document["total_output_duration_sec"]
    picture, master = run.work("09_picture.mp4"), run.work("09_audio_master.m4a")
    qa_sheet = run.work("09_contact_sheet.jpg")
    audio_sidecar = run.work("09_master_cache.json")
    picture_index = run.work("09_picture_inputs.json")
    recognizer = run.recognizer()
    key = data_hash([5, file_hash(run.work(TIMELINE)), document["chapters"], file_hash(run.work("08_final_voice.wav")),
                     run.full_size, run.fps, recognizer.fingerprint])
    outputs = [picture, master, qa_sheet, audio_sidecar, picture_index,
               *render.chunk_outputs(run.project, document, draft=False)]
    _clear(run, 26, 29, 30, 31, 33, 34, 35, "OUTPUT")
    with run.manager.step(run.state, VERIFY, key, outputs, gate=run.gate) as cached:
        if cached:
            return
        chunks = _picture(run, document, cues, picture)
        _master(run, document, master)
        voice_hash = file_hash(run.work("08_final_voice.wav"))
        recognition = run.work("09_caption_audit.json")
        old_audit = run.read(recognition.name) if recognition.is_file() else {}
        master_hash = file_hash(master)
        mix = document["audio_mix"]

        def compare() -> Measurement:
            same_voice = old_audit.get("voice") == voice_hash and old_audit.get("model") == recognizer.fingerprint
            controls = {"sfx": document["sfx"], "bgm": document["bgm"], "mix_hashes": document["mix_hashes"]}
            previous = old_audit.get("mix", {})
            reduced_mix = (old_audit.get("controls") == controls
                           and all(mix[key] <= previous.get(key, float("-inf"))
                                   for key in ("sfx_gain_db", "bgm_duck_db")))
            current = {"voice": voice_hash, "master": master_hash, "model": recognizer.fingerprint,
                       "mix": mix, "controls": controls, "clocks": audit.group_windows(document),
                       "source": file_hash(run.aligned), "speech_clips": audit.speech_clips(document)}
            if same_voice and (old_audit.get("master") == master_hash or reduced_mix):
                words = [Word(**item) for item in old_audit["words"]]
                scopes = []
            else:
                try:
                    can_scope = not any((controls["sfx"], controls["bgm"],
                                         old_audit.get("controls", {}).get("sfx"),
                                         old_audit.get("controls", {}).get("bgm")))
                    same_mix = old_audit.get("controls") == controls and previous == mix
                    words, scopes = audit.speech_words(old_audit if can_scope or same_mix else {}, current,
                                                       recognizer, master, run.scratch, duration,
                                                       restore_only=not can_scope)
                except ProjectError as exc:
                    return Measurement(False, detail=f"최종 오디오 재-STT 확인이 필요합니다. {exc}")
            if scopes or not old_audit.get("speech_clips") or not old_audit.get("source"):
                run.write(recognition.name, {**current, "words": [vars(word) for word in words],
                                             "scopes": [vars(scope) for scope in scopes]})
            run.log(f"QG-26 STT 범위 · {[(round(s.start, 3), round(s.end, 3)) for s in scopes]}")
            return issues(subs.similarity_issues(cues, words, .60), "최종 오디오 재-STT 또는 검증된 시각 재사용")

        motion = [row for row in document["motion_overlays"] if row["enabled"]]
        insertions = [row for row in document["clips"] if row["role"] == "insert"]
        sizes = {name: json.loads(path.with_suffix(".json").read_text())["frames"]
                 for name, path in zip(render.group_clips(document), chunks, strict=True)}
        insertion_ids = sorted({row["insertion_id"] for row in insertions})
        expected_frames = round(duration * run.fps)
        frame_issues = []
        if sum(sizes.values()) != expected_frames:
            frame_issues.append({"timecode": 0, "expected": expected_frames, "actual": sum(sizes.values())})
        motion_issues = [row["id"] for row in motion
                         if renderer.placeholder(run.project.asset(row["scene_file"]).read_text(encoding="utf-8"))]
        sheet_key = data_hash([file_hash(picture), duration])
        scan = run.work("09_visual_audit.json")
        previous_scan = run.read(scan.name) if scan.is_file() else {}

        signature = audit.visual_signature(document, run.full_size, run.fps)

        def frame_measurement() -> Measurement:
            if frame_issues:
                return issues(frame_issues, "본편 프레임 수가 일치하지 않습니다.")
            trusted = previous_scan.get("signature") if not previous_scan.get("issues") else None
            scopes = audit.picture_scopes(trusted, signature, duration)
            found = [item for scope in scopes for item in video.frame_issues(picture, scope, [])]
            run.write(scan.name, {"key": sheet_key, "signature": signature, "issues": found,
                                  "scopes": [vars(scope) for scope in scopes]})
            run.log(f"QG-33 프레임 검사 범위 · {[(round(s.start, 3), round(s.end, 3)) for s in scopes]}")
            return issues(found, "의도하지 않은 정지·검은 화면")

        insert_ok = all(round((group[-1]["output_end"] - group[0]["output_start"]) * run.fps) == sizes[name]
                        for name, group in render.group_clips(document).items() if group[0]["role"] == "insert")
        run.gate.add(
            Check(26, compare, "변경 범위 재-STT · 나머지 검증값 재사용 · 큐 유사도 ≥ 0.60", Verdict.ESCALATE),
            Check(33, frame_measurement, "정지·블랙 0건"),
            Check(34, lambda: Measurement(not motion_issues, motion_issues), "견본 문구 0건"),
            Check(35, lambda: Measurement(insert_ok and insertion_ids == list(range(1, len(revisions(run).get("insertions", []))+1)),
                                          insertion_ids), "등록된 삽입 클립 전부 렌더"),
        )
        run.gate.run("design")
        run.gate.run("verify")
        if previous_scan.get("key") != sheet_key or not qa_sheet.is_file():
            _contact(run, picture, qa_sheet, duration)


def publish(run: "Run") -> None:
    document = run.read(TIMELINE)
    picture, master = run.work("09_picture.mp4"), run.work("09_audio_master.m4a")
    target = run.project.output / "final.mp4"
    key = data_hash([1, file_hash(picture), file_hash(master), run.original])
    _clear(run, "OUTPUT", 1, 36)
    with run.manager.step(run.state, FINAL, key, [target], gate=run.gate) as cached:
        if cached:
            return
        staging = run.scratch / "final.mp4"
        media.mux(picture, master, staging)
        run.gate.add(
            Check("OUTPUT", lambda: Measurement(*video.stream_integrity(
                staging, run.full_size, run.fps, edl.read_cues(document),
                expected_frames=round(document["total_output_duration_sec"] * run.fps),
            )), "해상도·fps·프레임 수·A/V 길이"),
            Check(1, lambda: quality.unchanged(run.project, run.original), "원본 해시 불변"),
            Check(36, lambda: quality.backup(run.project, [target, *[
                run.project.output / name for name in ("final.srt", "final_en.srt", "final_ja.srt", "metadata.md")
            ], *sorted((run.project.output / "thumbnails").glob("thumb_*.png"))]), "직전 본편·자막·메타데이터 보관"),
        )
        for name in ("verify", "publish", "prepare"):
            run.gate.run(name)
        staging.replace(target)


def deliverables(run: "Run") -> None:
    timeline = run.read(TIMELINE)
    kit_path = run.work(editorial.PACKAGE_INPUT)
    receipt = _editorial_receipt(run)
    authored = package.load(kit_path, timeline, receipt)
    translation_paths = {language: run.work(name) for language, name in translation.LANG_FILES.items()}
    files, unreadable = {}, []
    for language, path in translation_paths.items():
        if path.is_file():
            try:
                files[language] = editorial.read(path)
            except (OSError, ValueError, ProjectError):
                unreadable.append(language)
    rows = editorial.cue_rows(timeline)
    source_hash = editorial.cue_hash(rows)
    translations_accepted = receipt.get("translations", {})
    current_hashes = {lang: file_hash(path) for lang, path in translation_paths.items() if path.is_file()}
    if not run.strict_editorial:
        for language, file in files.items():
            accepted = translations_accepted.get(language, {})
            if (file.get("source_hash") != source_hash and accepted.get("sha256") == current_hashes[language]
                    and editorial.same_speech(rows, accepted.get("cues", []))):
                translated = file["cues"]
                files[language] = {**file, "source_hash": source_hash, "cues": [
                    {**item, **{key: source[key] for key in ("id", "start", "end")}}
                    for item, source in zip(translated, rows, strict=True)]}
    stale = any(file.get("source_hash") != source_hash for file in files.values())
    key = data_hash([6, timeline["clips"], timeline["blur_masks"], timeline["style"], timeline["chapters"],
                     source_hash, file_hash(kit_path) if kit_path.is_file() else None, current_hashes,
                     translation.fallback_fingerprint() if len(files) < len(translation.LANGUAGES) else [],
                     run.state.ai_generated_assets_used])
    missing = [lang for lang in translation.LANGUAGES if lang not in files and lang not in unreadable]
    if not authored or (stale and not run.strict_editorial) or (
        rows and any(not translation.fallback_available(lang) for lang in missing)
    ):
        run.manager.wait_for_claude(run.state, PACKAGE, key,
            "Claude 작성 대기 · edit export-cues 및 edit export-package-context로 현재 입력을 확인해 주세요.")
        return

    output = run.project.output
    paths = [output / name for name in ("final.srt", "final_en.srt", "final_ja.srt", "metadata.md",
                                       "thumbnail_selection.json")]
    paths.extend(output / "thumbnails" / f"thumb_{i:02}.png" for i in range(1, 4))
    receipt_path = run.work(editorial.RECEIPT)
    with run.manager.step(run.state, PACKAGE, key, [*paths, receipt_path], gate=run.gate) as cached:
        if cached:
            return
        faults = [{"language": lang, "reason": "invalid_json"} for lang in unreadable]
        faults.extend(translation.validate(rows, files, source_hash))
        used_mt = []
        if not faults:
            for language in missing:
                texts = translation.fallback([row["text"] for row in rows], language)
                files[language] = {"source_language": "ko", "language": language, "source_hash": source_hash,
                                   "cues": [{**{field: row[field] for field in ("id", "start", "end")}, "text": text}
                                            for row, text in zip(rows, texts, strict=True)]}
                if rows:
                    used_mt.append(language)
            faults.extend(translation.validate(rows, {lang: files[lang] for lang in missing}, source_hash))
        run.gate.add(Check(28, lambda: Measurement(
            not faults and not used_mt,
            faults or {"claude": [lang for lang in files if lang not in used_mt], "local_mt": used_mt, "cues": len(rows)},
            "번역 입력 불일치 또는 환각 패턴" if faults else "기계 번역 — 검수 필요" if used_mt else "Claude 한국어 직접 번역",
        ), "큐·타임코드·길이 비율·중복·웹 문구·숫자·용어", Verdict.BLOCK if faults else Verdict.ESCALATE))
        run.gate.run("package")

        document = package.with_chapters(timeline, authored)
        pending = run.scratch / "package"
        pending.mkdir()
        cues = edl.read_cues(document)
        atomic_text(pending / "final.srt", subs.srt(cues))
        for language, file in files.items():
            atomic_text(pending / f"final_{language}.srt", subs.srt(translation.aligned(cues, file)))
        duration = document["total_output_duration_sec"]
        picture_a, picture_b = pending / "sample-a.png", pending / "sample-b.png"
        backgrounds = [
            editorial.preview_frame(run.project, document, instant, path, size=(1280, 720))
            for instant, path in ((duration / 3, picture_a), (duration * .6, picture_b))
        ]
        face = None
        if run.work("02_style_face.jpg").is_file():
            with Image.open(run.work("02_style_face.jpg")) as image:
                face = image.convert("RGB")
            backgrounds.append({"layer": "masked_face_source", "burned_subtitles": 0})
        with Image.open(picture_a) as first, Image.open(picture_b) as second:
            thumbs = package.build(pending / "thumbnails", first, second, authored, document,
                                   ai=run.state.ai_generated_assets_used, face=face,
                                   portrait=run.state.mode == "shorts", backgrounds=backgrounds)
        chapters = [row["output_start"] for row in document["chapters"]]
        disclosure = (pending / "metadata.md").read_text(encoding="utf-8")
        run.gate.add(
            Check(37, lambda: Measurement(chapters == sorted(set(chapters))
                                          and all(0 <= n < duration for n in chapters), chapters),
                  "목차 시각 오름차순·최종 길이 내"),
            Check(38, lambda: Measurement(len(thumbs["candidates"]) == 10 and len(thumbs["design_scores"]) == 13
                                          and len(set(thumbs["templates"])) == 3
                                          and thumbs["word_splits"] == thumbs["burned_subtitle_overlaps"] == 0
                                          and len(thumbs["typography"]) == 3
                                          and all(item["main_height_ratio"] >= package.TITLE_RATIO
                                                  and item["smallest_line_ratio"] >= package.TITLE_RATIO
                                                  and item["weight"] >= package.TITLE_WEIGHT
                                                  and item["contrast"] >= 4.5 and item["outline_px"] > 0
                                                  for item in thumbs["typography"]),
                                          {"templates": thumbs["templates"], "word_splits": thumbs["word_splits"],
                                           "burned_subtitle_overlaps": thumbs["burned_subtitle_overlaps"],
                                           "typography": thumbs["typography"]}),
                  "문구 10→3 · 썸네일 3장 · 어절·겹침 0 · 글자 높이 18% · 굵기 800 · 대비 4.5:1"),
            Check(40, lambda: Measurement("Made with AI" in disclosure if run.state.ai_generated_assets_used else None),
                  "AI 장면 사용 시 Made with AI"),
        )
        run.gate.run("package")
        run.gate.run("verify")
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            (pending / path.relative_to(output)).replace(path)
        run.write(receipt_path.name, {
            "package": {"sha256": file_hash(kit_path), "chapters": editorial.chapter_rows(timeline), "cues": rows},
            "translations": {lang: {"sha256": digest, "cues": rows}
                             for lang, digest in current_hashes.items() if lang not in used_mt},
        })


def report(run: "Run") -> None:
    document = run.read(TIMELINE)
    qa = run.work("09_qa_report.json")
    files = [qa, run.project.output / "qa.json", run.project.output / "review_list.md",
             run.project.output / "edit_report.md"]
    key = data_hash([2, file_hash(run.work(TIMELINE)), run.gate.report()[0],
                     run.project.output.joinpath("final.mp4").stat().st_mtime_ns])
    with run.manager.step(run.state, REPORT, key, files) as cached:
        if cached:
            return
        run.gate.write()
        structured = run.gate.structured(run.manager.run_id)
        structured["review_list_top"][:0] = composition.privacy_evidence(document)
        atomic_text(qa, json_text(structured))
        rows = ["# 편집 마무리 보고", "", f"품질 검사 {structured['passed']}/{structured['total']}",
                f"본편 길이 {document['total_output_duration_sec']:.2f}초",
                f"자동 줌 {sum(row['enabled'] for row in document['zoom_events'])}건",
                f"개인정보 블러 {len(document['blur_masks'])}구간", "",
                "[검토 목록](review_list.md) · [업로드 안내](upload_checklist.md)"]
        if structured["review_list_top"]:
            rows.extend(["", "## 확인 항목", *[f"- {row['qg_id']} · {row['title']}"
                                                for row in structured["review_list_top"]]])
        atomic_text(files[-1], "\n".join(rows) + "\n")


def upload(run: "Run") -> None:
    target = run.project.output / "upload_checklist.md"
    key = data_hash([1, file_hash(run.project.output / "edit_report.md")])
    with run.manager.step(run.state, UPLOAD, key, [target]) as cached:
        if cached:
            return
        atomic_text(target, """# 업로드 전 확인

- [ ] [완성 영상](final.mp4)의 내용과 소리를 최종 확인했습니다.
- [ ] [검토 목록](review_list.md)의 개인정보 블러 구간을 화면에서 확인했습니다.
- [ ] [제목, 설명과 목차](metadata.md), 썸네일과 한국어·영어·일본어 자막을 확인했습니다.
- [ ] 사용자가 YouTube Studio에서 직접 업로드합니다.
""")
