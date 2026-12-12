"""Generate local test files. The selftest command does this automatically."""

from pathlib import Path

from speedcut.edit.fixture import generate

if __name__ == "__main__":
    generate(Path(__file__).resolve().parent)
