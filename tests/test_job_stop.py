import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

from dashboard import jobs as job_module
from dashboard.server import create_app
from speedcut import renderq


@pytest.mark.skipif(os.name == "nt", reason="Verifies POSIX process groups")
def test_stop_targets_one_job_and_records_reason(tmp_path, monkeypatch):
    popen = job_module.subprocess.Popen
    monkeypatch.setattr(job_module.subprocess, "Popen", lambda _args, **kwargs:
                        popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs))
    stopped = []
    jobs = job_module.Jobs(tmp_path, on_stop=stopped.append)
    first = jobs.start("first", [])
    second = jobs.start("second", [])
    try:
        deadline = time.monotonic() + 4
        while len(jobs.processes) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(jobs.processes) == 2
        assert jobs.stop("first")
        while jobs.get(first["id"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert jobs.get(first["id"])["status"] == "blocked"
        assert stopped == ["first"]
        assert jobs.get(second["id"])["status"] == "running"
    finally:
        jobs.stop("first")
        jobs.stop("second")


def test_project_stop_cancels_only_requested_remote_render(tmp_path, monkeypatch):
    from speedcut.core.state_manager import StateManager
    from speedcut.film import pipeline
    from speedcut.project import Project

    item = Project(tmp_path / "projects" / "sample")
    pipeline.initialize(item, pipeline.Brief(title="Sample", topic="Sample"))
    manager = StateManager(item)
    state = manager.load()
    state.status = "RUNNING"
    manager.save(state)
    cancelled = []
    monkeypatch.setattr(renderq, "enabled", lambda: True)
    monkeypatch.setattr(renderq, "cancel_project", lambda project: cancelled.append(project) or True)
    client = TestClient(create_app(tmp_path), base_url="http://localhost")
    assert client.post("/api/projects/sample/stop", json={}).status_code == 202
    assert cancelled == ["sample"]
    assert client.post("/api/projects/missing/stop", json={}).status_code == 404
    assert cancelled == ["sample"]
