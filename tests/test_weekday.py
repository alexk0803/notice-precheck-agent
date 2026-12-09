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
        "応募締切：5/6(火)23:59まで",
        PERIOD_2025,
        [("notice[応募締切].end_weekday", "2025-05-06", "match")],
        id="まで가 붙은 날짜 하나는 끝",
    ),
    pytest.param(
        "5/6(火)まで",
        None,
        [("notice[日付].end_weekday", None, "unverifiable")],
        id="まで가 붙었지만 연도도 기간도 없음",
    ),
    pytest.param(
        "4/27(日)から5/6(火)まで",
        PERIOD_2025,
        [
            ("notice[日付].start_weekday", "2025-04-27", "match"),
            ("notice[日付].end_weekday", "2025-05-06", "match"),
        ],
        id="から~まで는 기간의 앞과 끝",
    ),
    pytest.param(
        "応募締切：5/6(火)23:59まで、当選発表：5/20(火)",
        PERIOD_2025,
        [
            ("notice[応募締切].end_weekday", "2025-05-06", "match"),
            ("notice[当選発表].start_weekday", "2025-05-20", "match"),
        ],
        id="뒤에 다른 날짜가 있어도 まで가 붙은 날짜는 끝",
    ),
    pytest.param(
        "2/30(月)",
        PERIOD_2025,
        [("notice[日付].start_weekday", None, "unverifiable")],
        id="달력에 없는 날짜",
    ),
    pytest.param(
        "【開催期間】\n4/27(日)15:00～5/6(水)23:59",
        PERIOD_2025,
        [
            ("notice[開催期間].start_weekday", "2025-04-27", "match"),
            ("notice[開催期間].end_weekday", "2025-05-06", "critical"),
        ],
        id="괄호 머리말 다음 줄",
    ),
    pytest.param(
        "【開催期間】4/27(日)15:00～5/6(火)23:59",
        PERIOD_2025,
        [
            ("notice[開催期間].start_weekday", "2025-04-27", "match"),
            ("notice[開催期間].end_weekday", "2025-05-06", "match"),
        ],
        id="괄호 머리말과 같은 줄",
    ),
    pytest.param(
        "■開催期間\n\n4/27(日)～5/6(火)",
        PERIOD_2025,
        [
            ("notice[開催期間].start_weekday", "2025-04-27", "match"),
            ("notice[開催期間].end_weekday", "2025-05-06", "match"),
        ],
        id="기호 머리말, 빈 줄을 건너도 같은 단락",
    ),
    pytest.param(
        "開催期間：\n4/27(日)～5/6(火)",
        PERIOD_2025,
        [
            ("notice[開催期間].start_weekday", "2025-04-27", "match"),
            ("notice[開催期間].end_weekday", "2025-05-06", "match"),
        ],
        id="콜론으로 끝나는 줄",
    ),
    pytest.param(
        "【開催期間（応募フォーム受付期間）】\n4/27(日) お昼12:00~5/6(火) 23:59",
        PERIOD_2025,
        [
            (
                "notice[開催期間（応募フォーム受付期間）].start_weekday",
                "2025-04-27",
                "match",
            ),
            (
                "notice[開催期間（応募フォーム受付期間）].end_weekday",
                "2025-05-06",
                "match",
            ),
        ],
        id="괄호 안의 괄호는 이름째로, 시각 앞의 말은 건너뜀",
    ),
    pytest.param(
        "【開催期間】\n4/27(日)～5/6(火)\n【結果発表】\n5/20(火)",
        PERIOD_2025,
        [
            ("notice[開催期間].start_weekday", "2025-04-27", "match"),
            ("notice[開催期間].end_weekday", "2025-05-06", "match"),
            ("notice[結果発表].start_weekday", "2025-05-20", "match"),
        ],
        id="머리말이 바뀌면 이름도 바뀜",
    ),
    pytest.param(
        "【お知らせ】開催期間：4/27(日)",
        PERIOD_2025,
        [("notice[開催期間].start_weekday", "2025-04-27", "match")],
        id="같은 줄에서는 날짜에 가까운 이름",
    ),
    pytest.param(
        "●期間中、毎日ログインでプレゼント！\n4/27(日)",
        PERIOD_2025,
        [("notice[日付].start_weekday", "2025-04-27", "match")],
        id="문장인 목록 줄은 머리말이 아님",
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


@pytest.mark.parametrize(
    ("line", "period", "want"),
    [
        pytest.param("2026年1月1日(水)", None, ("critical", "compare"), id="틀린 요일"),
        pytest.param("2026/1/1(木)", None, ("match", "compare"), id="맞는 요일"),
        pytest.param(
            "1/1(木)", None, ("unverifiable", "extract"), id="연도도 기간도 없음"
        ),
        pytest.param(
            "2/30(月)", PERIOD_2025, ("unverifiable", "extract"), id="달력에 없는 날짜"
        ),
    ],
)
def test_weekday_stage(line, period, want):
    """날짜를 읽지 못하면 추출 단계, 읽은 날짜로 요일을 맞춰 봤으면 대조 단계다."""
    report = check_bundle(bundle(line, period=period), StubLlm())
    [finding] = findings_of(report, "weekday")
    assert (finding.status, finding.stage) == want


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


KO_PERIOD = ("2026-12-18T00:00:00+09:00", "2026-12-24T23:59:00+09:00")

# 한국어 원문(lang: ko). (문구 한 줄, 설정 기간, 기대: (요일 ref, 적힌 요일, 날짜 값, 판정)의 목록)
KO_CASES = [
    pytest.param(
        "응모 기간: 2026년 12월 18일(금) ~ 12월 24일(금) 23:59",
        KO_PERIOD,
        [
            ("notice[응모 기간].start_weekday", "금", "2026-12-18", "match"),
            ("notice[응모 기간].end_weekday", "금", "2026-12-24", "critical"),
        ],
        id="띄어 쓴 이름, 틀린 끝 요일",
    ),
    pytest.param(
        "응모 기간: 2026년 12월 18일(금) ~ 12월 24일(목) 23:59",
        KO_PERIOD,
        [
            ("notice[응모 기간].start_weekday", "금", "2026-12-18", "match"),
            ("notice[응모 기간].end_weekday", "목", "2026-12-24", "match"),
        ],
        id="고친 끝 요일",
    ),
    pytest.param(
        "이벤트 기간 : 2026.12.18(금) 15:00 ~ 2026.12.24(목) 23:59",
        None,
        [
            ("notice[이벤트 기간].start_weekday", "금", "2026-12-18", "match"),
            ("notice[이벤트 기간].end_weekday", "목", "2026-12-24", "match"),
        ],
        id="점으로 쓴 날짜, 콜론 앞 공백",
    ),
    pytest.param(
        "마감: 12.24(목)",
        KO_PERIOD,
        [("notice[마감].start_weekday", "목", "2026-12-24", "match")],
        id="연도 없는 점 날짜",
    ),
    pytest.param(
        "12/24(목요일)",
        KO_PERIOD,
        [("notice[날짜].start_weekday", "목", "2026-12-24", "match")],
        id="빗금 날짜, 요일까지 씀, 이름 없음",
    ),
    pytest.param(
        "- 결과 발표: 12월 28일(화)",
        KO_PERIOD,
        [("notice[결과 발표].start_weekday", "화", "2026-12-28", "critical")],
        id="목록 기호는 이름에 넣지 않음",
    ),
    pytest.param(
        "선물 받기, 마감: 2026년 1월 1일(목)",
        None,
        [("notice[마감].start_weekday", "목", "2026-01-01", "match")],
        id="쉼표 뒤부터 이름",
    ),
    pytest.param(
        "【응모 기간】\n12월 18일(금) ~ 12월 24일(목)",
        KO_PERIOD,
        [
            ("notice[응모 기간].start_weekday", "금", "2026-12-18", "match"),
            ("notice[응모 기간].end_weekday", "목", "2026-12-24", "match"),
        ],
        id="괄호 머리말 다음 줄",
    ),
    pytest.param(
        "■ 응모 기간\n12.18(금) 오후 3:00 ~ 12.24(목) 23:59",
        KO_PERIOD,
        [
            ("notice[응모 기간].start_weekday", "금", "2026-12-18", "match"),
            ("notice[응모 기간].end_weekday", "목", "2026-12-24", "match"),
        ],
        id="기호 머리말, 시각 앞의 말은 건너뜀",
    ),
    pytest.param(
        "응모 마감: 12월 24일(목) 오후 11시 59분까지",
        KO_PERIOD,
        [("notice[응모 마감].end_weekday", "목", "2026-12-24", "match")],
        id="까지가 붙은 날짜 하나는 끝, 시각 앞의 말은 건너뜀",
    ),
]


@pytest.mark.parametrize(("line", "period", "want"), KO_CASES)
def test_korean_weekday_formats(line, period, want):
    stub = StubLlm()
    report = check_bundle(bundle(line, period=period, lang="ko"), stub)
    got = [
        (f.sides[0].ref, f.sides[0].value, f.sides[1].value, f.status)
        for f in findings_of(report, "weekday")
    ]
    assert got == want
    assert stub.calls == 0


def test_korean_mismatch_reason_names_both_weekdays():
    report = check_bundle(
        bundle("마감: 12월 24일(금)", period=KO_PERIOD, lang="ko"), StubLlm()
    )
    [finding] = findings_of(report, "weekday")
    assert finding.reason == "2026-12-24은 목요일인데 금요일로 적힘"
    assert report.verdict == "blocked"


def test_japanese_weekday_in_korean_bundle_is_not_read_as_korean():
    """원문 언어의 표기만 읽는다. 일본어 묶음의 한국어 대역도 읽지 않는다."""
    ko_bundle = bundle("마감: 12/24(木)", period=KO_PERIOD, lang="ko")
    ja_bundle = bundle("締切：12/24(木)", period=KO_PERIOD)
    ja_bundle["wording"]["notice"]["ko"] = "마감: 12월 24일(금)"
    assert findings_of(check_bundle(ko_bundle, StubLlm()), "weekday") == []
    [finding] = findings_of(check_bundle(ja_bundle, StubLlm()), "weekday")
    assert finding.status == "match"
