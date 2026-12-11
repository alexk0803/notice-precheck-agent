"""화면 예외 처리(W35): 호출 실패·시간 초과, 한도 초과, 확인 불가, 문구 길이 초과.

LLM_MODE=fake로 네 경우를 돌리고, 데모가 쓸 recorded_or_live는 가짜 Groq(FakeGroq)를, 백업(LLM_PROVIDER=claude)은
가짜 Claude(FakeClaude)를 끼워 돌린다.
어느 시험도 네트워크로 나가지 않는다.
"""

import pytest
from streamlit.testing.v1 import AppTest
from stub_llm import (
    claim,
    claude_answer,
    groq_body,
    install_fake_claude,
    install_fake_groq,
)
from test_app import badges, captions, check, open_sample

from agent.llm import LIMIT_MESSAGE
from app.limits import MAX_WORDING_CHARS, SESSION_LIVE_CALLS

POPEYE_NOTICE = "「あなただけのセール」で「わんわんポップアイ」が30%OFF！"
CLAIM_35 = claim("あなただけのセール", "わんわんポップアイ", 35, "35%OFF")


def reasons(at: AppTest) -> list[str]:
    return [t.value for t in at.text if t.value.startswith("이유: ")]


def cost_line(at: AppTest) -> str:
    return next(c for c in captions(at) if "검수 시간" in c)


def calls_left(at: AppTest) -> str:
    return next(c for c in captions(at) if "남은 실제 호출" in c).rpartition(": ")[2]


def set_notice(at: AppTest, text: str) -> AppTest:
    [notice] = [t for t in at.text_area if t.label == "공지"]
    return notice.set_value(text).run()


@pytest.fixture
def fake(monkeypatch):
    def use(failure: str):
        monkeypatch.setenv("LLM_MODE", "fake")
        monkeypatch.setenv("LLM_FAKE", failure)

    return use


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("error", "이유: 모델 호출 실패 (가짜 HTTP 503)"),
        ("timeout", "이유: 모델 응답 시간 초과 (50초 안에 답이 없음)"),
    ],
)
def test_call_failure_or_timeout_blocks_with_reason(fake, failure, reason):
    fake(failure)
    at = check(open_sample("dev-sale-popeye"))
    assert not at.exception and not at.success
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 0 · 경고 0 · 확인 불가 1"
    assert reasons(at) == [reason]


def test_session_limit_blocks_after_five_calls(fake):
    fake("error")
    at = open_sample("dev-sale-popeye")
    assert calls_left(at) == f"{SESSION_LIVE_CALLS}/{SESSION_LIVE_CALLS}번"
    for left in range(SESSION_LIVE_CALLS - 1, -1, -1):
        check(at)
        assert calls_left(at) == f"{left}/{SESSION_LIVE_CALLS}번"
        assert not at.warning

    check(at)
    [notice] = at.warning
    assert notice.value.startswith(LIMIT_MESSAGE)
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 0 · 경고 0 · 확인 불가 1"
    [reason] = reasons(at)
    assert reason.startswith(f"이유: {LIMIT_MESSAGE}")
    assert calls_left(at) == f"0/{SESSION_LIVE_CALLS}번"


@pytest.mark.parametrize(
    ("failure", "bundle_id", "reason"),
    [
        ("broken_json", "dev-sale-popeye", "이유: 모델 응답이 JSON이 아님"),
        (
            "error",
            "dev-mock-u01-no-year",
            "이유: 연도를 정할 수 없거나 달력에 없는 날짜라 요일을 계산할 수 없음",
        ),
    ],
    ids=["broken-json", "no-year"],
)
def test_unverifiable_card_says_what_is_missing(fake, failure, bundle_id, reason):
    fake(failure)
    at = check(open_sample(bundle_id))
    assert "[확인 불가]" in badges(at)
    assert reasons(at) and set(reasons(at)) == {reason}


def test_recorded_miss_says_no_saved_response(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "recorded")
    at = set_notice(open_sample("dev-sale-popeye"), POPEYE_NOTICE.replace("30", "35"))
    check(at)
    [reason] = reasons(at)
    assert "이 문구의 저장된 응답이 없음" in reason
    assert "실제로 부르지 않았음" in reason
    # recorded는 실제로 부르지 않으므로 남은 횟수도 보이지 않는다
    assert not [c for c in captions(at) if "남은 실제 호출" in c]


def test_too_long_wording_is_refused_before_check(fake):
    fake("error")
    at = open_sample("dev-sale-popeye")
    padding = "あ" * (MAX_WORDING_CHARS - len(POPEYE_NOTICE) + 1)
    set_notice(at, POPEYE_NOTICE + padding)
    check(at)
    [refusal] = at.error
    assert refusal.value.startswith("공지 문구가 2,001자예요. 2,000자를 넘는 문구는")
    assert "샘플을 고르고 검수를 누르면 여기에 리포트가 나와요." in captions(at)
    assert calls_left(at) == f"{SESSION_LIVE_CALLS}/{SESSION_LIVE_CALLS}번"

    set_notice(at, POPEYE_NOTICE + padding[1:])
    check(at)
    [verdict] = at.error
    assert verdict.value.startswith("차단")


def test_too_long_wording_clears_old_report(fake):
    fake("error")
    at = check(open_sample("dev-sale-popeye"))
    assert reasons(at)
    set_notice(at, "x" * (MAX_WORDING_CHARS + 1))
    check(at)
    assert reasons(at) == []
    [refusal] = at.error
    assert "2,001자" in refusal.value


@pytest.mark.parametrize("name", ["LLM_BUNDLE_SECONDS", "LLM_BUNDLE_TOKENS_GROQ"])
def test_bad_bundle_limit_shows_error_box_instead_of_crashing(monkeypatch, name):
    """Secrets에 묶음 상한(LLM_BUNDLE_*)을 잘못 넣어도 화면은 예외로 멈추지 않는다. 검수하지 않고 오류 상자로
    어느 값이 틀렸는지 알리고, 값을 고치면 다시 검수된다."""
    monkeypatch.setenv("LLM_MODE", "recorded")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    at = check(open_sample("dev-sale-popeye"))
    assert reasons(at)

    monkeypatch.setenv(name, "sixty")
    check(at)
    assert not at.exception
    [refusal] = at.error
    assert name in refusal.value and "sixty" in refusal.value
    assert reasons(at) == []

    monkeypatch.delenv(name)
    check(at)
    [verdict] = at.error
    assert verdict.value.startswith("차단")


@pytest.fixture
def demo(monkeypatch):
    """데모 방식(recorded_or_live)의 기본 공급자(groq) 자리에 가짜 Groq를 끼운다."""
    monkeypatch.setenv("LLM_MODE", "recorded_or_live")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)

    def use(*steps):
        return install_fake_groq(monkeypatch, *steps)

    return use


def test_demo_replays_sample_and_calls_live_for_new_wording(demo):
    groq = demo((200, {}, groq_body([CLAIM_35])))
    at = check(open_sample("dev-sale-popeye"))
    assert (
        "샘플 데이터 · 저장된 응답, 없으면 실제 호출 · openai/gpt-oss-120b"
        in captions(at)
    )
    assert reasons(at) == ["이유: 공지는 30%, 설정은 10%"]
    assert groq.requests == []
    assert calls_left(at) == f"{SESSION_LIVE_CALLS}/{SESSION_LIVE_CALLS}번"
    assert cost_line(at).startswith("저장된 응답 재생 · ")

    check(set_notice(at, POPEYE_NOTICE.replace("30", "35")))
    assert reasons(at) == ["이유: 공지는 35%, 설정은 10%"]
    assert len(groq.requests) == 1
    assert calls_left(at) == f"{SESSION_LIVE_CALLS - 1}/{SESSION_LIVE_CALLS}번"
    # 실제로 부른 검수는 재생 표시 없이 실제 호출 수를 적는다
    assert cost_line(at).startswith("검수 시간 ")
    assert "LLM 호출 1회(실제 호출 1회)" in cost_line(at)


def test_demo_limit_blocks_new_wording_but_samples_keep_working(demo):
    groq = demo((200, {}, groq_body([CLAIM_35])))
    at = set_notice(open_sample("dev-sale-popeye"), POPEYE_NOTICE.replace("30", "35"))
    for _ in range(SESSION_LIVE_CALLS):
        check(at)
    assert len(groq.requests) == SESSION_LIVE_CALLS and not at.warning

    check(at)
    [notice] = at.warning
    assert notice.value.startswith(LIMIT_MESSAGE)
    [reason] = reasons(at)
    assert reason.startswith(f"이유: {LIMIT_MESSAGE}")
    assert len(groq.requests) == SESSION_LIVE_CALLS

    check(set_notice(at, POPEYE_NOTICE))
    assert not at.warning
    assert reasons(at) == ["이유: 공지는 30%, 설정은 10%"]
    assert len(groq.requests) == SESSION_LIVE_CALLS


def test_demo_on_groq_shows_daily_limit(demo):
    groq = demo((429, {"retry-after": "3600"}, None))
    at = check(
        set_notice(open_sample("dev-sale-popeye"), POPEYE_NOTICE.replace("30", "35"))
    )
    [notice] = at.warning
    assert notice.value.startswith(LIMIT_MESSAGE)
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 0 · 경고 0 · 확인 불가 1"
    [reason] = reasons(at)
    assert (
        reason
        == f"이유: {LIMIT_MESSAGE} (Groq 하루 한도, HTTP 429, 3600초 뒤 다시 열림)"
    )
    assert len(groq.requests) == 1


def test_demo_backup_on_claude_replays_sonnet_and_calls_claude(monkeypatch):
    """LLM_PROVIDER=claude면 데모가 claude -p 백업으로 돈다. 샘플은 Sonnet 응답을 재생하고 새 문구만 claude를 부른다."""
    monkeypatch.setenv("LLM_MODE", "recorded_or_live")
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    claude = install_fake_claude(monkeypatch, claude_answer([CLAIM_35]))
    at = check(open_sample("dev-sale-popeye"))
    assert (
        "샘플 데이터 · 저장된 응답, 없으면 실제 호출 · claude-sonnet-5-5"
        in captions(at)
    )
    assert reasons(at) == ["이유: 공지는 30%, 설정은 10%"]
    assert claude.requests == []

    check(set_notice(at, POPEYE_NOTICE.replace("30", "35")))
    assert reasons(at) == ["이유: 공지는 35%, 설정은 10%"]
    assert claude.requests == [("claude-sonnet-5-5", POPEYE_NOTICE.replace("30", "35"))]
