"""배포 앱이 바뀐 agent·app 모듈과 샘플 묶음을 Reboot 없이 다시 읽는지 본다."""

import json
from types import SimpleNamespace

import pytest

from app import fresh


@pytest.fixture(autouse=True)
def first_run(monkeypatch):
    """시험마다 앱을 처음 띄운 것처럼 지난 실행의 기록을 비운다."""
    monkeypatch.setattr(fresh, "_seen", {})


def loaded() -> dict:
    """앱이 불러 둔 모듈 몇 개. agent·app 아래 둘, 이 모듈, 표준 라이브러리, 이름 공간 패키지."""
    return {
        "agent.check": SimpleNamespace(__file__=str(fresh.ROOT / "agent" / "check.py")),
        "app.view": SimpleNamespace(__file__=str(fresh.ROOT / "app" / "view.py")),
        "app.fresh": fresh,
        "json": json,
        "app": SimpleNamespace(__file__=None),
    }


def test_first_run_only_remembers_files():
    modules = loaded()
    assert fresh.forget_changed(modules, {"app/view.py": 1.0}) is False
    assert set(modules) == set(loaded())


def test_unchanged_files_keep_modules():
    modules = loaded()
    fresh.forget_changed(modules, {"app/view.py": 1.0})
    assert fresh.forget_changed(modules, {"app/view.py": 1.0}) is False
    assert set(modules) == set(loaded())


@pytest.mark.parametrize(
    "after",
    [
        {"app/view.py": 2.0, "goldset/dev/a.json": 1.0},
        {"app/view.py": 1.0, "goldset/dev/a.json": 1.0, "goldset/dev/b.json": 1.0},
        {"app/view.py": 1.0},
    ],
    ids=["edited", "added", "removed"],
)
def test_changed_files_drop_every_agent_and_app_module(after):
    """하나만 바뀌어도 agent·app 모듈을 모두 버려서 새 것과 옛 것이 섞이지 않는다."""
    modules = loaded()
    fresh.forget_changed(modules, {"app/view.py": 1.0, "goldset/dev/a.json": 1.0})
    assert fresh.forget_changed(modules, after) is True
    # 시각을 들고 있는 이 모듈, 표준 라이브러리, 파일 없는 이름 공간 패키지는 남는다
    assert set(modules) == {"app.fresh", "json", "app"}


def test_watched_files_cover_code_and_sample_bundles():
    files = fresh.watched_files()
    assert str(fresh.ROOT / "app" / "view.py") in files
    assert str(fresh.ROOT / "agent" / "check.py") in files
    assert str(fresh.SAMPLE_DIR / "dev-sale-popeye.json") in files
    # 저장된 응답은 검수할 때마다 파일에서 읽으므로 보지 않는다
    assert not [f for f in files if "responses" in f]
