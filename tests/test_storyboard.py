from hashlib import sha256

from speedcut.gen.voices import tts_rows
from speedcut.project import Project, Storyboard, json_text


def test_v21_storyboard_accepts_flow_metadata_and_uses_code_motion_by_default():
    storyboard = Storyboard.model_validate({
        "topic": "코드 모션",
        "estimated_flow_credits": {"images": 14},
        "voice_profile": {"voice_name": "Kore"},
        "scenes": [{
            "scene_id": "GS01", "narration_ko": "목소리 테스트",
            "duration_target_sec": 2, "image_prompt": "not used", "animate_with_veo": True,
            "assets": {"tts": "work/gen_assets/tts_GS01.wav", "image": "does-not-exist.png"},
        }],
    })
    assert storyboard.scenes[0].template == "title"
    assert storyboard.scenes[0].data.headline == "코드 모션"
    assert storyboard.model_dump()["scenes"][0]["scene_id"] == "GS01"


def test_voice_and_text_sidecar_change_marks_scene_stale(tmp_path, monkeypatch):
    project = Project(tmp_path / "scene")
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    storyboard = Storyboard.model_validate({
        "topic": "음성",
        "voice_profile": {"voice_name": "Kore"},
        "scenes": [{
            "scene_id": "GS01", "narration_ko": "한글 테스트", "voice": "Charon",
        }],
    })
    project.initialize(storyboard)
    item = tts_rows(project)[0]
    digest = sha256("한글 테스트".encode()).hexdigest()
    assert item["voice"] == "Charon" and item["text_hash"] == digest
    tts = project.root / item["file"]
    tts.write_bytes(b"fake test WAV bytes")
    meta = tts.with_suffix(".meta.json")
    meta.write_text(json_text({"voice": "Kore", "text_hash": digest}))
    assert tts_rows(project)[0]["needs_regeneration"]
    meta.write_text(json_text({"voice": "Charon", "text_hash": digest}))
    assert not tts_rows(project)[0]["needs_regeneration"]
