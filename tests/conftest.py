import pytest


@pytest.fixture(autouse=True)
def _no_real_music_model(tmp_path_factory, monkeypatch):
    """테스트가 이 PC의 실제 ACE-Step 모델(수 GB)을 올리지 않게 합니다."""
    monkeypatch.setenv("SPEEDCUT_ACESTEP_DIR", str(tmp_path_factory.mktemp("no-acestep")))


@pytest.fixture
def illustrated_scene():
    import json

    return json.dumps({"sky": ["#555555", "#eeeeee"], "layers": [
        {"keys": [[0, 0, 0, 1, 0]], "shapes": [["box", "#332211", 0, 400, 1000, 150]]},
        {"keys": [[0, 100, 230, 1, 0], [1, 780, 230, 1, 0]],
         "shapes": [["box", "#ffffff", -220, -124, 440, 250],
                    *[["box", "#224466", i*44-210, -80, 34, 80] for i in range(10)]]},
        {"keys": [[0, 440, 390, 1, 0], [1, 180, 390, 1, 80]],
         "shapes": [["oval", "#ffcc66", 0, 0, 56, 56], ["line", "#ffffff", 7, 0, 0, 40, 20],
                    ["poly", "#221111", 0, 0, -40, -10, -25, -27]]}]})
