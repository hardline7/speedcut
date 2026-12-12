from speedcut.stt import Word
from speedcut.subs import align_narration, connect_short_gaps, split_cues, srt
from speedcut.timeline import Span


def test_storyboard_text_uses_stt_times_but_not_recognized_spelling():
    speech = Span(1, 5)
    recognized = [Word("오류", 1.2, 2.0), Word(" 수정", 2.4, 4.2)]
    words = align_narration("정답 문장", speech, recognized)
    cues = split_cues(words)
    assert [word.w for word in words] == ["정답", " 문장"]
    assert (words[0].start, words[0].end, words[1].start) == (1.2, 2.0, 2.4)
    assert cues[0].text == "정답 문장"
    assert "00:00:01,200 --> 00:00:04,200" in srt(cues)


def test_sentence_preference_short_tail_and_limit():
    first = "가나다라마바사 아자차카타파하입니다."
    second = "이어지는 내용을 함께 설명합니다."
    words = align_narration(f"{first} {second} 네", Span(0, 7), [])
    cues = split_cues(words)
    assert [cue.text for cue in cues] == [first, f"{second} 네"]
    cap = "가" * 34
    cues = split_cues(align_narration(f"{cap} 네", Span(0, 3), []))
    assert all(2 < len(cue.text) <= 34 for cue in cues)
    assert "".join(cue.text for cue in cues) == f"{cap} 네"


def test_long_token_and_period_stripping():
    original = "가" * 69
    cues = split_cues(align_narration(original + "。", Span(0, 3), []), no_period=True)
    assert "".join(cue.text for cue in cues) == original
    assert all(2 < len(cue.text) <= 34 for cue in cues)


def test_only_gaps_strictly_shorter_than_point_three_connect():
    from speedcut.subs import Cue

    cues = [
        Cue("첫 문장", 0, 1, 1),
        Cue("둘째 문장", 1.29, 2, 2),
        Cue("셋째 문장", 2.30, 3, 3),
    ]
    assert [cue.end for cue in connect_short_gaps(cues)] == [1.29, 2, 3]


def test_caption_is_optional_and_keeps_spoken_timing():
    from speedcut.cli import DEMO
    from speedcut.project import Storyboard

    scene = DEMO.scenes[2]
    assert scene.narration.endswith("오 분 십오 초를 줄였습니다.")
    assert scene.caption.endswith("5분 15초를 줄였습니다.")
    optional = DEMO.model_dump()
    optional["scenes"][0].pop("caption")
    assert Storyboard.model_validate(optional).scenes[0].caption is None

    words = [Word("오", 0.2, 0.5), Word(" 분", 0.5, 0.8),
             Word(" 십오", 0.9, 1.4), Word(" 초", 1.4, 1.7)]
    caption = split_cues(align_narration("5분 15초", Span(0, 2), words))[0]
    assert (caption.text, caption.start, caption.end) == ("5분 15초", 0.2, 1.7)
    assert Storyboard.model_validate(DEMO.model_dump()).scenes[2].caption == scene.caption
