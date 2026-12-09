"""처리와 해제에 따른 묶음 상태(5.4)를 화면 없이 확인한다."""

from datetime import datetime

import pytest

from agent import Finding, LlmUsage, Report, Side
from agent.report import verdict_of
from app.handling import Decision, Release, bundle_state, finding_key

AT = datetime(2026, 12, 9, 15, 0)


def finding(status: str, item: str = "A") -> Finding:
    sides = (
        Side(f"notice[{item}/세일].discount_pct", 30, "30%"),
        Side(f"event_settings[{item}/세일].discount_pct", 10, None),
    )
    return Finding("discount", status, sides, "다름", "llm", "compare")


def report(*findings: Finding) -> Report:
    usage = LlmUsage("recorded", "m", 0, 0)
    return Report("b", verdict_of(findings), findings, 0.0, usage)


def dismiss(f: Finding) -> dict:
    return {finding_key(f): Decision("dismiss", "공지가 맞다")}


def test_report_without_blockers_is_releasable():
    assert bundle_state(report(finding("warning")), {}, None) == "releasable"


def test_blocked_until_person_acts():
    blocked = report(finding("critical"))
    assert bundle_state(blocked, {}, None) == "blocked"
    fix = {finding_key(blocked.findings[0]): Decision("fix_settings")}
    assert bundle_state(blocked, fix, None) == "blocked"


def test_release_unblocks():
    blocked = report(finding("critical"), finding("unverifiable", "B"))
    assert bundle_state(blocked, {}, Release("담당자", AT, "운영팀 확인")) == (
        "unblocked"
    )


def test_dismissing_every_blocker_unblocks():
    critical, other = finding("critical"), finding("critical", "B")
    blocked = report(critical, other, finding("warning", "C"))
    assert bundle_state(blocked, dismiss(critical), None) == "blocked"
    both = dismiss(critical) | dismiss(other)
    assert bundle_state(blocked, both, None) == "unblocked"


def test_undismissed_unverifiable_keeps_block():
    critical = finding("critical")
    blocked = report(critical, finding("unverifiable", "B"))
    assert bundle_state(blocked, dismiss(critical), None) == "blocked"


def test_same_mismatch_keeps_its_key_across_checks():
    assert finding_key(finding("critical")) == finding_key(finding("critical"))
    assert finding_key(finding("critical")) != finding_key(finding("critical", "B"))


@pytest.mark.parametrize("reason", ["", "   "])
def test_dismiss_needs_reason(reason):
    with pytest.raises(ValueError):
        Decision("dismiss", reason)


def test_fix_choices_need_no_reason():
    assert Decision("fix_wording").reason == ""


@pytest.mark.parametrize(("who", "reason"), [("담당자", " "), ("", "운영팀 확인")])
def test_release_needs_reason_and_name(who, reason):
    with pytest.raises(ValueError):
        Release(who, AT, reason)
