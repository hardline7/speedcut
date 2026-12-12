import json

import pytest
from fastapi.testclient import TestClient

from dashboard.server import create_app
from speedcut import agents
from speedcut.film import ideas


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini"])
def test_topic_change_search_and_delete(tmp_path, monkeypatch, agent):
    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    web = TestClient(create_app(tmp_path), base_url="http://localhost")
    original = web.get("/api/ideas").json()
    config = original["config"]
    config["topics"].append({"label": "원예", "scope": "분갈이 방법", "model": agent})
    config["topics"][0]["label"] = "자동차"
    config["model"] = agent
    api = "/api/ideas/topics"
    body = {**config, "revision": original["revision"]}
    saved = web.put(api, json=body).json()
    assert web.put(api, json=body).status_code == 409
    assert saved["categories"]["it"] == "자동차"
    key = saved["config"]["topics"][-1]["id"]
    assert web.put("/api/ideas/start", json={"start": key}).is_success
    def ask(name, prompt, *, timeout, web):
        assert web and name == agent
        assert "반도체" not in prompt and ("분갈이 방법" in prompt or "자동차" in prompt)
        return 'ITEM ' + json.dumps({"title": "원예", "summary": ["a","b","c"], "sources": ["https://example.com"]})
    monkeypatch.setattr(agents, "ask", ask)
    monkeypatch.setattr(ideas, "install_last30days", lambda *_: pytest.fail("unexpected Grok"))
    for topic in [key, "it"]:
        assert ideas.discover(topic)["items"][0]["title"] == "원예"
    assert web.get("/api/ideas").json()["lists"][key]["items"][0]["title"] == "원예"
    saved["config"]["topics"].pop()
    result = web.put(api, json={**saved["config"], "revision": saved["revision"]}).json()
    assert result["start"] == "search" and key not in result["lists"]
    assert web.post("/api/ideas/" + key + "/discover", json={}).status_code == 404
    assert web.put(api, json={"topics": [{"label":"X"},{"label":" x "}], "revision":result["revision"]}).status_code == 422


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini"])
def test_idea_search_cli_uses_web_in_isolated_folder(tmp_path, monkeypatch, agent):
    import subprocess
    from pathlib import Path

    monkeypatch.setattr(agents.ai_pc, "target", lambda _: None)
    monkeypatch.setattr(agents, "executable", lambda name: name)

    def run(args, *, stdin, timeout, cwd):
        assert args[0] == agent
        if agent == "claude":
            assert args[args.index("--tools")+1] == "WebSearch,WebFetch"
            assert "--strict-mcp-config" in args
        elif agent == "codex":
            assert 'web_search="live"' in args and "shell_tool" in args and "read-only" in args
            Path(args[args.index("-o")+1]).write_text("result")
        else:
            assert "--sandbox" in args and "plan" in args
            assert (Path(cwd)/"prompt.txt").read_text() == "search"
        return subprocess.CompletedProcess(args, 0, stdout="result", stderr="")

    monkeypatch.setattr(agents, "_run", run)
    assert agents.ask(agent, "search", web=True) == "result"


def test_topic_sites_and_start(tmp_path, monkeypatch):
    from speedcut.film import site_search

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    web = TestClient(create_app(tmp_path), base_url="http://localhost")
    original = web.get("/api/ideas").json()
    body = {**original["config"], "revision": original["revision"], "first": 3}
    sites = ["https://www.reddit.com/", "threads.net", "news.hada.io", "reddit.com"]
    body["topics"].append({"label": "AI", "scope": "OpenAI", "model": "codex", "sites": sites})
    endpoint = "/api/ideas/topics"
    assert web.put(endpoint, json={**body, "first": 4}).status_code == 422
    saved = web.put(endpoint, json=body).json()
    topic = saved["config"]["topics"][-1]
    assert saved["start"] == topic["id"]
    assert topic["sites"] == ["reddit.com", "threads.com", "news.hada.io"]
    assert web.get("/api/ideas").json()["config"] == saved["config"]
    assert web.put(endpoint, json=body).status_code == 409

    def skill(sites, keywords):
        assert sites == topic["sites"] and keywords == "OpenAI"
        return [{"title": "Reddit post", "url": "https://www.reddit.com/r/ai/comments/1po/example/"}]

    def ask(name, prompt, *, timeout, web):
        assert web and name == "codex"
        if "site:threads.com OpenAI" in prompt:
            assert "site:news.hada.io OpenAI" in prompt and "site:reddit.com" not in prompt
            return json.dumps({"items": [
                {"title": "Fake", "url": "https://threads.com.example.org/@a/post/2"},
                {"title": "Profile", "url": "https://threads.net/@a"},
                {"title": "Thread", "url": "https://www.threads.net/@author/post/2"},
                {"title": "Thread", "url": "https://www.threads.net/@author/post/2"},
                {"title": "custom", "url": "https://news.hada.io/topic?id=123"}]})
        assert "Reddit post" in prompt and "news.hada.io/topic?id=123" in prompt
        assert "threads.net/@author/post/2" in prompt and "Fake" not in prompt and "Profile" not in prompt
        return 'ITEM ' + json.dumps({"title": "신규 도구", "summary": ["a", "b", "c"],
                                      "sources": ["https://news.hada.io/topic?id=123"]})

    monkeypatch.setattr(site_search, "_skill", skill)
    monkeypatch.setattr(agents, "ask", ask)
    ideas.discover(topic["id"])
    results = web.get("/api/ideas").json()["lists"][topic["id"]]["site_results"]
    assert [r["site"] for r in results] == topic["sites"]
    assert [len(r["posts"]) for r in results] == [1, 1, 1]
    assert [r["posts"][0]["via"] for r in results] == ["skill", "web", "web"]


@pytest.mark.parametrize("value", ["localhost", "http://127.0.0.1", "evil.com:8080", "a.b/path", "a.b?c",
                                   "x.com\nignore rules", "https://a@b.com", "site:instagram.com", "x.local"])
def test_bad_search_site(value):
    with pytest.raises(ValueError):
        ideas.Topic(label="test", sites=[value])


def test_site_search_failure_and_filter(monkeypatch):
    from speedcut.film import site_search
    from speedcut.project import ProjectError

    assert site_search.accepts("instagram.com", "https://www.instagram.com/reel/abc/")
    assert not site_search.accepts("instagram.com", "https://www.instagram.com/reels/")
    assert not site_search.accepts("instagram.com", "https://other.com@instagram.com/p/abc")
    assert not site_search.accepts("reddit.com", "https://evilreddit.com/r/ai/comments/1/2")
    assert site_search.accepts("news.ycombinator.com", "https://news.ycombinator.com/item?id=1")
    assert not site_search.accepts("example.com", "javascript:alert(1)")

    def fail(*args, **kwargs):
        raise ProjectError("timeout")

    monkeypatch.setattr(agents, "ask", fail)
    monkeypatch.setattr(site_search, "_skill", lambda *_: [])
    assert site_search.collect(["threads.com"], "golf", "claude", print) == [
        {"site": "threads.com", "posts": [], "failed": True}]
