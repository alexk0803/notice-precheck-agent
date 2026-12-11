"""모든 시험에 걸리는 안전장치."""

import pytest

from agent.budget import CALLS_ENV, SECONDS_ENV, TOKENS_ENV


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch, tmp_path):
    """기본 공급자가 claude라서, 가짜를 끼우지 않은 시험이 실제 claude를 띄우지 않게 없는 실행 파일을 가리킨다.

    부르면 연결 실패(확인 불가)로 끝나고 돈이나 한도를 쓰지 않는다. 가짜 claude를 쓰는 시험은 CLAUDE_CLI를 다시 정한다.
    """
    monkeypatch.setenv("CLAUDE_CLI", str(tmp_path / "no-real-claude-in-tests"))


@pytest.fixture(autouse=True)
def no_comparison_file(monkeypatch, tmp_path):
    """화면 시험이 저장소의 비교표 수치 파일(eval/results/comparison.json)을 읽지 않게 없는 파일을 가리킨다.

    12/12에 그 파일이 커밋돼도 '미측정' 시험이 그대로 돈다. 수치를 읽는 시험은 COMPARISON_FILE을 다시 정한다.
    """
    monkeypatch.setenv("COMPARISON_FILE", str(tmp_path / "no-comparison.json"))


@pytest.fixture(autouse=True)
def review_log_dir(monkeypatch, tmp_path):
    """화면 시험이 저장소의 검수 기록 폴더(review-log/)에 쓰지 않게 시험마다 빈 폴더를 가리킨다.

    기록을 읽는 시험은 이 픽스처를 받아 그 폴더를 연다.
    """
    folder = tmp_path / "review-log"
    monkeypatch.setenv("REVIEW_LOG_DIR", str(folder))
    return folder


@pytest.fixture(autouse=True)
def default_bundle_limits(monkeypatch):
    """개발자 셸이나 .env에서 들어온 묶음 상한(LLM_BUNDLE_*)을 지운다. 시험은 기본 상한(구현 계획서 2.3)에서 돌고,
    상한을 바꾸는 시험은 스스로 다시 정한다."""
    for name in (CALLS_ENV, SECONDS_ENV, *TOKENS_ENV.values()):
        monkeypatch.delenv(name, raising=False)
