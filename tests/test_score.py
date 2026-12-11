"""구현 계획서 3.2 채점(eval/score.py). 리포트와 기준 답안을 손으로 만들어 길마다 본다."""

import pytest

from agent.report import Finding, LlmUsage, Report, Side, verdict_of
from eval.score import kind_of, not_scored, report_markdown, score_bundle

SALE = "わんわんポップアイ/あなただけのセール"
NOTICE_PCT = f"notice[{SALE}].discount_pct"
SETTINGS_PCT = f"event_settings[{SALE}].discount_pct"
OTHER = "にこにこランプ/週末セール"
START_WEEKDAY = "notice[開催期間].start_weekday"
START_DATE = "notice[開催期間].start_date"
# 아직 검사가 없는 쌍. 발송 조건이 같은 뜻인지는 LLM 글 뜻 대조의 몫이다
NOTICE_AUDIENCE = "notice[任命メッセージ].audience_condition"
SUMMARY_AUDIENCE = "audience_summary[任命メッセージ].audience_condition"


def finding(status, stage, *sides, check="discount"):
    return Finding(
        check=check,
        status=status,
        sides=tuple(Side(ref, value, None) for ref, value in sides),
        reason="",
        method="llm",
        stage=stage,
    )


def report(*findings):
    return Report(
        bundle_id="b",
        verdict=verdict_of(findings),
        findings=findings,
        elapsed_seconds=0.1,
        llm=LlmUsage("recorded", "m", 0, 0),
    )


def expected(mismatches=(), missing=(), verdict="blocked"):
    return {
        "bundle_id": "b",
        "verdict": verdict,
        "mismatches": list(mismatches),
        "missing": list(missing),
    }


def mismatch(severity="critical", *sides):
    sides = sides or ((NOTICE_PCT, 30), (SETTINGS_PCT, 10))
    return {
        "sides": [{"ref": ref, "value": value} for ref, value in sides],
        "severity": severity,
    }


DISCOUNT_30_10 = ((NOTICE_PCT, 30), (SETTINGS_PCT, 10))


@pytest.mark.parametrize(
    ("folder", "mismatches", "missing", "kind"),
    [
        ("repro", [], [], "repro"),
        ("repro", [], [NOTICE_PCT], "repro"),
        ("holdout", [], [NOTICE_PCT], "unverifiable"),
        ("holdout", [], [], "normal"),
        ("dev", [mismatch()], [NOTICE_PCT], "repro"),
        ("dev", [], [NOTICE_PCT], "unverifiable"),
        ("dev", [], [], "normal"),
    ],
)
def test_kind_of(folder, mismatches, missing, kind):
    assert kind_of(folder, expected(mismatches, missing)) == kind


def test_repro_caught_when_pair_values_and_severity_match():
    # 대상 이름은 NFKC로 바꾸고 공백을 뺀 뒤 비교한다
    spaced = (
        ("notice[わんわん ポップアイ/あなただけのセール].discount_pct", 30),
        (SETTINGS_PCT, 10),
    )
    score = score_bundle(
        "repro",
        expected([mismatch("critical", *spaced)]),
        report(finding("critical", "compare", *DISCOUNT_30_10)),
    )
    assert score.as_expected
    assert (score.pairs_found, score.pairs_total) == (1, 1)
    assert score.faults == ()
    assert score.extras == ()


@pytest.mark.parametrize(
    ("findings", "miss", "cause"),
    [
        pytest.param((), "pair_missing", "extract_failed", id="쌍 빠짐"),
        pytest.param(
            (finding("unverifiable", "call", ("notice[*].discount_pct", None)),),
            "pair_missing",
            "call_failed",
            id="쌍 빠짐, 맡은 검사의 호출 실패",
        ),
        pytest.param(
            (finding("critical", "compare", (NOTICE_PCT, 20), (SETTINGS_PCT, 10)),),
            "value_differs",
            "extract_failed",
            id="값 다름, 문구 쪽",
        ),
        pytest.param(
            (finding("critical", "compare", (NOTICE_PCT, 30), (SETTINGS_PCT, 15)),),
            "value_differs",
            "rule_failed",
            id="값 다름, 설정 쪽",
        ),
        pytest.param(
            (finding("warning", "compare", *DISCOUNT_30_10),),
            "severity_lowered",
            "rule_failed",
            id="심각도 낮춤",
        ),
        pytest.param(
            (finding("match", "compare", *DISCOUNT_30_10),),
            "severity_lowered",
            "rule_failed",
            id="일치로 냄",
        ),
        pytest.param(
            (
                finding(
                    "unverifiable", "extract", (NOTICE_PCT, None), (SETTINGS_PCT, 10)
                ),
            ),
            "unverifiable",
            "extract_failed",
            id="확인 불가",
        ),
    ],
)
def test_repro_missed(findings, miss, cause):
    score = score_bundle("repro", expected([mismatch()]), report(*findings))
    assert not score.as_expected
    assert score.misses == (miss,)
    assert [(f.cause, f.refs) for f in score.faults] == [
        (cause, (NOTICE_PCT, SETTINGS_PCT))
    ]
    assert (score.pairs_found, score.pairs_total) == (0, 1)


def test_repro_pair_without_check_is_no_check_first():
    pair = mismatch(
        "critical",
        (NOTICE_AUDIENCE, "当選された20名の方"),
        (SUMMARY_AUDIENCE, "アンバサダー応募者全員"),
    )
    score = score_bundle("repro", expected([pair]), report())
    assert [f.cause for f in score.faults] == ["no_check"]


def test_repro_counts_each_missed_pair():
    weekday = mismatch("critical", (START_WEEKDAY, "水"), (START_DATE, "2027-03-04"))
    score = score_bundle(
        "repro",
        expected([mismatch(), weekday]),
        report(finding("critical", "compare", *DISCOUNT_30_10)),
    )
    assert not score.as_expected
    assert (score.pairs_found, score.pairs_total) == (1, 2)
    assert [f.refs for f in score.faults] == [(START_WEEKDAY, START_DATE)]


def test_repro_severity_raised_still_caught():
    score = score_bundle(
        "repro",
        expected([mismatch("warning")]),
        report(finding("critical", "compare", *DISCOUNT_30_10)),
    )
    assert score.as_expected
    assert score.severity_raised == 1


def test_repro_extra_finding_is_counted_but_still_caught():
    extra = (
        (f"notice[{OTHER}].discount_pct", 20),
        (f"event_settings[{OTHER}].discount_pct", 10),
    )
    score = score_bundle(
        "repro",
        expected([mismatch()]),
        report(
            finding("critical", "compare", *DISCOUNT_30_10),
            finding("critical", "compare", *extra),
            finding(
                "unverifiable", "extract", (START_WEEKDAY, "水"), (START_DATE, None)
            ),
        ),
    )
    assert score.as_expected
    assert score.extras == (tuple(ref for ref, _ in extra),)


def test_normal_released_is_as_expected():
    score = score_bundle("dev", expected(verdict="releasable"), report())
    assert score.kind == "normal"
    assert score.as_expected
    assert not score.warnings_only


def test_normal_with_only_warnings_is_counted_apart():
    score = score_bundle(
        "dev",
        expected(verdict="releasable"),
        report(finding("warning", "compare", *DISCOUNT_30_10)),
    )
    assert score.as_expected
    assert score.warnings_only


@pytest.mark.parametrize(
    ("blocking", "cause"),
    [
        pytest.param(
            finding("critical", "compare", *DISCOUNT_30_10),
            "extract_failed",
            id="치명적",
        ),
        pytest.param(
            finding("unverifiable", "extract", (NOTICE_PCT, None), (SETTINGS_PCT, 10)),
            "extract_failed",
            id="추출에서 확인 불가",
        ),
        pytest.param(
            finding("unverifiable", "compare", (NOTICE_PCT, 30), (SETTINGS_PCT, None)),
            "rule_failed",
            id="대조에서 확인 불가",
        ),
        pytest.param(
            finding("unverifiable", "call", ("notice[*].discount_pct", None)),
            "call_failed",
            id="호출 실패",
        ),
    ],
)
def test_normal_wrongly_blocked(blocking, cause):
    score = score_bundle("dev", expected(verdict="releasable"), report(blocking))
    assert not score.as_expected
    assert [f.cause for f in score.faults] == [cause]
    assert score.call_failed is (blocking.stage == "call")


def test_unverifiable_blocked_for_the_missing_ref_matches_reason():
    score = score_bundle(
        "holdout",
        expected(missing=[START_DATE]),
        report(
            finding(
                "unverifiable", "extract", (START_WEEKDAY, "月"), (START_DATE, None)
            )
        ),
    )
    assert score.as_expected
    assert score.reason_match is True


def test_unverifiable_blocked_for_another_reason_is_as_expected_without_reason_match():
    score = score_bundle(
        "holdout",
        expected(missing=[NOTICE_PCT]),
        report(finding("critical", "compare", *DISCOUNT_30_10)),
    )
    assert score.as_expected
    assert score.reason_match is False
    assert score.faults == ()


@pytest.mark.parametrize(
    ("missing", "findings", "cause"),
    [
        pytest.param(SUMMARY_AUDIENCE, (), "no_check", id="검사 없음"),
        pytest.param(
            NOTICE_PCT,
            (finding("match", "compare", (NOTICE_PCT, 10), (SETTINGS_PCT, 10)),),
            "extract_failed",
            id="없는 값을 지어냄",
        ),
        pytest.param(START_DATE, (), "rule_failed", id="항목이 없음"),
    ],
)
def test_unverifiable_released(missing, findings, cause):
    score = score_bundle("holdout", expected(missing=[missing]), report(*findings))
    assert not score.as_expected
    assert score.reason_match is False
    assert [(f.cause, f.refs) for f in score.faults] == [(cause, (missing,))]


def test_report_table_counts_by_kind_and_marks_empty_kind():
    scores = [
        score_bundle("repro", expected([mismatch()]), report()),
        score_bundle(
            "repro",
            expected([mismatch()]),
            report(finding("critical", "compare", *DISCOUNT_30_10)),
        ),
        score_bundle("dev", expected(verdict="releasable"), report()),
        not_scored(
            "dev", "broken", expected(verdict="releasable"), "invalid_bundle", "형식"
        ),
    ]
    md = report_markdown(scores)
    assert "| 재현 | 2 | 1 | 1 | 0 | 1 | 0 | 0 |" in md
    assert "| 정상 | 2 | 1 | 1 | 0 | 0 | 0 | 0 |" in md
    assert (
        "| 확인 불가 | 0 | 미측정 | 미측정 | 미측정 | 미측정 | 미측정 | 미측정 |" in md
    )
    assert "- 형식 오류: 1" in md


def test_report_leaves_out_holdout_lines():
    secret = "notice[ひみつ].start_date"
    md = report_markdown(
        [score_bundle("holdout", expected(missing=[secret]), report())]
    )
    assert "| 확인 불가 | 1 | 0 | 1 |" in md
    assert secret not in md


def test_normal_false_blocks_are_counted_only_where_the_check_ran():
    price_match = finding(
        "match",
        "compare",
        ("event_settings[ハンモック].price", 1000),
        ("item_info[ハンモック].list_price", 1000),
        check="price",
    )
    releasable = expected(verdict="releasable")
    md = report_markdown(
        [
            score_bundle("dev", releasable, report(price_match)),
            score_bundle(
                "dev",
                releasable,
                report(finding("unverifiable", "call", *DISCOUNT_30_10)),
            ),
            score_bundle("dev", releasable, report()),
        ]
    )
    assert "- 정상 묶음을 잘못 막은 수, `price`: 검사가 돈 1묶음 중 0" in md
    assert "- 정상 묶음을 잘못 막은 수, `discount`: 검사가 돈 1묶음 중 1" in md
    # 항목을 하나도 내지 않은 검사는 0이 아니라 미측정이다
    assert "- 정상 묶음을 잘못 막은 수, `replica`: 미측정 (검사가 돈 묶음 0)" in md


def test_no_normal_bundles_prints_no_per_check_line():
    md = report_markdown([score_bundle("repro", expected([mismatch()]), report())])
    assert "정상 묶음을 잘못 막은 수" not in md


# 검사가 예상하지 못한 예외를 내면 그 검사 대신 남는 항목(agent/check.py의 crash_finding)
WEEKDAY_CRASH = finding(
    "unverifiable",
    "internal",
    ("notice[*].end_date", None),
    ("notice[*].end_weekday", None),
    check="weekday",
)
DISCOUNT_CRASH = finding(
    "unverifiable",
    "internal",
    ("notice[*].discount_pct", None),
    ("event_settings[*].discount_pct", None),
)


def test_internal_error_blocking_a_normal_bundle_is_rule_failed():
    """내부 오류는 호출 실패가 아니라 검사 코드의 잘못이라 규칙 판정 실패로 센다."""
    score = score_bundle("dev", expected(verdict="releasable"), report(WEEKDAY_CRASH))
    assert not score.as_expected
    assert [f.cause for f in score.faults] == ["rule_failed"]
    assert score.internal_error and not score.call_failed
    assert score.checks_blocked == {"weekday"}


def test_repro_pair_lost_to_internal_error_of_its_check_is_rule_failed():
    """맡은 검사가 내부 오류로 멈춰 쌍이 없으면, 문구 쪽이 있어도 추출 실패가 아니라 규칙 판정 실패다."""
    score = score_bundle("repro", expected([mismatch()]), report(DISCOUNT_CRASH))
    assert score.misses == ("pair_missing",)
    assert [f.cause for f in score.faults] == ["rule_failed"]


def test_report_counts_bundles_with_internal_error():
    crashed = score_bundle("dev", expected(verdict="releasable"), report(WEEKDAY_CRASH))
    clean = score_bundle("dev", expected(verdict="releasable"), report())
    assert "- 내부 오류가 있는 묶음: 1\n" in report_markdown([crashed, clean])
