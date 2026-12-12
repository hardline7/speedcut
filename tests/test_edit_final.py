from speedcut.edit.composition import _time, rearrange
from speedcut.edit.layers import local_events
from speedcut.edit.package import TEMPLATES, templates
from speedcut.edit.style import ACCENTS, COLORS, FONTS_BY_NAME, PACKS, font_path
from speedcut.pipeline.s06_visual_fx import chapters, place, project_intervals


def test_reorder_and_mask_projection_follow_source_clock():
    parts = [{"source": "raw/screen.mp4", "source_start": 0., "source_end": 10.0,
              "chunk_id": "CHK_001", "role": "main"}]
    clips = place(rearrange(parts, [{"start": 4, "end": 6, "to": 0}], 30), 30)
    assert [(clip["source_start"], clip["source_end"]) for clip in clips] == [(4, 6), (0, 4), (6, 10)]
    assert clips[-1]["output_end"] == 10
    projected = project_intervals([{"source_start": 4.5, "source_end": 5.0}], clips, "raw/screen.mp4")
    assert [(row["output_start"], row["output_end"]) for row in projected] == [(.5, 1.0)]


def test_chunk_events_are_independent_of_prior_absolute_offset():
    def data(offset):
        return {"zoom_events": [
            {"id": "ZM_01", "output_start": 4 + offset, "output_end": 7 + offset,
             "scale": 1.45, "ease_sec": .5, "enabled": True},
            {"id": "ZM_02", "output_start": 9 + offset, "output_end": 12 + offset,
             "scale": 1.45, "ease_sec": .5, "enabled": False},
        ]}
    assert local_events(data(0), 3, 11) == local_events(data(12), 15, 23) == {
        "zoom_events": [{"start": 1.0, "end": 4.0, "scale": 1.45, "ease_sec": .5, "enabled": True}]
    }


def test_style_catalog_and_thumbnail_candidates_have_complete_pools():
    assert (len(PACKS), len(COLORS), len(ACCENTS), len(FONTS_BY_NAME)) == (12, 6, 7, 4)
    assert all(font_path(key).is_file() for key in FONTS_BY_NAME)
    copy = [{"lead": f"{n}단계 편집"} for n in range(1, 11)]
    ranking = templates(True, copy, "3단계 편집 방법", False)
    assert len(copy) == 10
    assert {row["template"] for row in ranking} == set(TEMPLATES)
    assert ranking[0]["template"] == "number_impact"


def test_end_insert_tolerates_frame_roundoff_and_intro_owns_chapter_zero():
    assert _time(51.733333333333334, 51.73333333333333) == 51.73333333333333
    parts = [
        {"role": "insert", "output_start": 0.0, "title": "인트로"},
        {"role": "main", "output_start": 3.5},
    ]
    assert chapters([], parts, "제목", 43.) == [
        {"output_start": 0.0, "title": "인트로"}, {"output_start": 3.5, "title": "제목"},
    ]


def test_cut_restore_reuses_stt_around_inserted_source_frames():
    from speedcut.edit.audit import restored_speech, SPEECH_BUFFER, merge
    from speedcut.timeline import Span

    def clip(source_start, source_end, output_start):
        return {"source": "raw/screen.mp4", "role": "main", "insertion_id": None,
                "source_start": source_start, "source_end": source_end,
                "output_start": output_start, "output_end": output_start + source_end - source_start}

    before = [clip(0, 4, 0), clip(5, 12, 4)]
    after = [clip(0, 12, 0)]
    retained, changed = restored_speech(before, after)
    assert retained == [(Span(0, 4), 0), (Span(4, 11), 1)]
    assert merge(changed, SPEECH_BUFFER, 12) == [Span(3.2, 5.8)]
    assert restored_speech(before, [clip(5, 12, 0), clip(0, 4, 7)]) == ([], [])


def test_thumbnail_main_copy_meets_measured_type_thresholds():
    from PIL import Image
    from speedcut.edit.package import thumbnail
    from speedcut.edit.style import resolve

    background = Image.new("RGB", (1280, 720), "white")
    preset = resolve({}).document()
    image, audit = thumbnail("warning", background, background,
                             {"lead": "무음·말실수", "accent": "자동 컷"}, preset)
    assert image.size == background.size
    assert audit["main_height_ratio"] >= .18 and audit["smallest_line_ratio"] >= .18
    assert audit["weight"] >= 800 and audit["contrast"] >= 4.5 and audit["outline_px"] > 0
