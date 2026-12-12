from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops
from pydantic import ValidationError

from speedcut.film import footage, ranking, timeline
from speedcut.project import ProjectError


def _edit():
    ranks = (2, 5, 3, 4, 1)
    plan = ranking.Plan(
        criterion="완주 시간이 짧은 순",
        headline=["다섯 가지 기록", "같은 코스에서 비교"],
        items={f"u{index}": ranking.Item(rank=rank, label=f"대상 {index}", reason="기록을 비교합니다",
                                        credit="직접 제작")
               for index, rank in enumerate(ranks, 1)},
    )
    clips = [timeline.Clip(id=key, asset=key, start=15, end=195) for key in plan.items]
    return timeline.Edit(clips=clips, ranking=plan), {key: {"duration": 7} for key in plan.items}


def test_rank_and_playback_order_are_independent_and_winner_is_last():
    edit, assets = _edit()
    assert timeline.checked(edit, assets, False).ranking.items["u5"].rank == 1
    assert [item.rank for _, item, _, _ in ranking.spans(edit)] == [2, 5, 3, 4, 1]
    edited = edit.model_copy(update={"clips": [edit.clips[1], edit.clips[0], *edit.clips[2:]]})
    assert [item.rank for _, item, _, _ in ranking.spans(edited)] == [5, 2, 3, 4, 1]
    assert timeline.checked(edited, assets, False).ranking == edit.ranking
    invalid = edited.model_copy(update={"clips": [edited.clips[-1], *edited.clips[:-1]]})
    with pytest.raises(ProjectError, match="마지막"):
        timeline.checked(invalid, assets, False)
    assert ranking.captions(edited)[-1]["start_frame"] == 720


def test_rank_voice_follows_the_clip_and_rejects_a_cue_that_overruns():
    edit, _ = _edit()
    voice = {"durations": {str(i): 3 for i in range(1, 6)}}
    assert ranking.voice_cues(edit, voice, 30)[-1] == {"id": 5, "start_frame": 720, "end_frame": 810}
    voice["durations"]["5"] = 6.1
    with pytest.raises(ProjectError, match="1위"):
        ranking.voice_cues(edit, voice, 30)


def test_rank_editor_rejects_invalid_crop_and_winner_title():
    edit, assets = _edit()
    edit.ranking.headline = ["대상 5가 1위", "기록 비교"]
    with pytest.raises(ProjectError, match="라벨"):
        timeline.checked(edit, assets, False)
    edit.ranking.headline = ["다섯 가지 기록", "기록 비교"]
    edit.ranking.items["u5"].crop = ranking.Crop(left=80, right=20)
    with pytest.raises(ProjectError, match="영역"):
        timeline.checked(edit, assets, False)


def test_rank_frame_preserves_legacy_defaults_and_applies_display_options(tmp_path):
    edit, _ = _edit()
    legacy = edit.ranking.model_dump(exclude={"frame"})
    assert ranking.Plan.model_validate(legacy).frame.window == footage.REFERENCE_WINDOWS["standard"]
    assert ranking.Setup(criterion="완주 시간", headline=["코스 기록", ""]).headline == ["코스 기록", ""]
    with pytest.raises(ValidationError):
        ranking.FrameStyle(background="black")

    frame = ranking.FrameStyle(background="#143b42", accent="#55edb5", highlight="기록",
                               align="left", video_height=100, captions=False)
    target = tmp_path / "frame.png"
    footage._frame(["코스 기록", "TOP 5"], "선정 이유", "", None, False, target, "",
                   window=frame.window, accent=frame.accent, frame_style=frame)
    with Image.open(target) as image:
        assert image.getpixel((72, 160)) == (85, 237, 181)
        colors = image.crop((70, 220, 600, 320)).getcolors(1000)
        assert any(color == (85, 237, 181) for _, color in colors)
        assert image.crop((0, 1615, 1080, 1695)).getextrema() == ((20, 20), (59, 59), (66, 66))


def test_shortening_title_expands_video_up_and_keeps_both_title_lines_inside(tmp_path):
    standard = ranking.FrameStyle()
    compact = ranking.FrameStyle(title_height=240, size=108)
    assert standard.window == (520, 850)
    assert compact.window == (240, 1130)
    assert sum(compact.window) == sum(standard.window)

    target = tmp_path / "compact-title.png"
    footage._frame(["코스 기록", "다섯 장면"], "", "", None, False, target, "",
                   window=compact.window, accent=compact.accent, frame_style=compact)
    with Image.open(target) as image:
        reference = Image.new("RGB", image.size, compact.background)
        content = ImageChops.difference(image, reference)
        assert content.crop((150, 95, 930, 150)).getbbox()
        assert content.crop((150, 155, 930, 204)).getbbox()
        assert content.crop((0, compact.title_height, 1080, 1920)).getbbox() is None


@pytest.mark.parametrize("count, height", [(5, 80), (7, 45)])
def test_ranking_overlay_shows_all_numbers_but_only_revealed_labels(tmp_path, count, height):
    slots = dict.fromkeys(range(1, count + 1), "")
    slots[count] = "이 장면의 문구"
    target = tmp_path / "ranks.png"
    window = ranking.FrameStyle(video_height=height).window
    video_top, video_height = window
    ranking.slate(slots, target, (1080, 1920), video_window=window)

    style = ranking.OVERLAY
    gap = min(style["rowGap"], (video_height - 2 * style["top"]) // (count - 1))
    with Image.open(target) as image:
        for rank, color in enumerate(style["colors"][:count], 1):
            y = video_top + style["top"] + (rank - 1) * gap
            digits = image.crop((style["numberX"] - 6, y - 33, style["labelX"] - 6, y + 33))
            expected = tuple(bytes.fromhex(color[1:])) + (255,)
            assert any(pixel == expected for _, pixel in digits.getcolors(1000))
            label = image.crop((style["labelX"] - 6, y - 30, 720, y + 30))
            assert bool(label.getbbox()) is bool(slots[rank])
        assert image.getpixel((850, video_top + style["top"]))[3] == 0
        assert image.getbbox()[3] < video_top + video_height


def test_seven_clip_default_order_keeps_first_place_last():
    edit, assets = _edit()
    for rank in (6, 7):
        key = f"u{rank}"
        edit.ranking.items[key] = ranking.Item(rank=rank, label=f"대상 {rank}", reason="기록 비교", credit="직접 제작")
        edit.clips.append(timeline.Clip(id=key, asset=key, start=0, end=180))
        assets[key] = {"duration": 6}
    restored = timeline.Edit.model_validate(edit.model_dump())
    restored.clips = ranking.default_order(restored.clips, restored.ranking)
    assert [item.rank for _, item, _, _ in ranking.spans(restored)] == [2, 7, 6, 5, 4, 3, 1]
    assert timeline.checked(restored, assets, False) == restored


@pytest.mark.parametrize("use_ai", (True, False))
def test_draft_keeps_ranks_assigned_in_upload_slots(monkeypatch, use_ai):
    brief = SimpleNamespace(title="영상 비교", topic="기록 비교", agent="claude",
                            ranking=ranking.Setup(criterion="완주 시간"))
    clips = [{"id": key, "name": f"{name}.mp4", "credit": "직접 촬영", "assigned_rank": rank}
             for key, name, rank in (("u1", "빨강", 3), ("u2", "노랑", 1), ("u3", "파랑", 2))]
    label = " 가짜  물고기! "
    clips[0]["assigned_label"] = label

    def ask(*args, **kwargs):
        if not use_ai:
            raise ProjectError("AI 응답 없음")
        return '{"headline":["기록 비교","TOP 3"],"items":{' \
               '"u1":{"rank":1,"label":"빨강","reason":"첫 장면"},' \
               '"u2":{"rank":2,"label":"노랑","reason":"둘째 장면"},' \
               '"u3":{"rank":3,"label":"파랑","reason":"셋째 장면"}}}'

    monkeypatch.setattr(ranking.agents, "ask_any", ask)
    plan = ranking.Plan.model_validate(ranking.propose(brief, clips, log=lambda _: None)["ranking"])
    assert {key: item.rank for key, item in plan.items.items()} == {"u1": 3, "u2": 1, "u3": 2}
    assert plan.items["u1"].label == label
    assert plan.items["u2"].label == "노랑"
    assert plan.items["u1"].reason == ("첫 장면" if use_ai else "이 장면의 핵심을 비교합니다.")
