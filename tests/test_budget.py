"""묶음 하나의 호출 상한(NFR-07, NFR-12, 구현 계획서 2.3). 가짜 LLM과 가짜 시계로 시험하고 실제로 부르지 않는다."""

from pathlib import Path

import pytest
from stub_llm import StubLlm, claim, findings_of

from agent import LlmClient, check_bundle, load_bundle, make_llm

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
# 할인율과 해금 조건을 모두 묻는 묶음. 지금 검사로는 묶음 하나에서 가장 많이 부른다(2번)
TWO_CALLS = load_bundle(DEV / "dev-mock-n06-condition-push.json")
# 이 묶음의 바른 추출(tests/test_check.py와 같다). 할인율은 claims, 해금 조건은 conditions만 읽는다
REPLY = {
    "claims": [claim("ひまわりセール", "ミニゲームチケット", 20, "20%OFF")],
    "conditions": [
        {
            "target": "ミニゲーム",
            "condition": "ランク5以上",
            "evidence": "参加条件：ランク5以上の方",
        }
    ],
}


class FakeClock:
    """time.monotonic 자리에 넘기는 시계. 가짜 LLM이 부를 때마다 돌린다."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class TimedStub(StubLlm):
    """부를 때마다 가짜 시계를 seconds초 돌리고 tokens토큰을 쓴 것으로 센다."""

    def __init__(self, clock, seconds=1.0, tokens=1000, provider="claude"):
        super().__init__(REPLY)
        self.clock, self.seconds, self.tokens = clock, seconds, tokens
        self.provider = provider

    def extract(self, instruction, text):
        reply = super().extract(instruction, text)
        self.clock.now += self.seconds
        self.total_tokens += self.tokens
        return reply


def statuses(report, check):
    return [(f.status, f.stage) for f in findings_of(report, check)]


def unlock_reason(report) -> str:
    [finding] = findings_of(report, "unlock_condition")
    return finding.reason


def run(stub, clock=None):
    return check_bundle(TWO_CALLS, stub, clock=clock or stub.clock)


def test_largest_bundle_fits_the_default_budget():
    """지금 가장 많이 부르는 묶음은 12/10 Sonnet 실측 최대(호출당 9.8초, 1,532토큰)로 불러도 상한에 걸리지 않는다."""
    stub = TimedStub(FakeClock(), seconds=9.8, tokens=1532)
    report = run(stub)
    assert report.verdict == "releasable"
    assert (report.llm.calls, report.llm.total_tokens) == (2, 3064)
    assert report.elapsed_seconds == pytest.approx(19.6)


def test_call_limit_counts_failed_fake_calls(monkeypatch, tmp_path):
    """LLM_MODE=fake의 실패한 호출도 한 번으로 센다. 상한에 닿은 뒤의 검사는 부르지 않고 확인 불가다."""
    monkeypatch.setenv("LLM_MODE", "fake")
    monkeypatch.setenv("LLM_BUNDLE_CALLS", "1")
    report = check_bundle(TWO_CALLS, make_llm(tmp_path), clock=FakeClock())
    [discount] = findings_of(report, "discount")
    assert discount.reason == "모델 호출 실패 (가짜 HTTP 503)"
    assert statuses(report, "unlock_condition") == [("unverifiable", "call")]
    assert unlock_reason(report).startswith("묶음 호출 상한")
    assert report.llm.calls == 1
    assert report.verdict == "blocked"


def test_call_limit_counts_replayed_calls(monkeypatch):
    """저장된 응답 재생도 센다. 자동 검증(recorded)이 실제 호출과 같은 상한을 잰다."""
    monkeypatch.setenv("LLM_BUNDLE_CALLS", "1")
    report = check_bundle(TWO_CALLS, LlmClient("recorded", DEV / "responses"))
    assert statuses(report, "discount") == [("match", "compare")]
    assert statuses(report, "unlock_condition") == [("unverifiable", "call")]
    assert "1번" in unlock_reason(report)
    assert report.verdict == "blocked"


@pytest.mark.parametrize(
    ("provider", "verdict"),
    [("claude", "releasable"), ("groq", "blocked")],
    ids=["Claude 10,000", "Groq 6,000"],
)
def test_token_limit_depends_on_provider(provider, verdict):
    """첫 호출에 6,500토큰을 쓰면 Claude(10,000)는 두 번째를 부르고 Groq(6,000)는 부르지 않는다."""
    stub = TimedStub(FakeClock(), tokens=6500, provider=provider)
    report = run(stub)
    assert report.verdict == verdict
    assert stub.calls == (2 if verdict == "releasable" else 1)
    if verdict == "blocked":
        assert unlock_reason(report).startswith("묶음 토큰 상한")
        assert "6,000" in unlock_reason(report)


@pytest.mark.parametrize(
    ("provider", "limit"), [("claude", 10_000), ("groq", 6_000)], ids=["Claude", "Groq"]
)
@pytest.mark.parametrize(
    ("short", "calls"), [(1, 2), (0, 1)], ids=["상한에 1토큰 모자람", "상한과 같음"]
)
def test_token_limit_stops_the_next_call_once_reached(provider, limit, short, calls):
    """첫 호출이 토큰 상한과 같은 만큼 쓰면 두 번째를 부르지 않는다. 1토큰이라도 모자라면 부른다."""
    stub = TimedStub(FakeClock(), tokens=limit - short, provider=provider)
    report = run(stub)
    assert stub.calls == calls
    if calls == 1:
        assert unlock_reason(report).startswith("묶음 토큰 상한")
        assert report.verdict == "blocked"
    else:
        assert report.verdict == "releasable"


@pytest.mark.parametrize("provider", ["claude", "groq"])
def test_token_limit_is_set_per_provider_by_environment(monkeypatch, provider):
    monkeypatch.setenv(f"LLM_BUNDLE_TOKENS_{provider.upper()}", "1000")
    stub = TimedStub(FakeClock(), tokens=1200, provider=provider)
    report = run(stub)
    assert stub.calls == 1
    assert statuses(report, "unlock_condition") == [("unverifiable", "call")]
    assert "1,000" in unlock_reason(report)


@pytest.mark.parametrize(
    ("seconds", "verdict"),
    [(54, "releasable"), (55, "releasable"), (56, "blocked"), (70, "blocked")],
    ids=["남은 6초", "남은 5초", "남은 4초", "첫 호출이 마감을 넘김"],
)
def test_deadline_stops_new_calls_but_not_a_started_one(seconds, verdict):
    """60초 마감까지 5초가 안 남으면 새 호출을 시작하지 않는다. 이미 시작한 호출은 끊지 않고 그 답을 쓴다."""
    stub = TimedStub(FakeClock(), seconds=seconds)
    report = run(stub)
    assert statuses(report, "discount") == [("match", "compare")]
    assert report.verdict == verdict
    if verdict == "blocked":
        assert stub.calls == 1
        assert unlock_reason(report).startswith("묶음 시간 상한")
        assert report.elapsed_seconds == seconds


def test_deadline_is_set_by_environment(monkeypatch):
    monkeypatch.setenv("LLM_BUNDLE_SECONDS", "10")
    stub = TimedStub(FakeClock(), seconds=6)
    report = run(stub)
    assert stub.calls == 1
    assert "10초" in unlock_reason(report)


@pytest.mark.parametrize("value", ["0", "-1", "six"])
def test_bad_limit_in_environment_stops_before_checking(monkeypatch, value):
    monkeypatch.setenv("LLM_BUNDLE_CALLS", value)
    stub = TimedStub(FakeClock())
    with pytest.raises(ValueError, match="LLM_BUNDLE_CALLS"):
        run(stub)
    assert stub.calls == 0
