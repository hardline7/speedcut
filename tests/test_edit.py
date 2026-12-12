from array import array
from pathlib import Path
import wave

import pytest

from speedcut import audio
from speedcut.edit.cuts import Cut, cap_silence, filler_proposals, silence_proposals, timeline
from speedcut.edit.media import fade_issues, splice_pcm
from speedcut.stt import Word
from speedcut.timeline import FrameRange, Span


def test_filler_and_repetition_while_protecting_screen_words():
    words = [
        Word("지금", 0, 0.2), Word("지금", 0.3, 0.5),
        Word("어,", 0.7, 1.0), Word("그니까", 1.2, 1.5),
        Word(" 화면", 1.7, 2.0), Word(" 화면", 2.3, 2.7), Word("입니다", 2.9, 3.1),
    ]
    proposals = filler_proposals(words, ["그니까", "지금"], 3.2)
    assert [proposal.reason for proposal in proposals] == [
        "습관어 '어'", "습관어 '그니까'", "연속 반복 '화면'의 첫 단어",
    ]
    assert proposals[0].span.start >= words[1].end + 0.06
    assert proposals[0].span.end <= words[3].start - 0.04


def test_silence_respects_actual_quiet_audio_and_all_three_pause_lengths():
    words = [
        Word("첫", 0, 0.3), Word("문장입니다.", 1.0, 1.3),
        Word("다음", 2.1, 2.4), Word("주제", 4.8, 5.0),
    ]
    spans = [Span(0.3, 1), Span(1.3, 2.1), Span(2.4, 4.8)]
    proposals = silence_proposals(words, spans)
    assert [item.span.duration for item in proposals] == pytest.approx([0.4, 0.3, 1.6])
    assert len(silence_proposals(words, [spans[0], Span(1.4, 1.55), spans[2]])) == 2


def test_cut_union_ratio_and_shortest_silence_disabled_first():
    def cut(number, start, end, kind):
        return Cut(id=number, start=start, end=end, type=kind, reason="검증")

    items = [cut(1, 2, 4, "manual"), cut(2, 3, 5, "silence"),
             cut(3, 6, 7, "silence"), cut(4, 10, 13, "silence")]
    assert timeline(items, 20, 30).saved == 210
    result = cap_silence(items, 20, 30)
    assert result.cut_ratio == 0.25
    assert [item.enabled for item in items] == [True, False, False, True]
    assert [clip.frames.time for clip in result.retained] == [
        Span(0, 2), Span(4, 10), Span(13, 20),
    ]
    assert result.output_time(13.5) == pytest.approx(8.5)
    remapped = result.remap_words([Word("삭제", 2.3, 2.5), Word("유지", 13.5, 13.9)])
    assert len(remapped) == 1 and remapped[0][0].start == pytest.approx(8.5)


def test_exact_splice_crossfades_without_shifting_the_timeline(tmp_path: Path):
    source, edited = tmp_path / "source.wav", tmp_path / "edited.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((audio.CHANNELS, 2, audio.RATE, 0, "NONE", "not compressed"))
        half = int(1.5 * audio.RATE) * audio.CHANNELS
        stream.writeframes(array("h", [4096] * half + [-4096] * half).tobytes())
    joins = splice_pcm(source, edited, [FrameRange(0, 30, 30), FrameRange(60, 90, 30)])
    assert joins == [audio.RATE]
    assert fade_issues(edited, joins) == []
    with wave.open(str(edited)) as stream:
        assert stream.getnframes() == 2 * audio.RATE
        for offset, expected in [(-481, 4096), (-480, 4096), (-1, 4), (0, -4),
                                 (479, -4096), (480, -4096)]:
            stream.setpos(audio.RATE + offset)
            assert array("h", stream.readframes(1))[0] == expected


def test_selftest_builds_inputs_from_bundled_trailer(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from speedcut.edit import workflow
    from speedcut.media import probe

    def inspect_inputs(project, src, *, face, audio, run):
        assert not run
        assert all(path.parent != tmp_path and path.is_file() for path in (src, face, audio))
        for path in (src, face, audio):
            types = {stream["codec_type"] for stream in probe(path)["streams"]}
            assert "audio" in types
            assert ("video" in types) == (path != audio)
        project.append(src.parent)

    inputs = []
    monkeypatch.setattr(workflow, "initialize", inspect_inputs)
    monkeypatch.setattr(workflow, "execute", lambda *args, **kwargs: None)
    report = SimpleNamespace(current_step=workflow.ROUGH, status="WAITING_HUMAN_REVIEW", saved_seconds=1)
    monkeypatch.setattr(workflow, "StateManager", lambda _: SimpleNamespace(load=lambda: report))
    workflow.selftest(inputs)
    assert len(inputs) == 1 and not inputs[0].exists()
