"""기간 검사. LLM 없이 문구의 개최·응모 기간이 설정의 기간 안에 드는지, 시작이 끝보다 늦지 않은지 본다."""

import pytest
from stub_llm import StubLlm, bundle, findings_of, pair

from agent import check_bundle

SEPTEMBER = ("2026-09-01T00:00:00+09:00", "2026-09-05T23:59:00+09:00")


def run(made):
    stub = StubLlm()
    report = check_bundle(made, stub)
    assert stub.calls == 0
    return report, findings_of(report, "period")


def test_entry_form_period_outside_settings_is_critical_and_blocked():
    made = bundle(
        "【開催期間】\n応募期間：9/1～9/5",
        period=SEPTEMBER,
        entry_form="【応募フォーム】\n応募期間：9/11～9/15",
    )
    report, findings = run(made)
    assert report.verdict == "blocked"
    flagged = [f for f in findings if f.status == "critical"]
    assert [pair(f) for f in flagged] == [
        {
            ("entry_form[応募期間].start_date", "2026-09-11"),
            ("event_settings[応募期間].start_date", "2026-09-01"),
        },
        {
            ("entry_form[応募期間].end_date", "2026-09-15"),
            ("event_settings[応募期間].end_date", "2026-09-05"),
        },
    ]
    assert flagged[1].reason == (
        "문구의 끝 날짜 2026-09-15이 설정 기간 2026-09-01~2026-09-05 밖에 있음"
    )
    # 공지의 응모 기간은 설정과 같아서 일치로 남는다
    assert {f.status for f in findings if f.sides[0].ref.startswith("notice")} == {
        "match"
    }


def test_period_inside_settings_is_match_even_if_shorter():
    """경품 교환 마감까지 설정 기간이 이어져도 개최 기간은 그 안이라 맞다."""
    made = bundle(
        "【開催期間】\n1/1(金・祝)0:00～1月11日（月・祝）23:59\n交換締切：1/14(木)23:59",
        period=("2027-01-01T00:00:00+09:00", "2027-01-14T23:59:00+09:00"),
    )
    report, findings = run(made)
    assert report.verdict == "releasable"
    assert [(f.sides[0].ref, f.status) for f in findings] == [
        ("notice[開催期間].start_date", "match"),
        ("notice[開催期間].end_date", "match"),
    ]


def test_range_under_other_label_is_not_compared():
    """결과 발표나 교환처럼 설정의 기간과 달라도 되는 기간은 맞춰 보지 않는다."""
    made = bundle(
        "結果発表期間：9/20～9/25\n【交換期間】\n9/6～9/30",
        period=SEPTEMBER,
    )
    report, findings = run(made)
    assert findings == []
    assert report.verdict == "releasable"


def test_single_date_and_missing_settings_period_are_skipped():
    assert run(bundle("開催期間：9/11まで", period=SEPTEMBER))[1] == []
    assert run(bundle("開催期間：9/11～9/15"))[1] == []


def order_findings(findings):
    """기간의 시작과 끝을 맞춘 판정. 두 쪽이 모두 문구다."""
    return [f for f in findings if not f.sides[1].ref.startswith("event_settings")]


def test_start_later_than_end_is_critical_even_inside_settings():
    """시작과 끝이 바뀌면 두 날짜가 모두 설정 기간 안이어도 막는다(#15)."""
    report, findings = run(bundle("開催期間：9/5(土)～9/1(火)", period=SEPTEMBER))
    assert report.verdict == "blocked"
    [flagged] = order_findings(findings)
    assert flagged.status == "critical"
    assert pair(flagged) == {
        ("notice[開催期間].start_date", "2026-09-05"),
        ("notice[開催期間].end_date", "2026-09-01"),
    }
    assert [s.quote for s in flagged.sides] == ["9/5(土)", "9/1(火)"]
    assert flagged.reason == "문구의 기간은 시작 2026-09-05이 끝 2026-09-01보다 늦음"
    # 설정 기간과의 대조는 그대로 남는다
    assert {f.status for f in findings if f is not flagged} == {"match"}


def test_start_later_than_end_with_written_years_is_critical():
    made = bundle("応募期間：2026/9/5～2026/9/1", period=SEPTEMBER)
    report, findings = run(made)
    assert report.verdict == "blocked"
    assert [f.status for f in order_findings(findings)] == ["critical"]


def test_korean_start_later_than_end_is_critical():
    made = bundle("응모 기간: 9월 5일 ~ 9월 1일", period=SEPTEMBER, lang="ko")
    report, findings = run(made)
    assert report.verdict == "blocked"
    assert [f.sides[0].ref for f in order_findings(findings)] == [
        "notice[응모 기간].start_date"
    ]


NEW_YEAR = ("2026-12-28T00:00:00+09:00", "2027-01-05T23:59:00+09:00")


def test_period_over_new_year_is_not_reversed():
    """연도 없는 12/28～1/5는 해를 넘는 기간이다. 끝을 다음 해로 읽고 막지 않는다."""
    report, findings = run(bundle("開催期間：12/28(月)～1/5(火)", period=NEW_YEAR))
    assert report.verdict == "releasable"
    assert order_findings(findings) == []
    assert [f.sides[0].value for f in findings] == ["2026-12-28", "2027-01-05"]


@pytest.mark.parametrize(
    "period",
    [
        # 설정 기간이 한 해 전체라 두 날짜가 모두 2026년 안에 든다
        ("2026-01-01T00:00:00+09:00", "2026-12-31T23:59:00+09:00"),
        # 설정 기간이 공지와 멀어 연도를 설정으로 정할 수 없다
        ("2027-07-01T00:00:00+09:00", "2027-07-02T23:59:00+09:00"),
    ],
    ids=["한 해 전체 설정", "먼 설정"],
)
def test_month_going_back_without_end_year_is_read_as_next_year(period):
    _, findings = run(bundle("開催期間：12/28～1/5", period=period))
    assert order_findings(findings) == []


def test_reversed_dates_with_uncertain_year_are_not_blocked_as_reversed():
    """설정 기간이 한 해보다 길어 6/25가 2026년인지 2027년인지 정할 수 없으면 앞뒤를 맞추지 않는다."""
    long_period = ("2026-06-01T00:00:00+09:00", "2027-06-30T23:59:00+09:00")
    report, findings = run(bundle("開催期間：1/5～6/25", period=long_period))
    assert order_findings(findings) == []
    assert report.verdict == "releasable"


def test_korean_period_with_year_and_spaces():
    made = bundle(
        "응모 기간: 2026년 9월 11일(금) 15:00 ~ 9월 15일(화) 23:59",
        period=SEPTEMBER,
        lang="ko",
    )
    report, findings = run(made)
    assert report.verdict == "blocked"
    assert [(f.sides[0].ref, f.sides[0].value, f.status) for f in findings] == [
        ("notice[응모 기간].start_date", "2026-09-11", "critical"),
        ("notice[응모 기간].end_date", "2026-09-15", "critical"),
    ]
