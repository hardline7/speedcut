"""Latest-save outbox. Only the worker assigned to the source version can receive it."""
import json
from time import monotonic
from threading import Lock

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse

from dashboard import data
from speedcut.film import concat_sync
from speedcut.project import atomic_text, data_hash, json_text


class Delivery:
    def __init__(self, home, project):
        self.outbox = home / "cache" / "concat-outbox"
        self.project = project
        self.lock = Lock()
        self.seen = {}
        self.attempts = {}

    def enqueue(self, worker, id, version, editor, revision):
        ticket = data_hash([id, version, editor])
        folder = self.outbox / data_hash(worker)
        with self.lock:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_text(folder / ticket, json_text({"kind": "concat-sync", "project": id, "version": version,
                                                     "revision": revision, "ticket": ticket, "editor": editor}))
            self.attempts.pop(ticket, None)

    def supported(self, worker):
        return self.seen.get(worker, 0) > monotonic() - 120

    def lookup(self, worker, ticket):
        marker = self.outbox / data_hash(worker) / ticket
        if not concat_sync.KEY.fullmatch(ticket) or not marker.is_file():
            raise HTTPException(404)
        job = json.loads(marker.read_text())
        item = self.project(job["project"])
        root = concat_sync.folder(item, job["version"], job.pop("editor"))
        meta = data.inside_file(item.root, root.parents[1] / "version.json")
        if not meta or json.loads(meta.read_text())["worker"] != worker:
            raise HTTPException(404)
        return marker, job, root

    def next(self, worker):
        with self.lock:
            self.seen[worker] = monotonic()
            for file in (self.outbox / data_hash(worker)).glob("?" * 64):
                if self.attempts.get(file.name, 0) > monotonic():
                    continue
                self.attempts[file.name] = monotonic() + 60
                try:
                    _, job, _ = self.lookup(worker, file.name)
                    return job
                except HTTPException:
                    continue
        return None

    def install(self, app):
        route = "/api/worker/concat-sync/{ticket}/{revision}"

        @app.get(route + "/{asset}")
        def download(ticket: str, revision: str, asset: str, request: Request):
            with self.lock:
                _, job, root = self.lookup(request.state.worker, ticket)
                if job["revision"] != revision or asset not in {"edit.zip", "project.concat"}:
                    raise HTTPException(404)
                path = root.parents[1] / asset if asset == "edit.zip" else root / (revision + ".json")
                return FileResponse(path, headers={"Cache-Control": "no-store"})

        @app.post(route)
        def received(ticket: str, revision: str, request: Request):
            with self.lock:
                marker, job, root = self.lookup(request.state.worker, ticket)
                if job["revision"] == revision:
                    atomic_text(root / "received", revision)
                    marker.unlink()
                    self.attempts.pop(ticket, None)
            return Response(status_code=204)
