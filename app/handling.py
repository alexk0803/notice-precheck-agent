"""사람이 리포트를 보고 고르는 처리(FR-18)와 차단 해제(FR-21), 그리고 묶음 상태.

Streamlit을 부르지 않는다. 에이전트는 아무것도 고치지 않고, 사람의 선택만 받아 적는다(NFR-05).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent import Finding, Report

Choice = Literal["fix_wording", "fix_settings", "dismiss"]
BundleState = Literal["releasable", "blocked", "unblocked"]
# (검사, 두 쪽 ref). 다시 검수해도 같은 어긋남이면 같은 열쇠다
FindingKey = tuple[str, tuple[str, ...]]

BLOCKING = ("critical", "unverifiable")


@dataclass(frozen=True)
class Decision:
    """근거 행 하나에 사람이 고른 처리. 오탐 기각에는 사유가 있어야 한다."""

    choice: Choice
    reason: str = ""

    def __post_init__(self):
        if self.choice == "dismiss" and not self.reason.strip():
            raise ValueError("오탐으로 기각하려면 사유를 적어 주세요.")


@dataclass(frozen=True)
class Release:
    """묶음의 차단 해제. 누가, 언제, 어떤 사유로 풀었는지 남긴다."""

    who: str
    at: datetime
    reason: str

    def __post_init__(self):
        if not self.reason.strip():
            raise ValueError("차단을 풀려면 사유를 적어 주세요.")
        if not self.who.strip():
            raise ValueError("담당자 이름을 적어 주세요.")


def finding_key(finding: Finding) -> FindingKey:
    return finding.check, tuple(side.ref for side in finding.sides)


def bundle_state(
    report: Report,
    decisions: Mapping[FindingKey, Decision],
    release: Release | None,
) -> BundleState:
    """5.4의 묶음 상태. 차단된 묶음은 사유를 적고 풀거나 막은 근거 행을 모두 기각하면 해제됨이 된다."""
    if report.verdict == "releasable":
        return "releasable"
    if release is not None:
        return "unblocked"
    blocking = [f for f in report.findings if f.status in BLOCKING]
    dismissed = all(
        (d := decisions.get(finding_key(f))) and d.choice == "dismiss" for f in blocking
    )
    return "unblocked" if dismissed else "blocked"
