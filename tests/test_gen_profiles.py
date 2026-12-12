from speedcut import subs, video
from speedcut.gen.beats import plan
from speedcut.gen.gallery import DEMO
from speedcut.project import Storyboard
from speedcut.stt import Word
from speedcut.timeline import Span


def test_beats_preserve_labeled_sections_on_word_attacks():
    scene = Storyboard.model_validate({
        "topic": "편집", "scenes": [{"scene_id": "s01", "template": "hook",
            "narration_ko": "첫 장면 다음 단어 마지막 장면",
            "beats": [{"text": "첫 장면", "template": "hook"},
                      {"text": "다음 단어", "template": "kinetic"},
                      {"text": "마지막 장면", "template": "cta"}]}],
    }).scenes[0]
    words = [Word(" " + word, i * .85 + .1, i * .85 + .8)
             for i, word in enumerate(scene.narration.split())]
    result = plan(scene, words, Span(.1, 5.15), 160, 30)
    assert result[0].frame == 0 and result[-1].end_frame == 160
    assert list(dict.fromkeys(item.template for item in result)) == ["hook", "kinetic", "cta"]
    assert all(item.end_frame - item.frame <= 60 for item in result)
    assert all(left.end_frame == right.frame for left, right in zip(result, result[1:]))
    assert result[1].frame == round(words[2].start * 30)
    assert len(DEMO) >= 16


def test_spoken_alignment_respects_pause_and_korean_shortcut_names():
    heard = [
        Word("3위", 0.1, .42), Word("Command", .5, .9), Word("Shift", 1, 1.5),
        Word("4", 1.6, 2.3), Word("전체", 3.1, 3.5), Word("화면", 3.55, 3.9),
    ]
    lined = subs.align_spoken("삼 위, 커맨드 시프트 사. 전체 화면", Span(.1, 4.0), heard)
    assert lined[4].end == 2.3
    assert lined[5].start == 3.1
    assert not subs.similarity_issues(subs.split_cues(lined), heard, .9)
    assert video.caption_fits("맥 키보드에서 ⌘ ⇧ ⌥", (1080, 1920), safe=True)


def test_storyboard_display_copy_does_not_use_narration_or_beat_timing_words():
    from speedcut.motion import beats as templates
    from speedcut.motion.renderer import visible_words

    scene = Storyboard.model_validate({
        "topic": "빠른 검색",
        "scenes": [{
            "scene_id": "s01", "template": "rank", "narration_ko": "커맨드 스페이스로 파일도 열립니다.",
            "caption": "⌘ Space로 찾기", "data": {"rank": 4, "title": "빠른 검색", "keys": ["⌘", "Space"]},
            "beats": [{"text": "커맨드 스페이스로", "emphasis": "커맨드"}, {"text": "파일도 열립니다."}],
        }],
    }).scenes[0]
    slices = plan(scene, [], Span(0, 3.9), 120, 30)
    assert all(beat.text == "빠른 검색" and beat.emphasis is None for beat in slices)
    rendered = templates.body(slices, 30, None, {})
    visible = visible_words(rendered)
    assert "빠른" in visible and "space" in visible
    assert not {"커맨드", "스페이스로", "파일도", "열립니다"} & visible


def test_gen_captions_wrap_whole_korean_units_and_shortcut_chords(tmp_path):
    from speedcut.gen.captions import build, groups
    from speedcut.qa import Gate

    wording = "맥 키보드에서 ⌘ ⇧ 4 세 개만 기억하세요. 30 초만 써 보세요."
    words = subs.align_narration(wording, Span(0, 8), [])
    layout = video.GenCaptionLayout((1080, 1920), True)
    protected = ("⌘ ⇧ 4", "세 개만", "30 초만")
    assert set(protected) <= {word.w for word in groups(words)}
    cues, effects = build([words], ["word_highlight"], 16, layout, False, 8, Gate(tmp_path))
    lines = [line for cue in cues for line in cue.text.splitlines()]
    assert all(any(phrase in line for line in lines) for phrase in protected)
    assert all(len(cue.text.splitlines()) <= 2 and layout.fits(cue.text) for cue in cues)
    for cue, effect in zip(cues, effects):
        for token in effect["words"]:
            a, b = token["range"]
            assert cue.text[a:b] == token["w"]


def test_foreground_difference_discards_transparent_rgb():
    import numpy as np
    from speedcut.gen.profiles import foreground_difference

    left = np.zeros((8, 8, 4), dtype=np.uint8)
    left[3:5, 3:5] = [235, 150, 55, 255]
    right = left.copy()
    right[right[..., 3] == 0, :3] = [100, 60, 200]
    assert foreground_difference(left, right) == 0
    right[3:5, 3:5] = [235, 150, 55, 0]
    right[5:7, 5:7] = [235, 150, 55, 255]
    assert foreground_difference(left, right) > .075


def test_compare_and_chart_change_foreground_payload_across_beats():
    from speedcut.motion.beats import chart, comparison

    compare = {"left": {"label": "전체 캡처"}, "right": {"label": "단축키"}, "winner": "right"}
    assert "단축키" not in comparison(compare, 0, 4)
    assert "VS" in comparison(compare, 1, 4)
    assert "단축키" in comparison(compare, 2, 4)
    conclusion = comparison(compare, 3, 4)
    assert 'class="comparison compare-5"' in conclusion
    assert 'class="compare-box left rejected"' in conclusion
    assert 'class="compare-box right winner"' in conclusion

    bars = {"bars": [{"label": "마우스", "value": 45}, {"label": "단축키", "value": 12}],
            "highlight": "단축키", "unit": "분"}
    assert chart(bars, False, 0, 4).count("data-track") == 1
    assert chart(bars, False, 1, 4).count("data-track") == 2
    assert "-33분" in chart(bars, False, 2, 4)
    final = chart(bars, False, 3, 4)
    assert "chart-build pulse" in final
    assert 'class="bar subdued" data-role="key" data-key="chart:bar:0"' in final
    assert "-33분" in final


def test_key_continuity_detects_a_key_missing_for_the_first_frame_only():
    from speedcut.gen.profiles import key_continuity

    rows = [
        {"scene": "rank", "entry_keys": ["rank:number"], "key_ids": ["rank:number", "rank:key:0"],
         "exit_keys": ["rank:number", "rank:key:0"], "entry_timecode": 0},
        {"scene": "rank", "entry_keys": ["rank:number"], "key_ids": ["rank:number", "rank:key:0"],
         "exit_keys": ["rank:number", "rank:key:0"], "entry_timecode": 2},
        {"scene": "chart", "entry_keys": [], "key_ids": ["chart:bar:0"],
         "exit_keys": ["chart:bar:0"], "entry_timecode": 4},
    ]
    result = key_continuity(rows)
    assert result.value == {"transitions": 1, "keys": 3, "violations": [
        {"scene": "rank", "timecode": 2, "keys": ["rank:key:0"]},
    ]}
    rows[1]["entry_keys"].append("rank:key:0")
    assert key_continuity(rows).value["violations"] == []


def test_rank_keeps_previous_elements_through_the_final_punch():
    from speedcut.motion.beats import rank

    stages = [rank({"rank": 4, "keys": ["⌘", "Space"]}, "스포트라이트 검색", step, 4)
              for step in range(4)]
    assert all('data-key="rank:number"' in stage for stage in stages)
    assert 'data-key="rank:key:0"' not in stages[0]
    assert all('data-key="rank:key:0"' in stage and 'data-key="rank:key:1"' in stage for stage in stages[1:])
    assert stages[1].count("data-enter") == 2
    assert all('data-key="rank:title"' in stage for stage in stages[2:])
    assert 'class="rank-build complete"' in stages[3]
