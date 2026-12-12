"""Track engine CLI subprocesses without holding HTTP requests open."""

from collections import deque
from contextvars import copy_context
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from fastapi import HTTPException

from dashboard import data
from speedcut.ai_pc import ACTOR
from speedcut.project import ENGINE, atomic_text


class Jobs:
    def __init__(self, home: Path, on_finish=None, on_stop=None):
        self.home = home
        self.on_finish = on_finish  # (project, command, exit_code): 작업이 끝난 뒤 이어서 할 일
        self.on_stop = on_stop
        self.rows = {}
        self.active = set()
        self.processes = {}
        self.stopping = set()
        self.exclusive = None
        self.lock = Lock()
        self.film_batch_id = None
        self.film_shutdown = Event()

    def start(self, project: str, command: list[str], *, uploads: list[Path] | None = None, exclusive: bool = False) -> dict:
        job = self._register(project, exclusive)
        Thread(target=copy_context().run, args=(self._run, job["id"], project, command, uploads or []), daemon=True).start()
        return job

    def _register(self, project: str, exclusive: bool = False) -> dict:
        with self.lock:
            return self._register_locked(project, exclusive)

    def _register_locked(self, project: str, exclusive: bool = False) -> dict:
        if self.exclusive or (exclusive and self.active):
            raise HTTPException(409, "다른 편집 또는 엔진 유지보수가 끝난 뒤 실행해 주세요.")
        if project in self.active:
            raise HTTPException(409, "이 프로젝트에서 이미 작업 중입니다.")
        id_ = uuid4().hex
        self.rows[id_] = {"id": id_, "project": project, "status": "running",
                          "exit_code": None, "log": deque(maxlen=50)}
        self.active.add(project)
        if exclusive:
            self.exclusive = id_
        return {"id": id_, "project": project, "status": "running"}

    def _queued_films(self) -> list:
        queued = []
        for marker in (self.home / "projects").glob(f"*/work/{data.FILM_QUEUE_MARKER}"):
            try:
                item = data.project_at(self.home, marker.parents[1].name)
                if data.inside_file(item.root, marker) is None:
                    continue
                order, _, owner = marker.read_text(encoding="utf-8").partition("\n")
                order = int(order)
                if data.load_state(item).status in ("DONE", "BLOCKED", "WAITING_HUMAN_REVIEW"):
                    marker.unlink(missing_ok=True)
                    continue
            except (HTTPException, OSError, ValueError):
                continue
            queued.append((order, item.root.name, item, owner.strip()))
        return [(item, owner) for _, _, item, owner in sorted(queued)]

    def _film_running(self) -> bool:
        for folder in (self.home / "projects").glob("*/work/.render.lock"):
            try:
                item = data.project_at(self.home, folder.parents[1].name)
                if data.is_running(item) and data.load_state(item).mode == "film":
                    return True
            except HTTPException:
                continue
        return False

    def start_film_batch(self, projects: list[str]) -> dict:
        with self.lock:
            order = time.time_ns()
            for offset, project in enumerate(projects):
                item = data.project_at(self.home, project)
                atomic_text(item.work / data.FILM_QUEUE_MARKER, f"{order + offset}\n{ACTOR.get()}")
            if not self.film_batch_id:
                id_ = uuid4().hex
                self.film_batch_id = id_
                self.rows[id_] = {"id": id_, "project": "ideas-batch", "status": "running",
                                  "exit_code": None, "log": deque(maxlen=50)}
                Thread(target=self._film_batch, args=(id_,), daemon=True).start()
            return {"id": self.film_batch_id, "project": "ideas-batch", "status": "queued"}

    def recover_film_batch(self) -> None:
        self.film_shutdown.clear()
        if self._queued_films():
            self.start_film_batch([])

    def _film_batch(self, batch_id: str) -> None:
        try:
            while not self.film_shutdown.is_set():
                with self.lock:
                    pending = self._queued_films()
                    if not pending:
                        self.film_batch_id = None
                        return
                    item, owner = pending[0]
                    project = item.root.name
                    child = (None if self.exclusive or project in self.active or self._film_running()
                             else self._register_locked(project))
                if child is None:
                    self.film_shutdown.wait(1)
                    continue
                actor = ACTOR.set(owner)
                try:
                    self._run(child["id"], project, ["film", "run", str(item.root)], [])
                finally:
                    ACTOR.reset(actor)
                with self.lock:
                    (item.work / data.FILM_QUEUE_MARKER).unlink(missing_ok=True)
        finally:
            with self.lock:
                self.rows[batch_id].update(status="done", exit_code=0)
                if self.film_batch_id == batch_id:
                    self.film_batch_id = None
            self._prune()

    def get(self, id_: str) -> dict:
        with self.lock:
            if id_ not in self.rows:
                raise HTTPException(404, "작업을 찾을 수 없습니다.")
            row = self.rows[id_]
            return {**row, "log": list(row["log"])}

    def stop(self, project: str) -> bool:
        with self.lock:
            if project not in self.active:
                return False
            process = self.processes.get(project)
            if process and process.poll() is not None:
                return False
            if process:
                self._terminate(process)
            self.stopping.add(project)
            return True

    @staticmethod
    def _terminate(process):
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            else:
                os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, subprocess.CalledProcessError):
            if process.poll() is None:
                raise

    def _run(self, id_: str, project: str, command: list[str], uploads: list[Path]) -> None:
        code = 2
        try:
            with subprocess.Popen(
                [sys.executable, "-u", "-m", "speedcut.cli", *command],
                cwd=ENGINE, env={**os.environ, "SPEEDCUT_HOME": str(self.home), "SPEEDCUT_AI_USER": ACTOR.get()},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
            ) as process:
                with self.lock:
                    self.processes[project] = process
                    if project in self.stopping:
                        self._terminate(process)
                assert process.stdout is not None
                for line in process.stdout:
                    with self.lock:
                        self.rows[id_]["log"].append(line.rstrip())
                code = process.wait()
        except OSError as exc:
            with self.lock:
                self.rows[id_]["log"].append(str(exc))
        finally:
            if code == 0:
                for entry in uploads:
                    try:
                        entry.unlink()
                        entry.parent.rmdir()
                    except OSError:
                        pass
            with self.lock:
                row = self.rows[id_]
                self.processes.pop(project, None)
                stopped = project in self.stopping
                if stopped:
                    self.stopping.remove(project)
                    row["log"].append("사용자가 작업을 중단했습니다.")
                    code = code or 2
                    if self.on_stop:
                        try:
                            self.on_stop(project)
                        except Exception as exc:
                            row["log"].append(str(exc))
                row["exit_code"] = code
                row["status"] = "done" if code == 0 else "blocked"
                self.active.discard(project)
                if self.exclusive == id_:
                    self.exclusive = None
            self._prune()
            if self.on_finish:
                try:
                    self.on_finish(project, command, code)
                except Exception as exc:  # 후속 작업 실패가 끝난 작업의 결과를 바꾸지 않게 합니다.
                    with self.lock:
                        self.rows[id_]["log"].append(f"후속 작업을 시작하지 못했습니다. {exc}")

    def _prune(self) -> None:
        with self.lock:
            completed = [key for key, row in self.rows.items() if row["status"] != "running"]
            for key in completed[:-120]:
                del self.rows[key]
