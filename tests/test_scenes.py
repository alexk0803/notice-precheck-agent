"""장면 파일(tools/scenes/)을 캡처 도구가 읽을 수 있는지 본다. 화면을 띄우지 않는다."""

import pytest

from tools.shoot_flow import SCENE_DIR, load_scene, recorded_scenes

SCENES = sorted(p.stem for p in SCENE_DIR.glob("*.json"))


@pytest.mark.parametrize("name", SCENES)
def test_scene_uses_known_steps(name):
    scene = load_scene(name)
    assert scene["about"]
    assert scene["mode"] in ("recorded", "fake")


def test_default_run_leaves_out_fake_scenes():
    names = recorded_scenes()
    assert "ko-winter-sale" in names
    assert "llm-failure" not in names


def test_unknown_step_is_refused(tmp_path):
    path = tmp_path / "typo.json"
    path.write_text(
        '{"about": "x", "mode": "recorded", "steps": [["expcet", "차단"]]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expcet"):
        load_scene(str(path))
