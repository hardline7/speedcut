import base64
import os

import pytest

from speedcut import vault
from speedcut.project import ProjectError


def test_sealed_secret_opens_only_with_same_key_and_name():
    key = os.urandom(32)
    nonce, box = vault.seal(key, "telegram_token", "123:abc")
    assert b"123:abc" not in box
    assert vault.unseal(key, "telegram_token", nonce, box) == "123:abc"
    with pytest.raises(ProjectError):
        vault.unseal(key, "ELEVENLABS_API_KEY", nonce, box)      # 다른 이름 행으로 옮겨 붙이면 풀리지 않습니다
    with pytest.raises(ProjectError):
        vault.unseal(os.urandom(32), "telegram_token", nonce, box)


def test_master_key_formats():
    key = os.urandom(32)
    assert vault.parse_key(base64.b64encode(key) + b"\n") == key
    assert vault.parse_key(key.hex().encode()) == key
    assert vault.parse_key(key) == key
    with pytest.raises(ProjectError):
        vault.parse_key(b"short")


def test_vault_is_off_without_database(monkeypatch):
    monkeypatch.delenv("SPEEDCUT_DATABASE_URL", raising=False)
    assert not vault.enabled() and vault.get("telegram_token") is None
