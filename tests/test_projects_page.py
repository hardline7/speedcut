from fastapi.testclient import TestClient

from dashboard.server import create_app
from speedcut.cli import DEMO
from speedcut.media import ffmpeg
from speedcut.project import Project


def test_project_list_only_has_poster_urls_for_available_media(tmp_path):
    project = Project(tmp_path / "projects" / "demo")
    project.initialize(DEMO)
    client = TestClient(create_app(tmp_path), base_url="http://127.0.0.1")
    assert client.get("/projects").status_code == 200
    assert client.get("/api/projects").json()[0]["poster"] is None
    assert client.get("/api/projects/demo/media/poster").status_code == 204
    assert client.get("/api/presets/preview?id=demo").json()["poster"] is None

    movie = project.output / "final.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=size=64x64:duration=1", "-c:v", "libx264", movie)
    url = client.get("/api/projects").json()[0]["poster"]
    assert url == "/api/projects/demo/media/poster"
    assert client.get(url).headers["content-type"] == "image/jpeg"


def test_delete_project_moves_its_files_and_rejects_an_active_project(tmp_path):
    project = Project(tmp_path / "projects" / "demo")
    project.initialize(DEMO)
    client = TestClient(create_app(tmp_path), base_url="http://127.0.0.1")
    with project.locked():
        assert client.request("DELETE", "/api/projects/demo", json={}).status_code == 409
        assert project.root.is_dir()

    response = client.request("DELETE", "/api/projects/demo", json={})
    assert response.status_code == 200
    assert response.json() == {"deleted": "demo"}
    assert client.get("/api/projects").json() == []
    assert client.get("/api/projects/demo").status_code == 404
    saved, = (tmp_path / "projects" / ".trash").glob("demo-*")
    assert (saved / "project.json").is_file()
    assert (saved / "raw" / "storyboard.json").is_file()

    trash, = client.get("/api/project-trash").json()
    assert trash["id"] == "demo"
    assert trash["archive"] == saved.name
    restore_url = f"/api/project-trash/{saved.name}/restore"
    restored = client.post(restore_url, json={})
    assert restored.json() == {"restored": "demo"}
    assert client.get("/api/projects/demo").status_code == 200
    assert (project.original / "storyboard.json").is_file()
    assert client.get("/api/project-trash").json() == []
    assert client.post(restore_url, json={}).status_code == 404


def test_restore_lists_older_archives_and_does_not_replace_a_live_project(tmp_path):
    projects = tmp_path / "projects"
    original = Project(projects / "demo")
    original.initialize(DEMO)
    manifest = (original.root / "project.json").read_bytes()
    trash = projects / ".trash"
    trash.mkdir()
    old_archive = trash / ("demo-" + "a" * 32)
    original.root.rename(old_archive)

    original.initialize(DEMO.model_copy(update={"topic": "새 프로젝트"}))
    new_manifest = (original.root / "project.json").read_bytes()
    client = TestClient(create_app(tmp_path), base_url="http://127.0.0.1")
    archived, = client.get("/api/project-trash").json()
    assert archived["id"] == "demo"
    result = client.post(f"/api/project-trash/{old_archive.name}/restore", json={})
    assert result.status_code == 409
    assert (original.root / "project.json").read_bytes() == new_manifest
    assert (old_archive / "project.json").read_bytes() == manifest


def test_deleted_finance_idea_returns_and_can_be_queued_again(tmp_path, monkeypatch):
    from dashboard.jobs import Jobs
    from speedcut.core.state_manager import StateManager
    from speedcut.film import lemo, pipeline
    from speedcut.project import atomic_text, json_text

    item = {"id": "abcdef0123", "title": "별빛시 어린이 도서관 예산 공개",
            "kind": "이슈", "format": "news", "seconds": 40, "reference": None,
            "summary": ["별빛시가 도서관 예산을 발표했습니다."], "sources": ["https://example.org/finance"]}
    catalog = tmp_path / "ideas"
    catalog.mkdir()
    atomic_text(catalog / "finance.json", json_text({"items": [], "used": [item["title"]]}))
    for name in ("film-a", "film-b"):
        project = Project(tmp_path / "projects" / name)
        project.create_folders()
        StateManager(project).initialize("film", title="제작 중에 수정한 제목",
                                         film_idea={"category": "finance", **item})

    captured = []
    monkeypatch.setattr(lemo, "check", lambda: {"ok": True})
    monkeypatch.setattr(pipeline, "create_batch", lambda _home, items, _settings: captured.extend(items) or ["reused"])
    monkeypatch.setattr(Jobs, "start_film_batch", lambda *_: {"id": "test-job"})
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        def finance():
            return client.get("/api/ideas").json()["lists"]["finance"]["items"]

        assert finance() == []
        assert client.request("DELETE", "/api/projects/film-a", json={}).status_code == 200
        assert finance() == []
        assert client.request("DELETE", "/api/projects/film-b", json={}).status_code == 200
        assert finance() == [item]
        queued = client.post("/api/ideas/generate", json={"items": [{"category": "finance", "id": item["id"]}]})
        assert queued.status_code == 202
        assert captured == [{"category": "finance", "item": item}]

        deleted = next(row for row in client.get("/api/project-trash").json() if row["id"] == "film-a")
        assert client.post(f"/api/project-trash/{deleted['archive']}/restore", json={}).status_code == 200
        assert finance() == []


def test_plan_accepts_more_films_while_busy_and_resumes_queue_after_restart(tmp_path, monkeypatch):
    from contextlib import ExitStack
    from threading import Event

    from dashboard.jobs import Jobs
    from speedcut.core.state_manager import StateManager
    from speedcut.film import lemo, pipeline
    from speedcut.project import atomic_text, json_text

    monkeypatch.setenv("SPEEDCUT_HOME", str(tmp_path))
    monkeypatch.setattr(lemo, "check", lambda: {"ok": True})
    monkeypatch.setattr(pipeline, "project_id", lambda _title, slot: f"film-queue-{slot}")
    ids = ["1000000001", "1000000002"]
    catalog = tmp_path / "ideas"
    catalog.mkdir()
    atomic_text(catalog / "finance.json", json_text({"items": [
        {"id": id_, "title": title, "summary": [title], "sources": [], "format": "news"}
        for id_, title in zip(ids, ["환율 하락", "금리 변화"], strict=True)
    ]}))
    previous = Project(tmp_path / "projects" / "already-running")
    previous.create_folders()
    StateManager(previous).initialize("film", title="진행 중")

    ran = []
    finished = Event()

    def run(self, id_, project, command, uploads):
        assert self.home == tmp_path and command[:2] == ["film", "run"] and not uploads
        ran.append(project)
        manager = StateManager(Project(tmp_path / "projects" / project))
        state = manager.load()
        state.status = "BLOCKED" if len(ran) == 1 else "DONE"
        manager.save(state)
        with self.lock:
            self.active.remove(project)
            self.rows[id_]["status"] = "done"
        if len(ran) == 2:
            finished.set()

    monkeypatch.setattr(Jobs, "_run", run)

    def client():
        return TestClient(create_app(tmp_path), base_url="http://127.0.0.1")

    with ExitStack() as stack:
        with previous.locked():
            with client() as submitting:
                for id_, project in zip(ids, ["film-queue-1", "film-queue-2"], strict=True):
                    result = submitting.post("/api/ideas/generate", json={"items": [{"category": "finance", "id": id_}]})
                    assert result.status_code == 202, result.text
                    assert result.json()["projects"] == [project]
                    assert submitting.get(f"/api/projects/{project}").json()["queued"] is True
                assert submitting.post("/api/projects/film-queue-2/resume", json={}).status_code == 409
            resumed = stack.enter_context(client())
            assert resumed.get("/api/ideas").json()["generating"] is True
            assert not ran
        assert finished.wait(5)
        assert ran == ["film-queue-1", "film-queue-2"]
        assert resumed.get("/api/projects/film-queue-2").json()["status"] == "DONE"
