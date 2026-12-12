from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import os
import time
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from dashboard.server import create_app
from speedcut import agents, ai_pc, auth, db
from speedcut.project import ProjectError


def test_local_plan_start(tmp_path, monkeypatch):
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    client = TestClient(create_app(tmp_path), base_url="http://localhost")
    assert client.get("/api/ideas").json()["start"] == "search"
    assert client.put("/api/ideas/start", json={"start": "finance"}).is_success
    assert client.put("/api/ideas/start", json={"start": "invalid"}).status_code == 422
    assert client.get("/api/ideas").json()["start"] == "finance"
    assert client.get("/api/ai-pc").json()["available"] is False
    assert client.post("/api/ai-pc/code", json={}).status_code == 403
    assert client.post("/api/ai-pc/worker/poll", json={"installed": []}).status_code == 404


def test_offline_does_not_use_shared_ai(monkeypatch):
    monkeypatch.setattr(ai_pc, "target", lambda _: {"online": False})
    monkeypatch.setattr(agents, "executable", lambda _: pytest.fail("server fallback"))
    with pytest.raises(ProjectError, match="오프라인"):
        agents.ask_any("claude", "private")
    with pytest.raises(ProjectError, match="오프라인"):
        agents.grok_stream("private", search_only=True)


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    uri = os.getenv("SPEEDCUT_TEST_DATABASE_URL")
    if not uri:
        pytest.skip("PostgreSQL test database required")
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", uri)
    app = create_app(tmp_path)
    users = ["pc-" + uuid4().hex[:12] for _ in range(2)]
    clients = []
    try:
        for name in users:
            auth.add_user(name, "personal-ai-test")
            client = TestClient(app, base_url="http://localhost")
            client.cookies.set("speedcut_session", auth.start_session(auth.verify(name, "personal-ai-test", None), None, "test"))
            clients.append(client)
        yield users, clients
    finally:
        with db.connect() as conn:
            conn.execute("DELETE FROM users WHERE name=ANY(%s)", (users,))


def test_pair_claim_revoke_and_user_isolation(accounts, monkeypatch):
    users, (first, second) = accounts
    base = "/api/ai-pc"
    route = base + "/worker/"
    assert first.put("/api/ideas/start", json={"start": "life"}).is_success
    assert second.get("/api/ideas").json()["start"] == "search"
    assert first.get("/api/ideas").json()["start"] == "life"
    bundle = ZipFile(BytesIO(first.get(base + "/download").content))
    assert b'http://localhost' in bundle.read("speedcut_ai.py")
    assert "Start-AI.cmd" in bundle.namelist()
    report = {"installed": ["codex", "grok"]}
    assert first.post(route+"poll", json=report).status_code == 401

    def pair(client):
        code = client.post(base + "/code", json={}).json()["code"]
        headers = {"Authorization": "Bearer " + code}
        body = {**report, "device": "my-pc"}
        response = client.post(route+"pair", headers=headers, json=body)
        assert response.is_success, response.status_code
        assert client.post(route+"pair", headers=headers, json=body).status_code == 401
        return {"Authorization": "Bearer " + response.json()["token"]}

    mine, other = pair(first), pair(second)
    status = first.get(base).json()["worker"]
    assert status["online"] and status["enabled"] == []
    assert second.get(base).json()["worker"]["id"] != status["id"]
    config = {"worker": status["id"], "enabled": True}
    assert second.post(base+"/providers/codex", json=config).status_code == 409

    def poll(header):
        return first.post(route+"poll", headers=header, json=report).json()["job"]

    def respond():
        for _ in range(60):
            assert poll(other) is None
            task = poll(mine)
            if task:
                assert poll(mine) is None
                url = route+"result/"+task["id"]
                answer = {"answer": '{"ok":true}'}
                assert first.post(url, headers=other, json=answer).status_code == 409
                assert first.post(url, headers=mine, json=answer).is_success
                assert first.post(url, headers=mine, json=answer).status_code == 409
                return task
            time.sleep(0.05)
        raise AssertionError("no personal job")

    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(first.post, base+"/providers/codex", json=config)
        assert respond()["agent"] == "codex"
        assert future.result().json()["worker"]["enabled"] == ["codex"]

        def submit():
            ai_pc.ACTOR.set(users[0])
            from speedcut import reasoning
            with reasoning.use("codex", "ultra"):
                return agents.ask_any("codex", "sample script", timeout=6)

        monkeypatch.setattr(agents, "executable", lambda _: pytest.fail("unexpected server call"))
        future = executor.submit(submit)
        job = respond()
        assert job["prompt"] == "sample script" and job["effort"] == "ultra"
        assert future.result() == '{"ok":true}'
    assert first.request("DELETE", base, json={}).is_success
    assert first.post(route+"poll", headers=mine, json=report).status_code == 401
    assert poll(other) is None


def test_queue_keeps_each_submitter_after_restarting(tmp_path, monkeypatch):
    from dashboard.jobs import Jobs
    from speedcut.project import Project
    from speedcut.core.state_manager import StateManager

    queue = Jobs(tmp_path)
    queue.film_batch_id = "waiting"
    for name in ("one", "two"):
        item = Project(tmp_path / "projects" / name)
        item.create_folders()
        StateManager(item).initialize("film", title=name)
        actor = ai_pc.ACTOR.set("user-" + name)
        try:
            queue.start_film_batch([name])
        finally:
            ai_pc.ACTOR.reset(actor)
    resumed = Jobs(tmp_path)
    assert [(item.root.name, owner) for item, owner in resumed._queued_films()] == [
        ("one", "user-one"), ("two", "user-two")]
    assert ai_pc.ACTOR.get() == ""


def test_app_login_per_provider_and_files(accounts, tmp_path):
    users, (web, other) = accounts
    base = "/api/ai-pc"
    route = base + "/worker/"
    binary = web.get(base + "/windows")
    assert binary.content[:2] == b"MZ" and 'SpeedCutAI.exe' in binary.headers["content-disposition"]
    assert web.post(base + "/login/shell", json={}).status_code == 422
    report = {"installed": list(ai_pc.PROVIDERS), "device": "test-pc"}

    def post(path, secret, **body):
        return web.post(route + path, json=body, headers={"Authorization": "Bearer " + secret})

    def start(name, previous=""):
        ticket = web.post(base + "/login/" + name, json={}).json()
        assert len(ticket["code"]) == 24
        assert web.get(base).json()["login"]["state"] == "opening"
        assert other.get(base).json()["login"] is None
        assert post("pair", ticket["code"], **report).status_code == 401
        info = post("inspect", ticket["code"], previous=previous).json()
        assert info["account"] == users[0] and info["provider"] == name
        assert info["paired"] == bool(previous)
        assert post("inspect", ticket["code"]).status_code == 401
        assert web.get(base).json()["login"] == {"request_id": ticket["request_id"], "provider": name, "state": "waiting"}
        return info["secret"]

    token = ""
    for i, provider in enumerate(ai_pc.PROVIDERS):
        secret = start(provider, token)
        if not token:
            assert post("activate", secret, state="connected", **report).status_code == 401
        result = post("activate", secret, previous=token, approved=not token, state="connected", **report).json()
        assert result["provider"] == provider
        assert not token or token == result["token"]
        token = result["token"]
        assert post("activate", secret, approved=True, state="connected", **report).status_code == 401
        assert web.get(base).json()["worker"]["enabled"] == list(ai_pc.PROVIDERS[:i+1])
        assert web.get(base).json()["login"]["state"] == "connected"

    for state in ("missing", "failed", "cancelled"):
        assert post("activate", start("codex"), approved=True, state=state, **report).is_success
        assert web.get(base).json()["login"]["state"] == state
        assert web.get(base).json()["worker"]["enabled"] == list(ai_pc.PROVIDERS)

    secret = start("codex", token)
    path = base + "/login/" + web.get(base).json()["login"]["request_id"]
    assert other.request("DELETE", path, json={}).is_success
    assert web.get(base).json()["login"] is not None
    assert web.request("DELETE", path, json={}).is_success
    assert post("activate", secret, previous=token, state="connected", **report).status_code == 401

    video = tmp_path / "video.mp4"
    video.write_bytes(b"sample")
    second = post("pair", other.post(base + "/code", json={}).json()["code"], **report).json()["token"]

    def submit():
        ai_pc.ACTOR.set(users[0])
        return agents.ask("gemini", "describe", timeout=6, files=[video])

    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(submit)
        for _ in range(50):
            job = post("poll", token, **report).json()["job"]
            if job:
                break
            time.sleep(.05)
        assert job and job["files"] == [video.name]
        media = {"task": job["id"], "name": video.name}
        assert post("media", second, **media).status_code == 404
        assert post("media", token, **media).content == video.read_bytes()
        assert post("result/" + job["id"], token, answer="done").is_success
        assert future.result() == "done"
        assert post("media", token, **media).status_code == 404


def test_concat_local_handoff_is_single_use_and_scoped(accounts, tmp_path):
    from speedcut.project import Project
    from speedcut.cli import DEMO
    project = Project(tmp_path / "projects" / "demo")
    project.initialize(DEMO)
    _, (web, other) = accounts
    version = "c"*32
    root = project.work / "concat" / version
    root.mkdir(parents=True)
    (root / "edit.zip").write_bytes(b"only this snapshot")
    url = "/api/projects/demo/concat/local"
    assert web.post(url, json={"version":"../bad"}).status_code == 422
    assert web.post(url, json={"version":"d"*32}).status_code == 404
    ticket = web.post(url, json={"version":version}).json()
    query = url + "/" + ticket["id"]
    assert other.get(query).status_code == 404
    assert web.get(query).json()["status"] == "waiting"
    def call(route, key, status=""):
        return web.post("/api/concat-local/"+route,json={"status":status},headers={"Authorization":"Bearer "+key})
    assert call("receive", ticket["code"]).status_code == 401
    launch = call("claim", ticket["code"]).json()
    assert launch["project"]=="demo" and launch["version"]==version
    assert call("claim", ticket["code"]).status_code == 401
    assert call("receive",launch["secret"]).content==b"only this snapshot"
    assert call("receive",launch["secret"]).status_code==401
    assert call("result",launch["secret"],"opened").is_success
    assert call("result",launch["secret"],"failed").status_code==401
    assert web.get(query).json()["status"]=="opened"


def test_concat_local_sync_to_assigned_worker_and_new_version(accounts, tmp_path, monkeypatch):
    import json
    from speedcut import renderq
    from speedcut.project import Project, data_hash
    from speedcut.cli import DEMO
    from speedcut.film import concat_sync, concat_footage
    from dashboard.jobs import Jobs

    (user, _), (web, other) = accounts
    project = Project(tmp_path / "projects" / "demo")
    project.initialize(DEMO)
    version = "c"*32
    source = project.work / "concat" / version
    folder = source / "project"
    (folder / "assets").mkdir(parents=True)
    doc = {"concat-project": 1, "items": {"title": "before"}, "lanes": {}, "sequences": {},
           "media":{"m1":{"path":"assets/001.mp4"}}}
    (folder / "project.concat").write_text(json.dumps(doc))
    (folder / "concat.json").write_text("{}")
    (folder / "assets/001.mp4").write_bytes(b"video")
    with ZipFile(source / "edit.zip", "w") as z:
        for f in folder.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(folder))
    (source / "roles.json").write_text("{}")
    meta = json.dumps({"version":version, "created":"yesterday","path":"C:/original", "worker":"desk"})
    (source / "version.json").write_text(meta)
    (source.parent / "current.json").write_text(meta)
    api = "/api/projects/demo/concat"
    def call(name, key, body):
        return web.post("/api/concat-local/"+name,json=body,headers={"Authorization":"Bearer "+key})
    ticket = web.post(api+"/local",json={"version":version}).json()
    auth = call("claim",ticket["code"],{}).json()["secret"]
    assert call("sync",auth,doc).status_code==401
    assert call("result",auth,{"status":"opened","sync":True}).is_success
    assert call("sync",auth,doc).json()["revision"] is None
    assert call("sync",auth,{**doc,"media":{"m1":{"path":"C:/other"}}}).status_code==409
    doc["items"]["title"]="edited"
    rev=call("sync",auth,doc).json()["revision"]
    assert other.get(api+"/local").json()=={}
    assert web.get(api+"/local").json()[version]["revision"]==rev
    monkeypatch.setattr(renderq, "enabled", lambda:True)
    monkeypatch.setattr(renderq, "worker_for", lambda token:token)
    monkeypatch.setattr(renderq, "claim", lambda *a,**kw:None)
    monkeypatch.setattr(renderq, "report_concat", lambda *a:None)
    monkeypatch.setattr(concat_footage, "workers", lambda:[{"name":"desk"}])
    monkeypatch.setattr(Jobs, "start", lambda self,id,args:{"command":args})
    url = "/api/worker/next?concat_only=true&concat_sync=true&wait=0"
    headers = {"Authorization":"Bearer desk"}
    assert web.get(url,headers={"Authorization":"Bearer other"}).status_code==204
    job = web.get(url,headers=headers).json()
    assert job["revision"] == rev
    class Worker:
        def download(self, path, target):
            assert web.get(path,headers={"Authorization":"Bearer other"}).status_code==404
            target.write_bytes(web.get(path,headers=headers).content)
        def json(self, method, path, body):
            assert web.post(path,headers=headers,json=body).is_success
    cache = tmp_path / "pc"
    concat_sync.receive(Worker(),job,cache)
    assert web.get(api+"/local").json()[version]["received"]
    body={"version":version,"worker":"desk","local_revision":rev}
    assert "--cached" in web.post(api+"/render",json=body).json()["command"]
    assert other.post(api+"/render",json=body).status_code==409
    doc["items"]["title"]="newer"
    assert call("sync",auth,doc).is_success
    assert web.post(api+"/render",json=body).status_code==409
    staging = tmp_path / "staging"
    staging.mkdir()
    concat_sync.stage(project,version,data_hash(user),rev,staging,cached=True)
    concat_sync.hydrate(staging,cache)
    assert (staging/"project/assets/001.mp4").read_bytes()==b"video"
    assert json.loads((staging/"project/project.concat").read_text())["items"]["title"]=="edited"
    assert json.loads((folder/"project.concat").read_text())["items"]["title"]=="before"
