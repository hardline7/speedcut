from speedcut.project import Project, json_text
from speedcut.settings import resolve_settings


def test_name_isolated_and_explicit_relative_path(monkeypatch, tmp_path):
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    assert Project.from_argument("demo").root == tmp_path / "data/projects/demo"
    assert Project.from_argument("./demo").root == tmp_path / "demo"


def test_settings_layer_priority_and_provenance(monkeypatch, tmp_path):
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    memory = tmp_path / "user_memory"
    memory.mkdir()
    (memory / "my_style_note.md").write_text(
        '- [RULE-001 | subtitle | enabled] 마침표 제거 '
        '<!-- key=subtitle.strip_trailing_period value=true -->\n'
        '- [RULE-002 | visual | disabled] B 테마 '
        '<!-- key=visual.style value="B" -->\n'
        '- [RULE-003 | visual | enabled] C 테마 '
        '<!-- key=visual.style value="C" condition="report" -->\n'
        '- [RULE-004 | visual | enabled] 사람이 작성한 규칙\n', encoding="utf-8",
    )
    (memory / "louis_notes.md").write_text("- **다음 편 사전 체크**: 자막 확인\n", encoding="utf-8")
    project = Project.from_argument("demo")
    project.root.mkdir(parents=True)
    config = project.root / "project.json"
    config.write_text(json_text({"kind": "gen", "tags": ["report"]}), encoding="utf-8")
    resolved = resolve_settings(project)
    assert resolved.settings.no_period
    assert resolved.settings.style == "C"
    assert resolved.sources["no_period"] == "my_style_note.md/RULE-001"
    assert resolved.sources["fps"] == "engine"
    assert len(resolved.preflight) == len(resolved.warnings) == 1

    config.write_text(json_text({"overrides": {"subtitle.strip_trailing_period": False}}))
    assert not resolve_settings(project).settings.no_period
    resolved = resolve_settings(project, flags={"no_period": True})
    assert resolved.settings.no_period and resolved.sources["no_period"] == "CLI"
