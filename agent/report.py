"""검수 리포트의 모양과 묶음 판정 규칙."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Status = Literal["match", "warning", "critical", "unverifiable"]
Verdict = Literal["releasable", "blocked"]


@dataclass(frozen=True)
class Side:
    """대조한 한쪽. ref는 문서[대상].항목, quote는 문구면 원문 부분, 설정이면 설정 안의 경로다."""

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


@dataclass(frozen=True)
class LlmUsage:
    mode: str
    model: str
    calls: int
    total_tokens: int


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
    "rarity": "warning",
    "recipe_no": "warning",
    "tag": "warning",
}


def mismatch_status(ref: str) -> Status:
    """불일치한 쪽의 ref에서 항목을 읽어 심각도를 정한다."""
    return SEVERITY[ref.rsplit(".", 1)[1]]


def verdict_of(findings: Iterable[Finding]) -> Verdict:
    """치명적 불일치나 확인 불가가 하나라도 있으면 차단한다(FR-16)."""
    blocking = any(f.status in ("critical", "unverifiable") for f in findings)
    return "blocked" if blocking else "releasable"
