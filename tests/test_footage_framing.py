import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from speedcut.film import concat_footage, footage, openfilm_import, timeline
from speedcut.media import ffmpeg, probe, run
from speedcut.project import Project, file_hash


def test_frame_fit_respects_crop_and_title():
    window = footage.frame_window({}, ["제목"])
    assert window == (350, 1080)
    two = footage.frame_window({}, ["제목", "두 번째 줄"])
    assert two[0] > 445 and sum(two) == 1430
    clip = {"top": 10, "bottom": 5, "left": 10, "right": 10}
    for focus, top in [("top", 10), ("center", 30), ("bottom", 50)]:
        crop = footage.frame_crop(clip, 1080, 1920, window, focus)
        assert crop["top"] == pytest.approx(top)
        assert crop["bottom"] == pytest.approx(55 - top)
        x, y, w, h, *_ = timeline.picture_box(crop, 1080, 1920, window)
        assert x + w * .1 == pytest.approx(0)
        assert y + h * top / 100 == pytest.approx(350)
        assert w * .8 == pytest.approx(1080)
        picture = concat_footage._picture(1080, 1920, (1080, 1920), window,
                                           {k: v/100 for k, v in crop.items()})
        assert picture["scale"] == pytest.approx(1)
    assert footage.frame_crop(clip, 1080, 1920, window, "contain") == clip
    assert footage.frame_crop(clip, 1920, 1080, window) == clip
    assert footage.frame_crop({**clip, "kind": "motion"}, 1080, 1920, window) == clip


def make_mov(path):
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x180:r=30:d=1", "-f", "lavfi", "-i",
           "sine=frequency=600:duration=1", "-c:v", "libx264", "-c:a", "pcm_s16le", path.parent / "base.mov")
    if b"-display_rotation" in run("ffmpeg", "-hide_banner", "-h", "full").stdout:
        ffmpeg("-display_rotation:v:0", "90", "-i", path.parent / "base.mov", "-c", "copy", path)
    else:
        ffmpeg("-i", path.parent / "base.mov", "-c", "copy", "-metadata:s:v:0", "rotate=90", path)


def test_mov_fills_frame_and_survives_openfilm_export(tmp_path):
    project = Project(tmp_path)
    folder = tmp_path / "film/clips"
    folder.mkdir(parents=True)
    project.mkdir(project.work)
    path = folder / "s4.mov"
    make_mov(path)
    before = file_hash(path)
    clip = {"id": "s4", "kind": "upload", "file": path.name, "start": 0, "duration": 1, "end": 1}
    window = footage.frame_window({}, ["제목"])
    frame = tmp_path / "frame.png"
    footage._frame(["제목"], "자막", clip, frame, "", window=window, accent="#ffcc00")
    for fit, fills in [("center", True), ("contain", False)]:
        out = tmp_path / f"{fit}.mp4"
        footage._segment(frame, out, 6, clip, path, 0, window=window, framing=fit)
        for x, y in [(6, 900), (1060, 900), (540, 330), (540, 1440)]:
            pixel = ffmpeg("-i", out, "-vf", f"crop=2:2:{x}:{y}", "-frames:v", 1, "-pix_fmt", "rgb24",
                           "-f", "rawvideo", "-").stdout
            assert (pixel[0] > 200 and pixel[1] < 50) == (fills and y == 900)
    state = SimpleNamespace(model_extra={"film_brief": {"audio_mode": "source"}, "film_clips": [clip]})
    for key, value in [("script", {"hook_title": ["제목"], "title": "한 줄"}), ("voice", {}), ("research", {})]:
        (project.work / f"film_{key}.json").write_text(json.dumps(value))
    draft = {"bed": "", "edit": {"clips": [{"id": "a", "asset": "s4", "start": 0, "end": 30}],
                                 "music": {"enabled": False}, "captions": []}}
    package = tmp_path / "export.zip"
    timeline.export_openfilm(project, state, draft, package)
    with ZipFile(package) as bundle:
        bundle.extractall(tmp_path / "export")
        html = bundle.read("film.html").decode()
        assert "s4.mp4#t=0.000000,1.000000" in html and "width:1080.000px" in html
    streams = probe(tmp_path / "export/assets/s4.mp4")["streams"]
    assert [s["codec_name"] for s in streams] == ["h264", "aac"]
    assert (streams[0]["width"], streams[0]["height"]) == (180, 320)
    assert file_hash(path) == before

    old = tmp_path / "old/project"
    (old / "assets").mkdir(parents=True)
    (old / "assets/s4.mov").write_bytes(path.read_bytes())
    style = timeline.picture_style(timeline.picture_box(clip, 320, 180, (520, 850)))
    (old / "captions.vtt").write_text("WEBVTT\n\n00:00:00.100 --> 00:00:00.900 line:82% position:50%\n테스트\n")
    original = f'<video src="assets/s4.mov#t=0.1,0.9" at="5" style="{style}"></video>'
    original += '<video src="assets/s4.mov#t=0.3,0.6" at="6" style="left:3px"></video>'
    (old / "film.html").write_text(original)
    openfilm_import.upgrade_footage(old, project, state)
    edited = (old / "film.html").read_text()
    assert "width:1080.000px" in edited and 's4-browser.mp4#t=0.1,0.9" at="5"' in edited
    assert 'style="left:3px"' in edited
    assert (old.parent / "before-framing.html").read_text() == original
    assert file_hash(old / "assets/s4.mov") == before
    subtitles = (old / "captions.vtt").read_text()
    assert timeline.VTT_STYLE in subtitles and timeline.VTT_POSITION in subtitles
    assert "테스트" in subtitles
    openfilm_import.upgrade_footage(old, project, state)
    assert (old / "film.html").read_text() == edited
