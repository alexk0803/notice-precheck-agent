"""데모의 모델과 상한 셋(CONTRIBUTING "데모"). 화면은 검수 버튼과 리포트 위에서 이 함수들만 부른다.

데모의 기본 모델은 Groq다(DEMO_PROVIDER). 평가의 기본(claude)과 따로 둔다. 배포한 서버에 claude CLI가 없고,
거기서 켜면 팀장 구독을 쓰기 때문이다(구현 계획서 2.1). LLM_PROVIDER=claude면 claude -p를 백업으로 쓴다.

- 접속(세션)마다 실제 호출 SESSION_LIVE_CALLS번. 저장된 응답을 재생한 검수는 세지 않는다.
- Groq 하루 한도. 앱이 세지 않고, 429를 agent/llm.py가 LimitReached로 바꾼다.
- 문구 하나에 MAX_WORDING_CHARS자. 넘으면 검수하지 않는다.
- 묶음 하나의 호출 상한(LLM_BUNDLE_*, agent/budget.py). Secrets의 값이 0보다 큰 수가 아니면 검수하지 않는다.

호출 상한에 닿은 검수는 할인율이 확인 불가가 되어 차단되고, 리포트 위에 LIMIT_MESSAGE를 띄운다.
"""

from pathlib import Path

import streamlit as st

from agent import LlmClient, Report, check_bundle, make_llm
from agent.budget import InvalidLimit, bundle_limits
from agent.llm import LIMIT_MESSAGE
from agent.wording import original_text
from app.view import DOC_LABEL, WORDING_DOCS

DEMO_PROVIDER = "groq"
SESSION_LIVE_CALLS = 5
MAX_WORDING_CHARS = 2000


def demo_llm(responses_dir: Path, live_limit: int | None = None) -> LlmClient:
    """데모의 호출 객체. LLM_PROVIDER가 없으면 DEMO_PROVIDER를 쓴다."""
    return make_llm(
        responses_dir, live_limit=live_limit, default_provider=DEMO_PROVIDER
    )


def too_long(bundle: dict) -> str | None:
    """2,000자를 넘는 문구가 있으면 검수하지 않는 이유를, 없으면 None을 돌려준다."""
    lines = [
        f"{DOC_LABEL[doc]} 문구가 {len(text):,}자예요. "
        f"{MAX_WORDING_CHARS:,}자를 넘는 문구는 검수하지 않아요. 줄인 뒤 다시 검수해 주세요."
        for doc in WORDING_DOCS
        if doc in bundle["wording"]
        and len(text := original_text(bundle, doc)) > MAX_WORDING_CHARS
    ]
    return "  \n".join(lines) or None


def bad_bundle_limits(responses_dir: Path) -> str | None:
    """묶음 하나의 호출 상한 값이 틀렸으면 검수하지 않는 이유를, 맞으면 None을 돌려준다.

    틀린 값으로 검수하면 check_bundle이 InvalidLimit을 내서 화면이 예외로 멈추므로 검수 전에 본다.
    """
    try:
        bundle_limits(demo_llm(responses_dir).provider)
    except InvalidLimit as error:
        return (
            "묶음 하나의 호출 상한 값이 잘못돼서 검수하지 않았어요. "
            f"앱 설정의 Secrets나 환경 변수를 고쳐 주세요. ({error})"
        )
    return None


def limit_reached(report: Report) -> bool:
    """이 리포트의 확인 불가가 실제 호출 상한 때문인지."""
    return any(
        f.status == "unverifiable" and f.reason.startswith(LIMIT_MESSAGE)
        for f in report.findings
    )


def live_calls_left() -> int:
    return SESSION_LIVE_CALLS - st.session_state.setdefault("live_calls", 0)


def check_within_limits(bundle: dict, responses_dir: Path) -> Report:
    """이 접속에 남은 실제 호출 안에서 검수하고, 쓴 횟수를 접속 상태에 더한다."""
    llm = demo_llm(responses_dir, live_limit=live_calls_left())
    report = check_bundle(bundle, llm)
    st.session_state.live_calls += llm.live_calls
    return report


def show_calls_left(responses_dir: Path):
    """실제로 부를 수 있는 방식이면 검수 버튼 아래에 남은 횟수를 보인다."""
    if demo_llm(responses_dir).can_call_live:
        st.caption(
            "저장된 응답이 없는 문구는 실제로 호출해요. "
            f"이 접속에서 남은 실제 호출: {live_calls_left()}/{SESSION_LIVE_CALLS}번"
        )


def show_limit_notice(report: Report):
    if limit_reached(report):
        st.warning(
            f"{LIMIT_MESSAGE}. LLM이 뽑아야 하는 값은 확인 불가로 두고 묶음을 차단했어요. "
            "샘플 묶음은 고치지 않으면 저장된 응답으로 계속 검수할 수 있어요."
        )
