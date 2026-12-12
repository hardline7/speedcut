#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/speedcut ] || [ ! -f dashboard/static/index.html ] || [ ! -f .local/setup-ok ]; then
    uv run --no-project --python 3.12 python scripts/setup.py
fi
exec .venv/bin/speedcut dash
