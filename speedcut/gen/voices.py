"""Resolve a scene's local TTS request and check the downloaded sidecar."""

from hashlib import sha256
import json
from pathlib import Path

from speedcut.project import Project, speedcut_home
from speedcut.settings import resolve_settings


def tts_rows(project: Project, *, home: Path | None = None) -> list[dict]:
    storyboard = project.load_storyboard()
    catalog_path = (home or speedcut_home()) / "user_memory" / "voices.json"
    default = "Kore"
    if catalog_path.is_file():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        default = catalog.get("default_voice") or default

    learned = resolve_settings(project, home=home).settings.voice
    rows = []
    for scene in storyboard.scenes:
        profile = scene.voice_profile or storyboard.voice_profile
        voice = (
            scene.voice_profile.voice_name if scene.voice_profile else scene.voice
            or (storyboard.voice_profile.voice_name if storyboard.voice_profile else storyboard.voice)
            or learned or default
        )
        digest = sha256(scene.narration.encode("utf-8")).hexdigest()
        actual = project.tts(scene)
        target = actual or project.tts_expected(scene)
        metadata = target.with_suffix(".meta.json")
        needed = False
        if actual and metadata.is_file():
            try:
                fields = json.loads(metadata.read_text(encoding="utf-8"))
                needed = fields.get("voice") != voice or fields.get("text_hash") != digest
            except (OSError, ValueError, AttributeError):
                needed = True
        rows.append({
            "id": scene.id, "file": target.relative_to(project.root).as_posix(),
            "exists": actual is not None, "narration": scene.narration,
            "voice": voice, "speaking_rate": profile.speaking_rate if profile else 1.0,
            "text_hash": digest, "needs_regeneration": needed,
        })
    return rows
