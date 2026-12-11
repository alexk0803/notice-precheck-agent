"""검사별 대조 범위. 평가 스크립트가 이것으로 "검사 없음"을 가른다(구현 계획서 3.2)."""

from pathlib import Path

import pytest
from stub_llm import StubLlm, bundle

from agent import (
    LlmClient,
    LlmError,
    audience,
    check_bundle,
    load_bundle,
    push,
    schedule,
)
from agent.check import CHECKS, COVERAGE, covering

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
DEV_BUNDLES = sorted(p for p in DEV.glob("*.json") if not p.stem.endswith(".expected"))


def reports():
    """개발용 묶음을 저장된 응답으로, 할인 공지 하나를 호출 실패로 돌린 리포트."""
    llm = LlmClient("recorded", DEV / "responses")
    for path in DEV_BUNDLES:
        yield check_bundle(load_bundle(path), llm)
    failing = StubLlm(LlmError("가짜 실패"))
    yield check_bundle(bundle("30%OFF", sales=[("セール", "アイテム", 30)]), failing)


def test_every_finding_is_within_its_check_coverage():
    """에이전트가 낸 판정 항목은 모두 자기 검사의 대조 범위 안에 있다."""
    outside = [
        (report.bundle_id, f.check, [s.ref for s in f.sides])
        for report in reports()
        for f in report.findings
        if f.check not in covering(*(s.ref for s in f.sides))
    ]
    assert outside == []


def test_checks_left_out_of_the_final_evaluation_are_not_run():
    """PUSH 시각, 일정, 발송 인원은 12/11 사수 결정으로 최종 평가 범위에서 뺐다(향후 확장).

    재현 점수를 더 올리지 못하고 가린 정상 묶음을 잘못 막을 위험만 있어서다. check_bundle은 부르지 않고,
    평가는 그 쌍을 검사 없음으로 센다. 그 검사를 겨냥한 개발용 r10·r12·r13에도 그 검사의 항목이 없다.
    """
    left_out = {push.CHECK, schedule.CHECK, audience.CHECK}
    assert left_out.isdisjoint(CHECKS)
    assert left_out.isdisjoint(COVERAGE)
    llm = LlmClient("recorded", DEV / "responses")
    for stem in ("r10-push-time", "r12-schedule", "r13-audience"):
        report = check_bundle(load_bundle(DEV / f"dev-mock-{stem}.json"), llm)
        assert left_out.isdisjoint(f.check for f in report.findings), stem


@pytest.mark.parametrize(
    ("refs", "checks"),
    [
        pytest.param(
            (
                "notice[わんわんポップアイ/あなただけのセール].discount_pct",
                "event_settings[わんわんポップアイ/あなただけのセール].discount_pct",
            ),
            {"discount"},
            id="할인율 쌍",
        ),
        pytest.param(
            ("notice[開催期間].end_weekday", "notice[開催期間].end_date"),
            {"weekday"},
            id="요일 쌍",
        ),
        pytest.param(
            ("notice[開催期間].start_weekday", "entry_form[開催期間].start_date"),
            set(),
            id="문서가 다른 요일과 날짜",
        ),
        pytest.param(
            ("notice[開催期間].start_weekday", "notice[開催期間].end_date"),
            set(),
            id="시작 요일과 끝 날짜",
        ),
        pytest.param(
            ("notice[テストアイテム].recipe_no", "item_info[テストアイテム].recipe_no"),
            {"recipe_no"},
            id="레시피 번호 쌍",
        ),
        pytest.param(
            ("notice[テストアイテム].rarity", "item_info[テストアイテム].rarity"),
            {"rarity"},
            id="레어도 쌍",
        ),
        pytest.param(
            ("entry_form[応募期間].end_date", "event_settings[応募期間].end_date"),
            {"period"},
            id="기간 쌍",
        ),
        pytest.param(
            ("notice[開催期間].start_date", "notice[開催期間].end_date"),
            {"period"},
            id="기간의 시작과 끝",
        ),
        pytest.param(
            ("notice[開催期間].start_date", "entry_form[開催期間].end_date"),
            set(),
            id="문서가 다른 시작과 끝",
        ),
        pytest.param(
            ("notice[投稿ミッション].tag", "event_settings[投稿ミッション].tag"),
            {"tag"},
            id="태그 쌍",
        ),
        pytest.param(
            ("notice[応募期間].start_date", "event_settings[応募期間].end_date"),
            set(),
            id="시작 날짜와 설정의 끝 날짜",
        ),
        pytest.param(
            ("push[ほたる夜市].start_time", "event_settings[ほたる夜市].start_time"),
            set(),
            id="최종 평가 범위에서 뺀 PUSH 시각 쌍",
        ),
        pytest.param(
            ("notice[常設ガチャ].schedule", "event_settings[常設ガチャ].schedule"),
            set(),
            id="최종 평가 범위에서 뺀 일정 쌍",
        ),
        pytest.param(
            (
                "notice[任命メッセージ].audience_count",
                "audience_summary[任命メッセージ].audience_count",
            ),
            set(),
            id="최종 평가 범위에서 뺀 발송 인원 쌍",
        ),
        pytest.param(
            (
                "notice[任命メッセージ].audience_condition",
                "audience_summary[任命メッセージ].audience_condition",
            ),
            set(),
            id="아직 검사가 없는 항목(발송 조건의 뜻 대조)",
        ),
        pytest.param(
            (
                "event_settings[テストアイテム].price",
                "item_info[テストアイテム].list_price",
            ),
            {"price"},
            id="정가 쌍",
        ),
        pytest.param(
            (
                "event_settings[テストアイテム].replica_eligible",
                "item_info[テストアイテム].replica_eligible",
            ),
            {"replica"},
            id="레플리카 쌍",
        ),
        pytest.param(
            ("event_settings[テストアイテム].price", "item_info[テストアイテム].price"),
            set(),
            id="정가와 맞추지 않은 가격 쌍",
        ),
        pytest.param(
            ("event_settings[テストアイテム/テストセール].discount_pct",),
            {"discount"},
            id="확인 불가의 빠진 곳 하나",
        ),
        pytest.param(
            ("item_info[テストアイテム].rarity",),
            {"rarity"},
            id="레어도의 빠진 곳 하나",
        ),
        pytest.param(
            ("audience_summary[任命トーク].audience_condition",),
            set(),
            id="검사가 없는 빠진 곳 하나",
        ),
    ],
)
def test_covering(refs, checks):
    assert covering(*refs) == checks
