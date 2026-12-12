import os

import pytest
from fastapi.testclient import TestClient

from speedcut.film import options, script
from speedcut.project import ProjectError
from tests.test_film import _answer

TEST_DB = os.environ.get("SPEEDCUT_TEST_DATABASE_URL")


def test_options_fall_back_to_one_set_of_defaults_and_drop_bad_values(tmp_path, monkeypatch):
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    assert options.load(tmp_path) == options.DEFAULTS
    assert options.DEFAULTS == {"efforts": {"claude": "auto", "codex": "auto"},
                                "autopilot": True, "agent": "claude", "style": "auto", "aspect": "9:16",
                                "seconds": "auto", "engine": "voicestudio", "voice": "auto"}
    saved = options.save(tmp_path, {"agent": "codex", "seconds": 45, "aspect": "1:1", "engine": "x", "extra": 1})
    assert saved == {**options.DEFAULTS, "agent": "codex", "seconds": 45}
    assert options.load(tmp_path) == saved


def test_both_screens_read_and_write_the_same_saved_options(tmp_path, monkeypatch):
    from dashboard.server import create_app

    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    client = TestClient(create_app(tmp_path), base_url="http://127.0.0.1:8430")
    first = client.get("/api/film/options").json()
    assert first["options"] == first["defaults"] == options.DEFAULTS and first["seconds"] == list(options.SECONDS)
    put = client.put("/api/film/options", json={**options.DEFAULTS, "engine": "elevenlabs", "autopilot": False})
    assert put.status_code == 200 and put.json()["options"]["engine"] == "elevenlabs"
    assert client.get("/api/film/options").json()["options"]["autopilot"] is False


def test_video_style_starts_on_auto_even_with_old_saved_preferences(tmp_path, monkeypatch):
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    (tmp_path / "film-options.json").write_text('{"style": "caption-news", "agent": "codex"}')
    assert options.load(tmp_path) == {**options.DEFAULTS, "agent": "codex"}
    assert options.save(tmp_path, {"style": "watercolor", "agent": "codex"}) == {**options.DEFAULTS, "agent": "codex"}


def test_ai_length_lets_the_script_writer_pick_seconds():
    brief = {"style": "auto", "seconds": 60, "seconds_auto": True}
    prompt = script._prompt({**brief, "title": "t", "topic": "주제", "aspect": "9:16"}, {"sources": []}, [], None)
    assert "30~90초" in prompt and '"seconds": 60' in prompt
    answer = {**_answer(18), "seconds": 30}                      # 144자 ≈ 30초
    assert script._validate(answer, brief, {"watercolor"})["seconds"] == 30
    with pytest.raises(ProjectError, match="seconds"):
        script._validate({**answer, "seconds": 200}, brief, {"watercolor"})
    with pytest.raises(ProjectError, match="길이"):
        script._validate({**answer, "seconds": 90}, brief, {"watercolor"})   # 정한 길이와 글자 수가 안 맞음
    assert "seconds" not in script._validate(_answer(18), {"style": "auto", "seconds": 30}, {"watercolor"})


@pytest.mark.skipif(not TEST_DB, reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_options_live_in_the_database_on_the_server(tmp_path, monkeypatch):
    from speedcut import db

    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", TEST_DB)
    with db.connect() as conn:
        conn.execute("DELETE FROM app_settings WHERE name = %s", (options.NAME,))
    assert options.load(tmp_path) == options.DEFAULTS
    options.save(tmp_path, {"voice": "vs:abc", "seconds": 90})
    assert options.load(tmp_path)["voice"] == "vs:abc" and not (tmp_path / "film-options.json").exists()


def test_reasoning_is_per_model_and_validated_before_creation(tmp_path, monkeypatch):
    from dashboard.server import IdeaSettings, NewProject
    from speedcut.film.pipeline import Brief

    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    saved = {"claude": "xhigh", "codex": "ultra"}
    options.save(tmp_path, {"efforts": saved})
    assert options.load(tmp_path)["efforts"] == saved
    assert options.clean({"efforts": {"claude": "ultra", "codex": "--bad"}})["efforts"] == options.DEFAULTS["efforts"]
    for model, kwargs in [(IdeaSettings, {}), (NewProject, {"id": "test"}), (Brief, {"title": "t", "topic": "test"})]:
        assert model(**kwargs).reasoning_effort == "auto"
        for name, level in saved.items():
            assert model(agent=name, reasoning_effort=level, **kwargs).reasoning_effort == level
        with pytest.raises(ValueError):
            model(agent="claude", reasoning_effort="ultra", **kwargs)


@pytest.mark.parametrize("agent,effort", [("codex", "ultra"), ("claude", "max")])
def test_reasoning_scoped_to_project_and_applied_to_all_stages(tmp_path, monkeypatch, agent, effort):
    from speedcut import agents, reasoning
    from speedcut.film import direct
    from speedcut.project import Project
    from tests.test_film import _stub_film

    work = _stub_film(monkeypatch, [])
    project = Project(tmp_path / "projects" / "effort")
    work.initialize(project, work.Brief(title="Test", topic="test", agent=agent, reasoning_effort=effort, autopilot=False))
    seen = []
    monkeypatch.setattr(agents, "executable", lambda name: name)
    monkeypatch.setattr(direct.lemo, "library", lambda: tmp_path)

    def observe(fn):
        def wrapped(*args, **kwargs):
            assert reasoning.current(agent) == effort
            assert reasoning.current("claude" if agent == "codex" else "codex") is None
            seen.append(direct._command(agent, "test", tmp_path) if "lead" in kwargs else agents.model_flags(agent))
            return fn(*args, **kwargs)
        return wrapped

    monkeypatch.setattr(work.research, "collect_animation", observe(work.research.collect_animation))
    monkeypatch.setattr(work.writer, "write", observe(work.writer.write))
    monkeypatch.setattr(direct, "render", observe(direct.render))
    work.run(project)
    assert reasoning.current(agent) is None
    for _ in range(3):
        work.approve(project)
        assert reasoning.current(agent) is None
    assert len(seen) == 3
    for args in seen:
        if agent == "claude":
            assert args.count("--effort") == 1 and args[args.index("--effort") + 1] == effort
        else:
            assert [arg for arg in args if arg.startswith("model_reasoning_effort=")] == [f"model_reasoning_effort={effort}"]
