from fastapi import FastAPI
from fastapi.testclient import TestClient

from dashboard import notes


def test_notes_keep_rich_text_private_and_reject_an_older_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(notes, "_owner", lambda request: int(request.headers["test-owner"]))
    app = FastAPI()
    notes.install(app, tmp_path)
    author = TestClient(app, headers={"test-owner": "11"})
    other = TestClient(app, headers={"test-owner": "12"})
    html = '<table style="width:240px"><tr><td><b>첫 아이디어</b></td></tr></table>'

    created = author.post("/api/notes", json={"title": "쇼츠 아이디어", "html": html})
    assert created.status_code == 201
    note = created.json()
    path = f"/api/notes/{note['id']}"
    assert author.get(path).json()["html"] == html
    assert "html" not in author.get("/api/notes").json()["notes"][0]
    assert other.get("/api/notes").json() == {"notes": []}
    assert other.get(path).status_code == 404
    assert other.put(path, json={"title": "다른 계정", "revision": 1}).status_code == 404

    assert author.put(path, json={"title": "편집한 메모", "html": html, "revision": 1}).json()["revision"] == 2
    assert author.put(path, json={"title": "예전 사본", "revision": 1}).status_code == 409
    assert author.get(path).json()["html"] == html
    assert author.get(path).json()["title"] == "편집한 메모"
    editor = author.get("/notes/editor")
    assert "sandbox allow-same-origin" in editor.headers["Content-Security-Policy"]
    assert "allow-scripts" not in editor.headers["Content-Security-Policy"]
