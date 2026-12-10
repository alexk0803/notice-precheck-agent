"""기간 검사. LLM 없이 문구의 개최·응모 기간이 설정의 기간 안에 드는지 본다."""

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
