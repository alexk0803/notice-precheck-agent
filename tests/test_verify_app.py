"""검증 스킬의 앱 다루기 스크립트(.claude/skills/verify-precheck/scripts/app.py)를 본다.
앱을 띄우지 않는다. 장면 고르기, 환경 변수 받기, CLI 증거 남기기만 본다."""

import importlib.util
from pathlib import Path

import pytest

from tools.shoot_flow import recorded_scenes

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / ".claude"
    / "skills"
    / "verify-precheck"
    / "scripts"
    / "app.py"
)


@pytest.fixture(scope="module")
def app():
    spec = importlib.util.spec_from_file_location("verify_app", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def state(mode="recorded", env=None):
    return {"mode": mode, "env": env or {}, "port": 8610, "url": "http://app"}


def test_env_pairs_reads_name_and_value(app):
    assert app.env_pairs(["LLM_BUNDLE_CALLS=1", "COMPARISON_FILE=a=b.json"]) == {
        "LLM_BUNDLE_CALLS": "1",
        "COMPARISON_FILE": "a=b.json",
    }


@pytest.mark.parametrize("pair", ["LLM_BUNDLE_CALLS", "=1"])
def test_env_pairs_refuses_pair_without_name_or_equals(app, pair):
    with pytest.raises(SystemExit, match="이름=값"):
        app.env_pairs([pair])


def test_mismatched_names_scenes_of_another_app(app):
    found = app.mismatched(
        state(env={"LLM_BUNDLE_CALLS": "0"}),
        ["bad-bundle-limit", "bundle-call-limit", "llm-failure", "ko-winter-sale"],
    )
    assert found == [
        "bundle-call-limit: launch --env LLM_BUNDLE_CALLS=1로 띄운 앱에서 돈다",
        "llm-failure: mode fake인 앱에서 돈다(이 앱은 recorded)",
        "ko-winter-sale: launch에 --env를 주지 않은 앱에서 돈다",
    ]


def test_plain_recorded_app_runs_the_default_recorded_scenes(app):
    assert app.scenes_for(state()) == recorded_scenes()


def test_fake_app_runs_only_fake_scenes(app):
    names = app.scenes_for(state(mode="fake"))
    assert "llm-failure" in names and "live-limit" in names
    assert "ko-winter-sale" not in names and "first-screen" not in names


def test_env_app_runs_only_scenes_with_that_env(app):
    assert app.scenes_for(state(env={"LLM_BUNDLE_CALLS": "0"})) == ["bad-bundle-limit"]


def test_drive_without_scene_names_runs_only_the_scenes_of_that_app(
    app, monkeypatch, tmp_path
):
    """장면 이름 없이 drive하면 그 앱의 mode와 env에 맞는 장면만 하네스에 넘긴다.
    env 앱에서 recorded 장면을 모두 돌리면 검수 장면이 헛돈다."""
    given = state(env={"LLM_BUNDLE_CALLS": "1"}) | {"evidence": str(tmp_path)}
    monkeypatch.setattr(app, "read_state", lambda port: given)
    monkeypatch.setattr(app, "problems", lambda s: [])
    shot = []
    monkeypatch.setattr(app, "shoot", lambda s, scenes, out: shot.append(scenes) or 0)
    assert app.main(["drive", "--port", "8610"]) == 0
    assert shot == [["bundle-call-limit"]]


def test_drive_refuses_when_no_scene_fits_the_app(app, monkeypatch, tmp_path, capsys):
    given = state(env={"LLM_BUNDLE_CALLS": "7"}) | {"evidence": str(tmp_path)}
    monkeypatch.setattr(app, "read_state", lambda port: given)
    monkeypatch.setattr(app, "problems", lambda s: [])
    monkeypatch.setattr(app, "shoot", lambda *a: pytest.fail("돌리면 안 된다"))
    assert app.main(["drive", "--port", "8610"]) == 1
    assert "이 앱에 맞는 장면이 없다" in capsys.readouterr().out


def test_cli_with_missing_bundle_leaves_log_but_no_report(app, tmp_path):
    """없는 묶음이면 종료 코드 2다. 빈 리포트 파일(<묶음>.json)을 남기지 않는다."""
    out = tmp_path / "cli"
    code = app.main(
        ["cli", str(tmp_path / "no-bundle.json"), "--out", str(out), "--mode", "fake"]
    )
    assert code == 2
    assert not (out / "no-bundle.json").exists()
    assert "종료 코드: 2" in (out / "no-bundle.log").read_text(encoding="utf-8")
