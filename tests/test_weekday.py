"""요일 검사. LLM 없이 코드로 요일을 계산해 문구와 맞춰 본다."""

from pathlib import Path

import pytest
from stub_llm import StubLlm, bundle, findings_of, pair

from agent import check_bundle, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
PERIOD_2025 = ("2025-04-27T15:00:00+09:00", "2025-05-06T23:59:00+09:00")
NEW_YEAR = ("2025-12-20T15:00:00+09:00", "2026-01-10T23:59:00+09:00")


def test_model_boshu_wrong_weekday_is_blocked_with_one_critical_pair():
    stub = StubLlm()
    report = check_bundle(load_bundle(DEV / "dev-weekday-model-boshu.json"), stub)
    assert report.verdict == "blocked"
    assert stub.calls == 0
    [critical] = [f for f in report.findings if f.status != "match"]
    assert critical.status == "critical"
    assert pair(critical) == {
        ("notice[応募期間].end_weekday", "水"),
        ("notice[応募期間].end_date", "2025-05-06"),
    }


def test_model_boshu_fixed_is_releasable():
    stub = StubLlm()
    report = check_bundle(load_bundle(DEV / "dev-weekday-model-boshu-fixed.json"), stub)
    assert report.verdict == "releasable"
    assert stub.calls == 0
    assert {f.status for f in report.findings} == {"match"}


# (문구 한 줄, 설정 기간, 기대: (요일 ref, 날짜 값, 판정)의 목록)
CASES = [
    pytest.param(
        "締切：5/6（火）23:59",
        PERIOD_2025,
        [("notice[締切].start_weekday", "2025-05-06", "match")],
        id="전각 괄호, 날짜 하나는 시작",
    ),
    pytest.param(
        "５/６(火・祝)",
        PERIOD_2025,
        [("notice[日付].start_weekday", "2025-05-06", "match")],
        id="전각 숫자, 공휴일 표시, 이름 없음",
    ),
    pytest.param(
        "2026/1/1(木)",
        None,
        [("notice[日付].start_weekday", "2026-01-01", "match")],
        id="연도가 적혀 있으면 기간 없이도 계산",
    ),
    pytest.param(
        "2026年1月1日(水)",
        None,
        [("notice[日付].start_weekday", "2026-01-01", "critical")],
        id="연도가 적힌 틀린 요일",
    ),
    pytest.param(
        "配布日：1月1日(水)",
        NEW_YEAR,
        [("notice[配布日].start_weekday", "2026-01-01", "critical")],
        id="해를 넘는 기간에서 가까운 연도",
    ),
    pytest.param(
        "開催期間：12月5日(金)15:00〜12月12日(金)14:59",
        ("2025-12-05T15:00:00+09:00", "2025-12-12T14:59:00+09:00"),
        [
            ("notice[開催期間].start_weekday", "2025-12-05", "match"),
            ("notice[開催期間].end_weekday", "2025-12-12", "match"),
        ],
        id="기간의 앞과 끝",
    ),
    pytest.param(
        "1/1(木)",
        None,
        [("notice[日付].start_weekday", None, "unverifiable")],
        id="연도도 기간도 없음",
    ),
    pytest.param(
        "2/30(月)",
        PERIOD_2025,
        [("notice[日付].start_weekday", None, "unverifiable")],
        id="달력에 없는 날짜",
    ),
]


@pytest.mark.parametrize(("line", "period", "want"), CASES)
def test_weekday_formats(line, period, want):
    report = check_bundle(bundle(line, period=period), StubLlm())
    got = [
        (f.sides[0].ref, f.sides[1].value, f.status)
        for f in findings_of(report, "weekday")
    ]
    assert got == want


def test_entry_form_and_push_are_checked_too():
    report = check_bundle(
        bundle(
            "お知らせ",
            period=PERIOD_2025,
            entry_form="応募締切：5/6(火)",
            push="明日4/27(月)スタート！",
        ),
        StubLlm(),
    )
    got = {(f.sides[0].ref, f.status) for f in findings_of(report, "weekday")}
    assert got == {
        ("entry_form[応募締切].start_weekday", "match"),
        ("push[日付].start_weekday", "critical"),
    }
    assert report.verdict == "blocked"
