"""묶음 하나의 호출 상한(NFR-07, NFR-12, 구현 계획서 2.3).

check_bundle이 시작할 때 예산을 걸고, 검사에는 LLM 대신 Budget을 넘긴다. 검사가 부를 때마다 새 호출을
시작하기 전에 상한 셋을 본다.

- 호출: 묶음 하나에 6번. 저장된 응답 재생과 실패한 호출도 센다.
- 토큰(입력과 출력의 합): 공급자마다 Claude 10,000, Groq 6,000. 이미 쓴 토큰이 상한 이상이면 부르지 않는다.
- 시간: 시작부터 60초. 남은 시간이 MIN_ATTEMPT_SECONDS(5초)보다 적으면 부르지 않는다.

상한에 닿으면 부르지 않고 BudgetExceeded를 올린다. LlmError라서 검사는 다른 호출 실패처럼 확인 불가
(단계 call)로 바꾸고, 이유에 상한 이름이 남는다. 이미 시작한 호출은 끊지 않는다. 그 호출이 상한을 넘겨도
답은 쓰고, 다음 호출부터 막는다.

호출 객체가 LlmError가 아닌 예외를 내면(깨진 저장 응답 파일, 끊긴 응답 등) LlmError로 바꿔 올린다. 그래서 그것도
검사가 호출 실패(단계 call)로 두고, 평가 원인도 호출 실패로 센다.

상한 값은 환경 변수 LLM_BUNDLE_CALLS, LLM_BUNDLE_TOKENS_CLAUDE, LLM_BUNDLE_TOKENS_GROQ, LLM_BUNDLE_SECONDS로
바꾼다. 값이 0보다 큰 수가 아니면 묶음을 돌리기 전에 InvalidLimit(ValueError)를 올린다.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass

from agent.llm import DEFAULT_PROVIDER, MIN_ATTEMPT_SECONDS, LlmError

CALLS = 6
# 12/10 실측 Claude 호출당 최대 1,532토큰이라 6번이면 9,192다. Groq는 분당 한도 8,000 안에 둔다(구현 계획서 2.3)
TOKENS = {"claude": 10_000, "groq": 6_000}
SECONDS = 60
CALLS_ENV = "LLM_BUNDLE_CALLS"
TOKENS_ENV = {provider: f"LLM_BUNDLE_TOKENS_{provider.upper()}" for provider in TOKENS}
SECONDS_ENV = "LLM_BUNDLE_SECONDS"
# 예외 글을 확인 불가의 이유에 옮길 때의 길이
ERROR_DETAIL_CHARS = 200


class BudgetExceeded(LlmError):
    """묶음 하나의 호출 상한에 닿아 새 호출을 시작하지 않았다. 이유는 상한 이름으로 시작한다."""


class InvalidLimit(ValueError):
    """상한 환경 변수의 값이 0보다 큰 수가 아니다."""


def error_detail(error: Exception) -> str:
    """확인 불가의 이유에 옮기는 예외 이름과 글."""
    return f"{type(error).__name__}: {error}"[:ERROR_DETAIL_CHARS]


@dataclass(frozen=True)
class Limits:
    calls: int
    tokens: int
    seconds: float


def bundle_limits(provider: str) -> Limits:
    """이 공급자로 묶음 하나를 돌릴 때의 상한. 환경 변수가 있으면 그 값을 쓴다.

    공급자가 없는 가짜 LLM(시험의 StubLlm)은 기본 공급자의 토큰 상한을 쓴다.
    """
    provider = provider if provider in TOKENS else DEFAULT_PROVIDER
    return Limits(
        calls=env_number(CALLS_ENV, CALLS, int),
        tokens=env_number(TOKENS_ENV[provider], TOKENS[provider], int),
        seconds=env_number(SECONDS_ENV, SECONDS, float),
    )


def env_number(name: str, default, kind):
    """환경 변수 name의 값을 kind로 읽는다. 없거나 비었으면 default다."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = kind(raw)
    except ValueError:
        value = None
    # nan도 0보다 크지 않아서 여기서 막힌다
    if value is None or not value > 0:
        raise InvalidLimit(f"{name}는 0보다 큰 수다 (지금: {raw})")
    return value


class Budget:
    """check_bundle이 검사에 넘기는 호출 객체. extract만 있고, 상한 안이면 받은 LLM에 그대로 넘긴다.

    호출 수와 토큰은 받은 LLM의 누계(calls, total_tokens)가 시작한 뒤로 늘어난 만큼이다.
    """

    def __init__(
        self, llm, limits: Limits, clock: Callable[[], float] = time.monotonic
    ):
        self.llm = llm
        self.limits = limits
        self.clock = clock
        self.started = clock()
        self.calls_before = llm.calls
        self.tokens_before = llm.total_tokens

    def elapsed(self) -> float:
        return self.clock() - self.started

    def extract(self, instruction: str, text: str) -> dict:
        if reason := self.refusal():
            raise BudgetExceeded(reason)
        try:
            return self.llm.extract(instruction, text)
        except LlmError:
            raise
        # 호출 쪽에서 난 예외는 무엇이든 호출 실패다. 검사 코드의 예외와 갈라 평가 원인을 바르게 센다
        except Exception as error:
            raise LlmError(
                f"모델 호출 중 예상하지 못한 오류 ({error_detail(error)})"
            ) from error

    def refusal(self) -> str | None:
        """새 호출을 시작하면 안 되는 이유. 시작해도 되면 None."""
        limits = self.limits
        calls = self.llm.calls - self.calls_before
        tokens = self.llm.total_tokens - self.tokens_before
        if calls >= limits.calls:
            return (
                f"묶음 호출 상한에 닿아 부르지 않음 (묶음 하나에 {limits.calls}번까지, "
                f"이 묶음에서 {calls}번 부름)"
            )
        if tokens >= limits.tokens:
            return (
                f"묶음 토큰 상한에 닿아 부르지 않음 (묶음 하나에 {limits.tokens:,}토큰까지, "
                f"이 묶음에서 {tokens:,}토큰 씀)"
            )
        left = limits.seconds - self.elapsed()
        if left < MIN_ATTEMPT_SECONDS:
            return (
                f"묶음 시간 상한에 닿아 부르지 않음 (묶음 하나에 {limits.seconds:g}초까지, "
                f"남은 {max(left, 0):.1f}초로는 새 호출을 시작하지 않음)"
            )
        return None
