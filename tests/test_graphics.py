import pytest

from speedcut.motion.renderer import PALETTES, cached_clip, minimum_contrast, scene_key
from speedcut.project import file_hash, json_text


@pytest.mark.parametrize("style", sorted(PALETTES))
def test_presets_have_accessible_text_and_accent_contrast(style):
    assert minimum_contrast(PALETTES[style]) >= 4.5


def test_scene_key_invalidates_each_render_dependency():
    inputs = ["<main>제목</main>", "css", "audio", (1920, 1080), 30, 99]
    original = scene_key(*inputs)
    for i, value in enumerate(["<main>변경</main>", "css2", "audio2", (1080, 1920), 24, 100]):
        changed = inputs.copy()
        changed[i] = value
        assert scene_key(*changed) != original


def test_scene_cache_requires_matching_key_and_clip_content(tmp_path):
    clip = tmp_path / "s01.mp4"
    clip.write_bytes(b"scene")
    clip.with_suffix(".json").write_text(json_text({
        "key": "a", "clip_hash": file_hash(clip), "settled": 0.64,
    }))
    hit = cached_clip(clip, "a")
    assert hit is not None and hit.settled == 0.64
    assert cached_clip(clip, "b") is None
    clip.write_bytes(b"corrupt")
    assert cached_clip(clip, "a") is None
