from speedcut.edit import audit, editorial, translation
from speedcut.timeline import Span


def _pack(rows, texts, language="en"):
    return {"source_hash": "hash", "language": language, "source_language": "ko",
            "cues": [{**row, "text": text} for row, text in zip(rows, texts, strict=True)]}


def test_translation_rejects_web_notices_and_counts_even_with_correct_clock():
    rows = [{"id": 1, "start": 0, "end": 2, "text": "가편집에서 두 파일의 싱크를 확인합니다"}]
    authentic = {"en": _pack(rows, ["Check both files in the rough cut"]),
                 "ja": _pack(rows, ["仮編集で2つのファイルを確認します"], "ja")}
    assert translation.validate(rows, authentic, "hash") == []
    modified = _pack(rows, ["We use cookies on this website. Copyright 2026. https://example.com"])
    failures = translation.validate(rows, {"en": modified}, "hash")
    assert {"cookie", "copyright", "url", "number_mismatch", "glossary"} <= {row["reason"] for row in failures}


def test_duplicate_translated_content_and_timecode_are_checked_separately():
    rows = [{"id": 1, "start": 0, "end": 2, "text": "여기서 잠깐 멈춥니다"},
            {"id": 2, "start": 2, "end": 4, "text": "화면을 먼저 확인합니다"}]
    doc = _pack(rows, ["Pause the video", "Pause the video"])
    assert [row["reason"] for row in translation.validate(rows, {"en": doc}, "hash")] == ["duplicate_translation"]
    doc["cues"][1]["end"] = 4.01
    assert [row["reason"] for row in translation.validate(rows, {"en": doc}, "hash")] == ["cue_id_or_timecode"]


def test_editorial_reuse_only_for_unchanged_ordered_spoken_text():
    assert editorial.same_speech([{"text": "편집을 확인합니다."}], [{"text": "편집을 확인합니다"}])
    assert not editorial.same_speech([{"text": "편집을 승인합니다"}], [{"text": "편집을 확인합니다"}])


def test_visual_audit_limits_same_timeline_zoom_to_buffered_window():
    clock = {"CHK_001": {"start": 0, "end": 20, "key": "source-a"},
             "CHK_002": {"start": 20, "end": 47, "key": "source-b"}}
    first = {"identity": "same", "clocks": clock, "events": {"zoom_events": [{"start": 28.0, "end": 31.0}]}}
    second = {**first, "events": {}}
    assert audit.picture_scopes(first, second, 47) == [Span(27.4, 31.6)]
    assert audit.picture_scopes(first, first, 47) == []
    shifted = {**second, "clocks": {**clock, "CHK_001": {"start": 0., "end": 20.3, "key": "changed"},
                                  "CHK_002": {"start": 20.3, "end": 47.3, "key": "source-b"}}}
    windows = audit.picture_scopes(second, shifted, 47.3)
    assert [(round(s.start, 4), round(s.end, 4)) for s in windows] == [(0., 20.9)]
