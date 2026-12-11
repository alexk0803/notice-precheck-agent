"""검수 리포트의 모양과 묶음 판정 규칙."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Status = Literal["match", "warning", "critical", "unverifiable"]
Verdict = Literal["releasable", "blocked"]
# 판정이 정해진 단계. 실패를 원인별로 세는 데 쓴다
Stage = Literal["call", "extract", "compare", "internal"]


@dataclass(frozen=True)
class Side:
    """대조한 한쪽. ref는 문서[대상].항목, quote는 문구면 원문 부분, 설정과 아이템 정보면 그 안의 경로다."""

    ref: str
    value: str | int | None
    quote: str | None


@dataclass(frozen=True)
class Finding:
    check: str
    status: Status
    sides: tuple[Side, Side]
    reason: str
    method: Literal["code", "llm"]
    # call: LLM 호출이 실패했거나 응답을 쓸 수 없다. 묶음 하나의 호출 상한에 닿아 부르지 않은 것과
    #   호출 객체가 낸 예상하지 못한 예외(깨진 저장 응답 파일, 끊긴 응답)도 여기다.
    # extract: 문구에서 값을 읽지 못해 확인 불가다.
    # compare: 읽은 값을 설정과 대조해 정했다. 짝이 되는 설정 줄이 없는 확인 불가도 여기다.
    # internal: 검사 코드가 예상하지 못한 예외를 내서 끝나지 못했다(NFR-06). 어느 단계에서 났는지는 모른다.
    stage: Stage


@dataclass(frozen=True)
class LlmUsage:
    mode: str
    model: str
    calls: int
    total_tokens: int
    # 저장된 응답을 재생하지 않고 부른 수. recorded_or_live에서 재생과 실제 호출을 가른다
    live_calls: int = 0


@dataclass(frozen=True)
class Report:
    bundle_id: str
    verdict: Verdict
    findings: tuple[Finding, ...]
    elapsed_seconds: float
    llm: LlmUsage


# 항목별 불일치의 심각도. 돈, 기간, 자격, 대상에 걸리면 치명적이다(요구사항 정의서 O4).
# 항목 목록은 goldset/bundle.schema.json의 $defs/field와 같다.
SEVERITY: dict[str, Status] = {
    "discount_pct": "critical",
    "price": "critical",
    "list_price": "critical",
    "start_date": "critical",
    "start_weekday": "critical",
    "end_date": "critical",
    "end_weekday": "critical",
    "start_time": "critical",
    "end_time": "critical",
    "schedule": "critical",
    "replica_eligible": "critical",
    "unlock_condition": "critical",
    "privilege": "critical",
    "audience_condition": "critical",
    "audience_count": "critical",
    # 공지대로 태그를 달아도 미션이 인정되지 않아 보상을 못 받는다. 자격으로 본다(12/11 팀장 결정)
    "tag": "critical",
    "rarity": "warning",
    "recipe_no": "warning",
    # 한 글자 이름 오타. 할인 판매의 이름이면 돈에 걸려서 agent/name.py가 치명적으로 올린다(12/11 사수)
    "name": "warning",
}


def mismatch_status(ref: str) -> Status:
    """불일치한 쪽의 ref에서 항목을 읽어 심각도를 정한다."""
    return SEVERITY[ref.rsplit(".", 1)[1]]


def verdict_of(findings: Iterable[Finding]) -> Verdict:
    """치명적 불일치나 확인 불가가 하나라도 있으면 차단한다(FR-16)."""
    blocking = any(f.status in ("critical", "unverifiable") for f in findings)
    return "blocked" if blocking else "releasable"
