from speedcut.film import direct, script_scenes, web_research


def test_script_scene_plan_reuses_original_and_earlier_patches():
    original = {"lines": [{"id": i, "visual": text} for i, text in enumerate(("처음", "기존 전환", "결말"), 1)]}
    original_voice = {"durations": {str(i): 2 for i in range(1, 4)}}
    previous = {"cues": script_scenes.cues(original, original_voice)}
    amended = {"lines": [{"id": i, "visual": text} for i, text in enumerate(("처음", "새 전환", "새 줄", "결말"), 1)]}
    new_voice = {"durations": {str(i): 2 for i in range(1, 5)}}
    positions = {1: 1, 2: 2, 3: 4}
    result = script_scenes.plan(previous, original, amended, new_voice, positions, style="pop-art", log=lambda _: None)
    segments = result["visual_segments"]
    patch = result["scene_patch"]
    assert [cue["line"] for cue in patch["cues"]] == [2, 3]
    assert segments[0]["source_start"] == 0 and "source" not in segments[0]
    assert segments[1]["source"] == segments[2]["source"] == patch["source"]
    assert segments[3]["source_start"] == script_scenes.boundaries(previous["cues"])[2] and "source" not in segments[3]
    retimed = script_scenes.plan(result, amended, amended, new_voice, {i: i for i in range(1, 5)},
                                 style="pop-art", log=lambda _: None)
    assert "scene_patch" not in retimed and retimed["visual_segments"] == segments


def test_web_research_reads_news_and_community_context(monkeypatch):
    article = "Earth's atmosphere scatters more short wavelength light. Red light can bend toward the Moon."
    reaction = "I was wondering why the previous lunar eclipse looked so much darker. It was difficult to see."
    raw = {
        "https://science.nasa.gov/eclipse": f"<title>NASA Eclipse</title><p>{article}</p>",
        "https://www.space.com/eclipse": f"""<title>News coverage</title>
            <meta property="og:image" content="/eclipse-main.jpg">
            <article><p>{article}</p><figure><img data-src="/eclipse-line.jpg" alt="Shadow path">
            <img src="/logo.png"></figure></article>""",
        "https://news.ycombinator.com/item?id=123": f"<title>Discussion</title><div class='commtext c00'>{reaction}</div>",
    }
    monkeypatch.setattr(web_research, "_get", lambda url: (url, raw[url]))
    rows = web_research.look_up("eclipse", list(raw), log=print, search=False)
    assert [row["source"] for row in rows] == ["official", "news", "community"]
    assert rows[2]["transcript"] == reaction
    assert "article_images" not in rows[1]


def test_web_research_filters_unrelated_results_before_assigning_source_ids(monkeypatch):
    report = "백내장 수술 관련 환자 안내를 정리한 자료입니다. 안내 내용은 원문에서 확인할 수 있습니다. " * 2
    help_text = "계정 인증 코드를 설정하는 방법을 안내하는 도움말입니다. 앱 설정에서 인증 코드를 확인하세요. " * 2
    misc = "분야별 생활 자료를 정리한 게시물입니다. 게시물마다 가까운 지역의 행사 목록을 소개합니다. " * 2
    raw = {
        "https://support.google.com/accounts/otp": f"<title>구글 계정 도움말</title><p>{help_text}</p>",
        "https://hira.or.kr/notice": f"<title>보도자료</title><p>{report}</p>",
        "https://example.org/misc": f"<title>기사 정리</title><p>{misc}</p>",
    }
    monkeypatch.setattr(web_research, "_get", lambda url: (url, raw[url]))
    rows = web_research.look_up("백내장 수술전 꼭 알아야 할 6가지 질문 총정리", list(raw), log=lambda _: None, search=False)
    assert [(row["id"], row["source"], row["url"]) for row in rows] == [("r1", "official", "https://hira.or.kr/notice")]


def test_animation_brief_uses_timing_and_ignores_retired_insert_data():
    script = {"title": "자료 비교", "logline": "가구 비교", "lines": [
        {"id": 1, "narration": "공식 집계입니다.", "caption": "공식 집계", "visual": "두 막대가 올라간다."},
    ]}
    brief = {"aspect": "9:16", "seconds": 25, "topic": "자료 비교", "concat_editable": True}
    voice = {"voice": "test", "durations": {"1": 2.0}, "total_sec": 2.0}
    manifest = {"cues": script_scenes.cues(script, voice), "inserts": [{"asset": {"title": "예전 사진"}}]}
    prompt = direct.brief_markdown(brief, script, voice, "caption-news", "자료", manifest)
    assert "1번 음성: 0.300~2.300초" in prompt
    assert "두 막대가 올라간다." in prompt and "예전 사진" not in prompt
