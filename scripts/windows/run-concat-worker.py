"""Start the Concat connection from an interactive Windows scheduled task."""

from pathlib import Path
import re
import sys

from speedcut.film import worker
from speedcut.project import ProjectError, speedcut_home

release = Path(__file__).resolve().parent


def bundle_replaced() -> bool:
    """Finish the current job before handing over to a newly installed worker."""
    try:
        active = (release.parent / "active-bundle.txt").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return False
    return (release.name != active and re.fullmatch(r"[a-f0-9]{16}", active) is not None
            and (release.parent / active / "run_concat.py").is_file())


if sys.stdout is None or sys.stderr is None:
    folder = speedcut_home()
    folder.mkdir(parents=True, exist_ok=True)
    log = (folder / "concat-worker.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log

try:
    worker.run(concat_only=True, concat_mode="window", should_stop=bundle_replaced)
except ProjectError as exc:
    print(str(exc), file=sys.stderr, flush=True)
    raise SystemExit(1) from None
