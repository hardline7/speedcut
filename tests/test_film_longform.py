"""Long-form creation, including the handoff to editing and rendering."""
import json

import pytest

from dashboard import server
from speedcut import agents
from speedcut.film import direct, options, pipeline, script
from speedcut.project import ProjectError


def test_longform_options_and_short_boundaries():
    assert 600 in options.SECONDS and options.clean({"seconds": 600})["seconds"] == 600
    assert server.NewProject(id="lesson", mode="film", seconds=720).seconds == 720
    assert server.IdeaSettings(seconds=3600).seconds == 3600
    assert not script.is_longform({"seconds": 180})
    assert not script.is_longform({"seconds": 720, "seconds_auto": True})
    assert script.is_longform({"seconds": 181})
    with pytest.raises(ProjectError, match="180초"):
        pipeline.check_brief(pipeline.Brief(title="쇼츠", topic="원본 편집", presentation="footage", seconds=181))


@pytest.mark.parametrize("seconds, count", [(240, 4), (720, 10), (3600, 48)])
def test_longform_chapters_and_render_handoff(monkeypatch, seconds, count):
    brief = pipeline.Brief(title="테스트", topic="롱폼 제작 방법", aspect="16:9", seconds=seconds).model_dump()
    research = {"evidence": True, "sources": [{"id": "r1", "source": "official", "title": "사용법"}]}
    outline = {"title": "영상 길이를 직접 정하려면 어디를 눌러야 할까요?",
               "hook_title": ["영상 길이", "직접 정하기"], "styles": ["flat"],
               "story": {key: f"{key} 설명" for key in script.STORY_PARTS},
               "chapters": [f"장 {n}" for n in range(count)]}
    prompts = []

    def ask(agent, prompt, **kwargs):
        prompts.append(prompt)
        if "구성안만" in prompt:
            return json.dumps(outline)
        if "대본 편집자" in prompt:
            return '{"issue": null, "closing_issue": null}'
        part = int(prompt.split("영상 ")[1].split("/")[0])
        size = int(prompt.split("공백 제외 약 ")[1].split("자")[0]) // 15
        lines = [{"narration": f"{part}장{i}번" + "가" * (size - 6) + ".", "caption": f"내용 {part}-{i}",
                  "visual": "화면", "source_ids": ["r1"]} for i in range(15)]
        if len(prompts) == 3:
            lines[0]["source_ids"] = ["missing"]
        if part == count:
            return json.dumps({"lines": lines[:-2], "closing_lines": lines[-2:]})
        return json.dumps({"lines": lines})

    monkeypatch.setattr(agents, "ask_any", ask)
    result = script.write(brief, research, [{"slug": "flat", "name": "도형"}], "codex")
    n = 15 * count + 1
    assert len(prompts) == count + 3 and "missing" in prompts[3]
    assert [row["id"] for row in result["lines"]] == list(range(1, n + 1))
    assert result["story"]["turn_line"] == (count // 2) * 15 + 1
    assert result["closing_line_ids"] == [n - 2, n - 1]
    assert result["ending_line_id"] == n and result["lines"][-1]["narration"] == script.ENDING
    edit = pipeline.ScriptEdit(revision="0" * 64, title=result["title"], hook_title=result["hook_title"],
                               logline="", lines=result["lines"])
    assert len(edit.lines) == n
    voice = {"voice": "test", "durations": {str(i): seconds / n for i in range(1, n + 1)}, "total_sec": seconds}
    notes = direct.brief_markdown(brief, result, voice, "flat", "")
    assert "롱폼 연출" in notes and "쇼츠 속도" not in notes and f"voice/{n}.wav" in notes
    assert script.ENDING in pipeline._captions(result, voice["durations"])


def test_longform_voice_reuses_every_unchanged_line(tmp_path, monkeypatch):
    from speedcut.film import voice

    calls = []

    def record(script, folder, speaker, **kwargs):
        calls.append([row["id"] for row in script["lines"]])
        for row in script["lines"]:
            (folder / f"{row['id']}.wav").write_bytes(row["narration"].encode())
        return {"durations": {str(i): 4.0 for i in calls[-1]}}

    monkeypatch.setattr(voice, "_synthesize", record)
    lines = [{"id": i, "narration": f"대사 {i}번", "caption": f"자막 {i}번"} for i in range(1, 152)]
    for text in ("처음 설명", "수정한 설명"):
        lines[140]["narration"] = text
        result = voice.synthesize({"lines": lines}, tmp_path / "voice", next(iter(voice.EDGE_VOICES)))
        assert result["total_sec"] == 604 and "151" in result["durations"]
    assert calls == [list(range(1, 152)), [141]]
