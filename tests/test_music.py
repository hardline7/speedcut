import json
import os
import wave

import pytest

from speedcut.film import music, script
from speedcut.project import ProjectError
from tests.test_film import _answer

SCRIPT = {"mood": "긴박", "story": {"turn_line": 3},
          "music": {"caption": "dark synthwave pulse with tense strings", "bpm": 118, "key": "D minor",
                    "arc": {"intro": "single heartbeat kick", "turn": "drop to a sparse piano"}},
          "lines": [{"id": n} for n in range(1, 5)]}
VOICE = {"durations": {"1": 2.0, "2": 4.0, "3": 3.0, "4": 5.0}}


def _wav(path, seconds=2.0):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\x00\x20\x00\xe0" * int(12000 * seconds))


def test_plan_times_the_turn_from_the_voice_track_and_uses_the_script_brief():
    ask = music.plan(SCRIPT, VOICE)
    # 줄 시작: 0, 2.25, 6.5, 9.75 / 말이 끝나는 곳 14.75초 → 14.75 + 1.5 + 3 → 20초
    assert ask["duration"] == 20 and ask["turn_at"] == 6.5 and ask["spoken"] == 14.8
    assert ask["bpm"] == 118 and ask["key"] == "D minor" and ask["mood"] == "긴박"
    assert ask["caption"].startswith("dark synthwave") and "turn around 6s drop to a sparse piano" in ask["caption"] and ask["caption"].endswith("steady level.")
    assert "build layers gradually added" in ask["caption"] and "no vocals" in ask["caption"] and len(ask["caption"]) <= 500


def test_old_scripts_without_a_brief_fall_back_to_the_mood():
    ask = music.plan({"mood": "없는분위기", "lines": [{"id": 1}]}, {"durations": {"1": 40}}, "뉴스")
    assert ask["caption"].startswith(music.MOOD_CAPTIONS["뉴스"]) and ask["duration"] == 45 and ask["bpm"] is None


def test_script_keeps_a_valid_music_brief_and_never_fails_on_a_bad_one():
    brief = {"style": "auto", "seconds": 30}
    good = script._validate({**_answer(18), "music": SCRIPT["music"]}, brief, {"watercolor"})
    assert good["music"]["bpm"] == 118 and good["music"]["arc"] == {"intro": "single heartbeat kick", "turn": "drop to a sparse piano"}
    odd = script._validate({**_answer(18), "music": {"caption": "calm lofi piano bed", "bpm": 999, "key": "H dur"}}, brief, {"watercolor"})
    assert odd["music"] == {"caption": "calm lofi piano bed", "bpm": None, "key": "", "arc": {}}
    assert "music" not in script._validate({**_answer(18), "music": "x"}, brief, {"watercolor"})


def test_generate_here_writes_track_and_result(tmp_path, monkeypatch):
    seen = {}

    def fake(ask, log):
        seen.update(ask)
        _wav(ask["out"])
        return {"ok": True, "seconds": 9.1}

    monkeypatch.setattr(music.ENGINE, "generate", fake)
    made = music.generate_here(music.plan(SCRIPT, VOICE), tmp_path / "m", log=lambda m: None)
    assert made["seconds"] == 9.1 and (tmp_path / "m" / "track.wav").is_file()
    assert seen["lyrics"] == music.STRUCTURE and seen["duration"] == 20 and seen["seed"] == music.SEED
    assert json.loads((tmp_path / "m" / "result.json").read_text(encoding="utf-8"))["mood"] == "긴박"


def test_finish_without_acestep_goes_on_without_bgm(tmp_path, monkeypatch):
    monkeypatch.setattr(music, "_remote", lambda: False)
    digest = music.start(tmp_path / "m", music.plan(SCRIPT, VOICE), "p", log=lambda m: None)
    logs = []
    assert music.finish(tmp_path / "m", digest, "p", log=logs.append) is None and "ACE-Step이 없어" in logs[0]


def test_engine_reports_a_runner_that_fails_to_load(tmp_path, monkeypatch):
    monkeypatch.setattr(music, "available", lambda: False)
    with pytest.raises(ProjectError, match="ACE-Step이 이 PC에 없습니다"):
        music._Engine().generate({}, log=lambda m: None)


@pytest.mark.skipif(not os.environ.get("SPEEDCUT_TEST_DATABASE_URL"), reason="SPEEDCUT_TEST_DATABASE_URL 없음")
def test_music_waits_behind_nothing_and_render_does_not_cancel_it(tmp_path, monkeypatch):
    from speedcut import db, renderq

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", os.environ["SPEEDCUT_TEST_DATABASE_URL"])
    monkeypatch.setenv("SPEEDCUT_RENDER", "remote")
    with db.connect() as conn:
        conn.execute("TRUNCATE render_jobs, render_logs, render_workers RESTART IDENTITY CASCADE")
    work = tmp_path / "home" / "projects" / "p9" / "work" / "music"
    film = tmp_path / "home" / "projects" / "p9" / "film"
    film.mkdir(parents=True)
    (film / "BRIEF.md").write_text("b", encoding="utf-8")
    digest = music.start(work, music.plan(SCRIPT, VOICE), "p9", log=lambda m: None)
    renderq.submit(film, "render", "claude")                      # 렌더를 넣어도 음악 작업은 살아 있어야 합니다
    first = renderq.claim("pc")
    assert first["kind"] == "music" and first["request"] == digest   # 음악이 먼저 처리됩니다
    assert renderq.claim("pc")["id"] == first["id"]                  # 같은 워커가 하던 일부터
