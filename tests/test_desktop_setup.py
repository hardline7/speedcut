from hashlib import sha256
from io import BytesIO
import sys

import pytest

from scripts import desktop_apps


def test_only_launch_verified_download_and_reuse_cache(monkeypatch, tmp_path):
    content = b"sample installer"
    asset = ("setup.exe", sha256(content).hexdigest())
    monkeypatch.setitem(desktop_apps.RELEASES, "voice", ("test/App", "1", {"test": asset}))
    monkeypatch.setattr(desktop_apps, "target", lambda: "test")
    monkeypatch.setattr(desktop_apps, "present", lambda _: False)
    monkeypatch.setattr(desktop_apps, "CACHE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["desktop_apps.py", "voice"])
    launches = []
    monkeypatch.setattr(desktop_apps, "open_installer", launches.append)
    monkeypatch.setattr(desktop_apps, "urlopen", lambda *a, **kw: BytesIO(b"corrupted"))
    assert desktop_apps.main() == 1
    assert not launches and not list(tmp_path.iterdir())
    monkeypatch.setattr(desktop_apps, "urlopen", lambda *a, **kw: BytesIO(content))
    assert desktop_apps.main() == 0
    assert len(launches) == 1 and launches[0].read_bytes() == content
    monkeypatch.setattr(desktop_apps, "urlopen", lambda *a, **kw: pytest.fail("unexpected network request"))
    assert desktop_apps.main() == 0
    assert launches[1] == launches[0]


def test_keep_existing_install_and_reject_unknown_platform(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["desktop_apps.py", "concat", "voice"])
    monkeypatch.setattr(desktop_apps, "present", lambda _: True)
    monkeypatch.setattr(desktop_apps, "urlopen", lambda *a, **kw: pytest.fail("unexpected network request"))
    assert desktop_apps.main() == 0
    with pytest.raises(ValueError):
        desktop_apps.download("concat", "unsupported")


def test_connector_origin_pins_this_installation(monkeypatch):
    from scripts.setup import connector_origin

    monkeypatch.delenv("SPEEDCUT_PUBLIC_URL", raising=False)
    assert connector_origin() == "http://127.0.0.1:8430"
    monkeypatch.setenv("SPEEDCUT_PUBLIC_URL", "https://Studio.example:443/")
    assert connector_origin() == "https://studio.example"
    monkeypatch.setenv("SPEEDCUT_PUBLIC_URL", "http://localhost:8137")
    assert connector_origin() == "http://127.0.0.1:8137"
    for bad in ("http://studio.example", "https://u:p@studio.example", "https://example.org/extra",
                "https://server:70000", "https://example.org?q=a", "https://example.org -X name=other"):
        monkeypatch.setenv("SPEEDCUT_PUBLIC_URL", bad)
        with pytest.raises(SystemExit):
            connector_origin()
