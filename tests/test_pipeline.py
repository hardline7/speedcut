from pathlib import Path

import numpy as np
import pytest

from speedcut.core.state_manager import StateManager
from speedcut.edit.cuts import Cut, timeline
from speedcut.pipeline import s01_sync, s02_transcribe, s03_take_match, s06_visual_fx
from speedcut.project import Project, data_hash
from speedcut.stt import Transcript, Word
from speedcut.subs import Cue


def test_fft_sync_and_affine_drift():
    generator = np.random.default_rng(17)
    query = generator.normal(size=6000)
    samples = generator.normal(scale=0.02, size=14000)
    samples[2381:2381 + len(query)] -= query * 0.4
    offset, correlation = s01_sync.correlate(query, samples)
    assert offset == 2381 and correlation > 0.99

    ref = s01_sync.Media("screen", Path("screen.mp4"), 41, True, True)
    aux = s01_sync.Media("facecam", Path("face.mp4"), 42, True, False)
    item = s01_sync.align(ref, aux, (1.0, 1.39, 39.0, 39.21))
    assert s01_sync.acceptable(item)
    assert item.start_offset_ms == -390 and item.end_offset_ms == -210
    assert item.clock_offset_ms / 1000 + item.drift_ratio * 39.21 == pytest.approx(39, abs=1e-6)


def test_transcript_contract_and_script_choices():
    text = "지금 영상을 봅니다."
    source = Transcript(
        [Word("지금", 0, 0.3), Word(" 영상을", 0.3, 0.6), Word(" 봅니다.", 0.6, 1),
         Word("지금", 3, 3.3, .9), Word(" 영상을", 3.3, 3.6), Word(" 봅니다.", 3.6, 4)],
        [{"start": 0, "end": 1, "text": text}, {"start": 3, "end": 4, "text": text}],
    )
    payload = s02_transcribe.contract(source, "small", ["스피드컷"])
    assert payload["segments"][1]["words"][0]["w_id"] == "W0004"
    assert s02_transcribe.unpack(payload).words[3].start == 3
    assert text in s02_transcribe.compact(payload)
    candidate = s03_take_match.match([(1, text)], source, {})["script_lines"][0]
    assert len(candidate["candidates"]) == 2 and not candidate["confirmed"]
    first = candidate["candidates"][0]
    selected = s03_take_match.match([(1, text)], source, {"1": {
        "text": text, "choice": first["take_id"], "start": first["start"], "end": first["end"],
    }})["script_lines"][0]
    assert selected["confirmed"] and selected["selected_take_id"] == first["take_id"]


def test_edl_chunks_keep_contiguous_output_and_map_cut_to_source():
    fps = 30
    plan = [Cut(id=1, type="manual", start=5, end=7, reason="검증")]
    track = timeline(plan, 39, fps)
    data = s06_visual_fx.edl(track, Path("raw/screen.mp4"), [Cue("자막", 7, 8, 8)], 1)
    clips = data["clips"]
    assert data["total_output_duration_sec"] == 37
    assert {item["chunk_id"] for item in clips} == {"CHK_001", "CHK_002"}
    assert clips[1]["source_start"] == 7 and clips[1]["output_start"] == 5
    assert all(left["output_end"] == right["output_start"] for left, right in zip(clips, clips[1:]))
    assert all(15 * fps <= end - start <= 30 * fps for start, end in s06_visual_fx.chunks(37 * fps, fps))


def test_waiting_step_is_a_reusable_checkpoint(tmp_path):
    project = Project(tmp_path)
    project.create_folders()
    manager = StateManager(project)
    state = manager.initialize("longform")
    artifact = project.work / "sync.json"
    fingerprint = data_hash("source")
    with manager.step(state, "01_sync", fingerprint, [artifact]):
        artifact.write_text("{}")
    manager.wait(state, "검토 대기")
    assert manager.load().status == "WAITING_HUMAN_REVIEW"
    with manager.step(state, "01_sync", fingerprint, [artifact]) as cached:
        assert cached
