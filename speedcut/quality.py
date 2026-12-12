"""Shared media gate implementations used by GEN and EDIT."""

from pathlib import Path

from speedcut import audio, subs
from speedcut.project import DELIVERABLES, Project, ProjectError, file_hash
from speedcut.qa import Check, Gate, Measurement, Verdict, issues
from speedcut.stt import Recognizer, Word


def path_safety(project: Project) -> Measurement:
    path = str(project.root)
    safe = path.isascii() and not any(char.isspace() for char in path)
    return Measurement(safe, path, "" if safe else "공백 또는 비ASCII가 있는 프로젝트 경로")


def subtitle_cues(aligned: list[list[Word]], no_period: bool, duration: float,
                  gate: Gate, *, max_chars: int = subs.MAX_CHARS) -> list[subs.Cue]:
    raw: list[subs.Cue] = []
    cues: list[subs.Cue] = []

    def rebuild(prefer_sentences: bool) -> None:
        raw[:] = [cue for tokens in aligned for cue in subs.split_cues(
            tokens, no_period=no_period, prefer_sentences=prefer_sentences, max_chars=max_chars,
        )]
        cues[:] = subs.connect_short_gaps(raw)

    def fix(_: Measurement) -> None:
        rebuild(False)

    def maximum() -> Measurement:
        longest = max((len(cue.text) for cue in cues), default=0)
        return Measurement(longest <= max_chars, longest)

    rebuild(True)
    gate.add(
        Check(21, maximum, f"≤ {max_chars}자", Verdict.BLOCK, fix),
        Check(23, lambda: issues(
            [{"timecode": cue.start, "text": cue.text} for cue in cues if len(cue.text) <= 2],
            "1~2자 큐를 확인해 주세요.",
        ), "1~2자 큐 0건", Verdict.ESCALATE, fix),
        Check(24, lambda: issues(
            [{"timecode": cue.start, "text": cue.text} for cue in cues if "." in cue.text or "。" in cue.text],
        ) if no_period else Measurement(None, detail="마침표 제거 옵션 꺼짐"),
              "마침표 0건", Verdict.ESCALATE, fix),
        Check(25, lambda: issues(subs.timing_errors(cues, raw, duration)),
              "발화 시작 일치·0.3s 미만 간격만 연결", Verdict.BLOCK, fix),
    )
    gate.run("subtitles")
    return cues


def backup(project: Project, files: list[Path] | None = None) -> Measurement:
    files = files if files is not None else [project.output / name for name in DELIVERABLES]
    existing = {path.name: path for path in files if path.is_file()}
    try:
        backups = project.backup(files)
        hashes_match = all(
            file_hash(path) == file_hash(existing[name]) for name, path in backups.items()
        )
    except OSError as exc:
        return Measurement(False, detail=str(exc))
    return Measurement(existing.keys() == backups.keys() and hashes_match,
                       [path.name for path in backups.values()],
                       "렌더 전에 직전 산출물을 보관합니다." if existing else "첫 렌더")


def unchanged(project: Project, before: dict) -> Measurement:
    try:
        after = project.snapshot_original()
    except (OSError, ProjectError) as exc:
        return Measurement(False, detail=str(exc))
    changed = [name for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]
    return Measurement(not changed, changed, "원본 파일 해시와 수정 시각을 시작 시점과 대조합니다.")


def master_audio(source: Path, scratch: Path, gate: Gate, *, peak_guard: bool = False) -> Path:
    output = scratch / "master.m4a"
    measured = audio.loudness(source)
    target, ceiling = audio.TARGET_LUFS, -3.1 if peak_guard else -1.5
    integrated, peak = audio.master(source, output, measured, target, ceiling, peak_guard=peak_guard)

    def fix(_: Measurement) -> None:
        nonlocal target, ceiling, integrated, peak
        if integrated is not None:
            target = round(min(-5, max(-20, target + audio.TARGET_LUFS - integrated)), 2)
        if peak is not None and peak > audio.PEAK_LIMIT:
            ceiling = round(max(-9, ceiling + audio.PEAK_LIMIT - peak - 0.15), 2)
        integrated, peak = audio.master(source, output, measured, target, ceiling, peak_guard=peak_guard)

    gate.add(
        Check(29, lambda: Measurement(
            integrated is not None and abs(integrated - audio.TARGET_LUFS) <= 1, integrated,
            "AAC 인코딩 후 측정값 (LUFS)",
        ), "-11 ±1 LUFS", Verdict.BLOCK, fix),
        Check(30, lambda: Measurement(
            peak is not None and peak <= audio.PEAK_LIMIT, peak, "AAC 인코딩 후 측정값 (dBTP)",
        ), "≤ -1.0 dBTP", Verdict.BLOCK, fix),
    )
    gate.run("master")
    return output


def compare_output(recognizer: Recognizer, final: Path, cues: list[subs.Cue]) -> Measurement:
    try:
        transcript = recognizer.transcribe(final)
    except ProjectError as exc:
        return Measurement(False, detail=f"최종 오디오 재-STT 확인이 필요합니다. {exc}")
    return issues(subs.similarity_issues(cues, transcript.words, 0.60),
                  "최종 오디오와 자막의 문자 유사도가 낮은 큐입니다.")
