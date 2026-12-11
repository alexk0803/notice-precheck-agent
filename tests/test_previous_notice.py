"""이전 공지 대조(2층, FR-10). 같은 머리말 아래 이전 공지에 있던 항목이 이번 공지에서 빠지면 치명적이다."""

from pathlib import Path

import pytest
from stub_llm import StubLlm, bundle, findings_of, pair

from agent import check_bundle, load_bundle

GOLDSET = Path(__file__).resolve().parent.parent / "goldset"


def report_of(notice, previous, lang=None):
    made = bundle(notice, lang=lang)
    if previous is not None:
        made["previous_notice"] = (
            {"ko": previous} if lang == "ko" else {"ja": previous, "ko": "-"}
        )
    return check_bundle(made, StubLlm())


def test_item_dropped_from_bulleted_list_is_critical():
    report = check_bundle(
        load_bundle(GOLDSET / "dev" / "dev-mock-r08-vip-perk.json"), StubLlm()
    )
    assert report.verdict == "blocked"
    [finding] = findings_of(report, "previous_notice")
    assert finding.status == "critical"
    assert finding.method == "code"
    assert pair(finding) == {
        ("notice[VIP特典].privilege", "限定アバターフレーム／専用ラウンジへの入室"),
        (
            "previous_notice[VIP特典].privilege",
            "限定アバターフレーム／ログインボーナス2倍／専用ラウンジへの入室",
        ),
    }
    assert "ログインボーナス2倍" in finding.reason


def test_sentences_dropped_under_bracket_heading_are_critical():
    report = check_bundle(
        load_bundle(GOLDSET / "repro" / "repro-2026-02-02-vip-privilege.json"),
        StubLlm(),
    )
    assert report.verdict == "blocked"
    [finding] = findings_of(report, "previous_notice")
    assert finding.status == "critical"
    assert pair(finding) == {
        ("notice[VIP特典].privilege", "限定アイテムを受け取れます"),
        (
            "previous_notice[VIP特典].privilege",
            "限定アイテムを受け取れます／専用ショップを利用できます／イベント先行参加ができます",
        ),
    }


@pytest.mark.parametrize(
    ("notice", "previous"),
    [
        pytest.param(
            "■VIP特典\n・ルーム装飾枠＋１０\n・限定スタンプ",
            "■VIP特典\n・限定スタンプ\n・ルーム装飾枠+10",
            id="순서와 전각·반각만 다름",
        ),
        pytest.param(
            "【VIP特典】\n限定スタンプ／先行参加／新しい特典",
            "【VIP特典】\n限定スタンプ／先行参加",
            id="항목이 늘어남",
        ),
    ],
)
def test_nothing_dropped_is_match(notice, previous):
    report = report_of(notice, previous)
    assert report.verdict == "releasable"
    [finding] = findings_of(report, "previous_notice")
    assert finding.status == "match"


@pytest.mark.parametrize(
    ("notice", "previous"),
    [
        pytest.param(
            "【VIP特典のご案内（再掲）】\n内容に変更はありません。",
            "【VIP特典のご案内】\nVIP会員の方は、以下の特典をご利用いただけます。",
            id="머리말이 다름",
        ),
        pytest.param(
            "■VIP特典\n・限定スタンプ",
            "VIP特典\n1. 限定スタンプ\n2. 先行参加",
            id="이전 공지에 머리말 표시가 없음",
        ),
    ],
)
def test_sections_without_the_same_heading_are_not_compared(notice, previous):
    report = report_of(notice, previous)
    assert findings_of(report, "previous_notice") == []


def test_no_previous_notice_makes_no_finding():
    assert (
        findings_of(report_of("■VIP特典\n・限定スタンプ", None), "previous_notice")
        == []
    )


def test_korean_original_is_compared():
    report = report_of(
        "■VIP 특전\n・한정 아바타 프레임",
        "■VIP 특전\n・한정 아바타 프레임\n・로그인 보너스 2배",
        lang="ko",
    )
    [finding] = findings_of(report, "previous_notice")
    assert finding.status == "critical"
    assert finding.sides[0].ref == "notice[VIP 특전].privilege"
