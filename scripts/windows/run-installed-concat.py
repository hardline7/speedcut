"""Load the bundle selected by the local Windows installer."""

from pathlib import Path
import re
import runpy
import sys


root = Path(__file__).resolve().parent
release = (root / "active-bundle.txt").read_text(encoding="ascii").strip()
if not re.fullmatch(r"[a-f0-9]{16}", release):
    raise SystemExit("The installed Concat worker bundle is invalid.")
bundle = root / release
sys.path.insert(0, str(bundle))
runpy.run_path(str(bundle / "run_concat.py"), run_name="__main__")
