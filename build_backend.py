"""Build real package files for uv sync, including for PEP 660 requests.

On macOS a directory under Documents can give .pth files the UF_HIDDEN
flag, which makes Python skip them. uv's source cache keys rebuild this
wheel when the checkout changes.
"""

from hatchling.build import build_sdist, build_wheel

build_editable = build_wheel
