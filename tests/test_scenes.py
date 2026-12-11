"""장면 파일(tools/scenes/)을 캡처 도구가 읽을 수 있는지, 장면이 화면의 오류 상자를
실패로 잡는지 본다. 화면을 띄우지 않는다."""

import asyncio
import re

import pytest

from agent import check_bundle, load_bundle
from agent.llm import LlmClient
from tools.shoot_flow import (
    ERROR_BOX,
    SCENE_DIR,
    ErrorBox,
    load_scene,
    recorded_scenes,
    run_scene,
)

SCENES = sorted(p.stem for p in SCENE_DIR.glob("*.json"))


@pytest.mark.parametrize("name", SCENES)
def test_scene_uses_known_steps(name):
    scene = load_scene(name)
    assert scene["about"]
    assert scene["mode"] in ("recorded", "fake")
    # env는 앱을 띄울 때 줄 환경 변수다(app.py launch --env). 파일을 가리키면 그 파일이 있어야 한다
    for key, value in scene.get("env", {}).items():
        assert isinstance(key, str) and isinstance(value, str)
        if key == "COMPARISON_FILE":
            assert (SCENE_DIR.parent.parent / value).exists()


def test_default_run_leaves_out_fake_scenes():
    names = recorded_scenes()
    assert "ko-winter-sale" in names
    assert "llm-failure" not in names


def test_default_run_leaves_out_scenes_that_need_their_own_launch():
    """env가 있는 장면은 그 환경 변수로 띄운 앱에서만 돈다. 보통 앱에서 모두 돌릴 때 빠진다."""
    names = recorded_scenes()
    assert "bad-bundle-limit" not in names
    assert "bundle-call-limit" not in names
    assert "comparison-filled" not in names


def test_unknown_step_is_refused(tmp_path):
    path = tmp_path / "typo.json"
    path.write_text(
        '{"about": "x", "mode": "recorded", "steps": [["expcet", "차단"]]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expcet"):
        load_scene(str(path))


class FakePage:
    """Chrome 대신 쓴다. 오류 상자를 물으면 error를, 다른 물음에는 빈 글자를 돌려준다."""

    def __init__(self, error=None):
        self.error = error

    async def send(self, method, **params):
        return {"data": ""}

    async def wait_for(self, expression, what):
        pass

    async def js(self, expression):
        return self.error if expression == ERROR_BOX else ""


def run_one_expect(page, tmp_path):
    path = tmp_path / "scene.json"
    path.write_text(
        '{"about": "x", "mode": "recorded", "steps": [["expect", "차단"]]}',
        encoding="utf-8",
    )
    asyncio.run(run_scene(page, "http://app", str(path), tmp_path))


def test_error_box_fails_the_scene_even_when_expected_text_is_there(tmp_path):
    page = FakePage("streamlit.errors.StreamlitDuplicateElementKey: key='1:reason'\n…")
    with pytest.raises(ErrorBox, match="expect 뒤 .*StreamlitDuplicateElementKey"):
        run_one_expect(page, tmp_path)
    assert (tmp_path / "scene-error.png").exists()


def test_scene_without_error_box_passes(tmp_path):
    run_one_expect(FakePage(), tmp_path)


# 장면이 접힌 일치 칸을 이름표로 누른다. 검사가 일치를 더하면 이름표가 바뀌어 장면이 깨진다
MATCH_LABEL = re.compile(r"일치 \d+건")
# 이 동작만 있으면 화면의 묶음은 고른 샘플 그대로다
UNCHANGED_STEPS = {"pick", "check", "expect", "shoot"}


def match_clicks():
    for name in SCENES:
        scene = load_scene(name)
        if scene["mode"] != "recorded":
            continue
        picked = None
        for action, *args in scene["steps"]:
            if action == "pick":
                picked = args[0]
            elif action == "click_text" and MATCH_LABEL.fullmatch(args[0]):
                yield pytest.param(picked, args[0], id=name)
                break
            elif action not in UNCHANGED_STEPS:
                break


@pytest.mark.parametrize(("sample", "label"), list(match_clicks()))
def test_match_label_in_scene_is_the_current_count(sample, label):
    """장면이 누르는 '일치 N건'이 저장된 응답으로 검수한 일치 수와 같다(app/streamlit_app.py)."""
    dev = SCENE_DIR.parent.parent / "goldset" / "dev"
    report = check_bundle(
        load_bundle(dev / f"{sample}.json"), LlmClient("recorded", dev / "responses")
    )
    matches = sum(f.status == "match" for f in report.findings)
    assert label == f"일치 {matches}건"
