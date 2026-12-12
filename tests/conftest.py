import pytest


@pytest.fixture(autouse=True)
def _no_real_music_model(tmp_path_factory, monkeypatch):
    """테스트가 이 PC의 실제 ACE-Step 모델(수 GB)을 올리지 않게 합니다."""
    monkeypatch.setenv("SPEEDCUT_ACESTEP_DIR", str(tmp_path_factory.mktemp("no-acestep")))
