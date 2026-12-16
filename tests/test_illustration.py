import json
import shutil

import pytest

from speedcut.film import illustration, script_footage
from speedcut.project import ProjectError


def test_auto_style_and_scene_reject_static_or_empty_answers(tmp_path, monkeypatch, illustrated_scene):
    scene = json.loads(illustrated_scene)
    for layer in scene["layers"]:
        layer["keys"] = layer["keys"][:1]
    replies = iter(['{"style":"not-a-style"}', '{"style":"blueprint"}', json.dumps(scene), '{}'])
    monkeypatch.setattr(illustration.agents, "ask", lambda *a, **kw: next(replies))
    director = illustration.Director(tmp_path, "codex", "auto", "도시", ["지하철이 옵니다."], (1080, 850), print)
    with pytest.raises(ProjectError, match="애니메이션"):
        director.clip(0, 30)
    assert director.style == "blueprint"
    assert not list(tmp_path.glob("*.mp4"))
    with pytest.raises(ProjectError):
        illustration.check_style("../bad")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
def test_local_dub_never_asks_ai(tmp_path, monkeypatch):
    monkeypatch.setattr(illustration.agents, "ask", lambda *a, **kw: pytest.fail("sent transcript"))
    clip = script_footage.offline_clip(tmp_path, "증가율은 15%입니다.", 12)
    assert (tmp_path / clip["file"]).is_file()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
def test_manual_style_and_cached_clip(tmp_path, monkeypatch, illustrated_scene):
    calls = []
    def ask(agent, prompt, **kwargs):
        calls.append(agent)
        assert "교통카드" in prompt and "paper-popup" in prompt
        return illustrated_scene
    monkeypatch.setattr(illustration.agents, "ask", ask)
    director = illustration.Director(tmp_path, "claude", "paper-popup", "도시", ["교통카드를 찍어요."], (1080, 850), print)
    first = director.clip(0, 20)
    assert first["style"] == "paper-popup"
    assert director.clip(0, 20) == first
    assert director.clip(0, 25)["file"] != first["file"]
    assert calls == ["claude", "claude"]
