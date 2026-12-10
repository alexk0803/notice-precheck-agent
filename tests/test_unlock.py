"""해금 조건 검사. 모델이 뽑은 조건을 코드가 설정과 대조한다."""

import pytest
from stub_llm import StubLlm, bundle, findings_of, pair

from agent import LlmError, check_bundle

NOTICE = "■交換条件\n特別メニューは、ランク20以上の方が交換できます。"


def menu_bundle(notice=NOTICE, condition="ランク10以上"):
    made = bundle(notice)
    made["event_settings"]["unlock_conditions"] = [
        {"target": "特別メニュー", "condition": condition}
    ]
    return made


def said(condition, evidence="特別メニューは、ランク20以上の方が交換できます。"):
    return {
        "conditions": [
            {"target": "特別メニュー", "condition": condition, "evidence": evidence}
        ]
    }


def run(made, reply):
    report = check_bundle(made, StubLlm(reply))
    return report, findings_of(report, "unlock_condition")


def test_different_condition_is_critical_and_blocked():
    report, [finding] = run(menu_bundle(), said("ランク20以上"))
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("notice[特別メニュー].unlock_condition", "ランク20以上"),
        ("event_settings[特別メニュー].unlock_condition", "ランク10以上"),
    }
    assert finding.reason == "공지는 「ランク20以上」, 설정은 「ランク10以上」"
    assert finding.sides[0].quote == "特別メニューは、ランク20以上の方が交換できます。"
    assert finding.sides[1].quote == "event_settings.unlock_conditions[0].condition"


def test_same_condition_is_match_even_with_fullwidth_digits():
    report, [finding] = run(
        menu_bundle(condition="ランク２０以上"), said("ランク20以上")
    )
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_evidence_not_in_notice_falls_back_to_the_condition():
    _, [finding] = run(menu_bundle(), said("ランク20以上", evidence="作り話"))
    assert finding.status == "critical"
    assert finding.sides[0].quote == "ランク20以上"


@pytest.mark.parametrize(
    "reply, reason",
    [
        (said(None, None), "공지에서 이 대상의 조건을 찾지 못함"),
        (said("ランク30以上"), "뽑은 조건 「ランク30以上」이 공지 원문에 없음"),
    ],
    ids=["조건 없음", "원문에 없는 조건"],
)
def test_unusable_extraction_is_unverifiable(reply, reason):
    report, [finding] = run(menu_bundle(), reply)
    assert report.verdict == "blocked"
    assert (finding.status, finding.stage, finding.reason) == (
        "unverifiable",
        "extract",
        reason,
    )
    assert finding.sides[0].value is None


def test_notice_without_the_target_makes_no_finding():
    report, found = run(
        menu_bundle(notice="新しいイベントのお知らせ"), said(None, None)
    )
    assert found == []
    assert report.verdict == "releasable"


@pytest.mark.parametrize(
    "reply",
    [LlmError("모델 연결 실패"), {"claims": []}],
    ids=["호출 실패", "모양이 다름"],
)
def test_failed_call_is_unverifiable_per_setting_row(reply):
    report, [finding] = run(menu_bundle(), reply)
    assert report.verdict == "blocked"
    assert (finding.status, finding.stage) == ("unverifiable", "call")


def test_no_unlock_settings_means_no_call():
    report = check_bundle(
        bundle("特別メニューはランク20以上の方が交換できます。"), StubLlm()
    )
    assert findings_of(report, "unlock_condition") == []


def test_call_names_targets_but_not_configured_conditions():
    """설정 값을 보내면 모델이 공지 대신 설정을 따라 쓸 수 있다."""
    sent = []

    class Spy(StubLlm):
        def extract(self, instruction, text):
            sent.append(instruction)
            return super().extract(instruction, text)

    check_bundle(menu_bundle(), Spy(said("ランク20以上")))
    [text] = sent
    assert "特別メニュー" in text
    assert "ランク10以上" not in text
