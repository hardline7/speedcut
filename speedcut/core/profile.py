"""Optional timings for CLI, checkpoints, QA, model loading and subprocesses."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import os
from pathlib import Path
from time import perf_counter

_active: ContextVar[list | None] = ContextVar("speedcut_profile", default=None)
_imported = perf_counter()


@contextmanager
def span(kind: str, name: str):
    entries = _active.get()
    if entries is None:
        yield
        return
    start = perf_counter()
    try:
        yield
    finally:
        entries.append({"kind": kind, "name": name, "start": start, "seconds": perf_counter() - start})


def measured(kind: str, name: str | None = None):
    def decorate(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            with span(kind, name or fn.__name__):
                return fn(*args, **kwargs)
        return wrapper
    return decorate


def command(main):
    @wraps(main)
    def wrapper(*args, **kwargs):
        target = os.environ.get("SPEEDCUT_PROFILE_OUTPUT")
        if not target:
            return main(*args, **kwargs)
        from speedcut.project import atomic_text, json_text

        started = perf_counter()
        rows = []
        token = _active.set(rows)
        code = 1
        try:
            code = main(*args, **kwargs)
            return code
        finally:
            _active.reset(token)
            result = {"internal_wall_seconds": perf_counter() - started,
                      "pre_main_seconds": started - _imported, "return_code": code,
                      "spans": [{**row, "start": round(row["start"] - started, 6),
                                 "seconds": round(row["seconds"], 6)} for row in rows]}
            atomic_text(Path(target), json_text(result))
    return wrapper
