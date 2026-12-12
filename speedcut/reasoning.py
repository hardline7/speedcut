"""Keep the selected reasoning effort local to one production run."""
from contextlib import contextmanager
from contextvars import ContextVar

_COMMON = ("auto", "low", "medium", "high", "xhigh", "max")
LEVELS = {"claude": _COMMON, "codex": (*_COMMON, "ultra")}
_selection = ContextVar("production_effort", default=(None, None))


def current(agent):
    selected, value = _selection.get()
    return value if agent == selected else None


@contextmanager
def use(agent, value):
    if value in (None, "auto"):
        value = None
    elif value not in LEVELS.get(agent, ()):
        raise ValueError("이 작업 모델에서 사용할 수 없는 추론 모드입니다.")
    token = _selection.set((agent, value))
    try:
        yield
    finally:
        _selection.reset(token)
