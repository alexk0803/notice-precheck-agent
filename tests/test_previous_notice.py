"""이전 공지 대조(FR-10). 같은 특전 머리말 아래 이전 공지에 있던 항목이 이번 공지에서 빠지면 치명적이다."""

import copy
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


N10 = load_bundle(GOLDSET / "dev" / "dev-mock-n10-vip-audience.json")
N10_NOTICE = N10["wording"]["notice"]["ja"]
PRIVILEGES = "・毎月の限定スタンプ\n・イベントへの先行参加\n・ルーム装飾枠+10"


def n10_report(previous, notice=N10_NOTICE):
    """VIP 발송 묶음(dev-mock-n10, LLM 호출 없음)의 이전 공지와 공지를 바꿔 검수한다."""
    made = copy.deepcopy(N10)
    made["previous_notice"]["ja"] = previous
    made["wording"]["notice"]["ja"] = notice
    return check_bundle(made, StubLlm())


def flagged(report):
    return [f for f in findings_of(report, "previous_notice") if f.status != "match"]


@pytest.mark.parametrize(
    ("previous", "notice"),
    [
        pytest.param(
            "【VIP特典のご案内】\nVIP会員の皆さまに、今月の特典をお知らせします。\n■VIP特典\n"
            + PRIVILEGES,
            N10_NOTICE,
            id="특전 칸이 아닌 머리말 아래 안내 문장만 다름",
        ),
        pytest.param(
            "【お知らせ】11月のVIP特典について\n■VIP特典\n" + PRIVILEGES,
            N10_NOTICE.replace(
                "【VIP特典のご案内】", "【お知らせ】12月のVIP特典について"
            ),
            id="머리말 줄의 꼬리표 글만 다름",
        ),
        pytest.param(
            "■VIP特典\n" + PRIVILEGES + "\n【対象期間】\n11/1～11/30",
            N10_NOTICE + "\n【対象期間】\n12/1～12/31",
            id="기간 머리말 아래 날짜만 다름",
        ),
        pytest.param(
            "■VIP特典\n"
            + PRIVILEGES
            + "\n※特典内容は予告なく変更となる場合があります。",
            N10_NOTICE,
            id="이전 공지에만 ※ 주의",
        ),
        pytest.param(
            "■VIP特典\n毎月の限定スタンプ、イベントへの先行参加、ルーム装飾枠+10",
            N10_NOTICE,
            id="이전 공지가 、로 이음",
        ),
        pytest.param(
            "■VIP特典\n・毎月の限定スタンプ、イベントへの先行参加\n・ルーム装飾枠+10",
            N10_NOTICE,
            id="두 항목만 、로 한 줄",
        ),
        pytest.param(
            "■VIP特典\n●毎月の限定スタンプ\n●イベントへの先行参加\n●ルーム装飾枠+10",
            N10_NOTICE,
            id="● 글머리",
        ),
        pytest.param(
            "■VIP特典\n①毎月の限定スタンプ\n②イベントへの先行参加\n③ルーム装飾枠+10",
            N10_NOTICE,
            id="원문자 번호",
        ),
        pytest.param(
            "■VIP特典\n(1)毎月の限定スタンプ\n(2)イベントへの先行参加\n（3）ルーム装飾枠+10",
            N10_NOTICE,
            id="괄호 번호",
        ),
        pytest.param(
            "■VIP特典\n・「毎月の限定スタンプ」\n・「イベントへの先行参加」\n・『ルーム装飾枠+10』",
            N10_NOTICE,
            id="이전 공지가 항목을 「」로 감쌈",
        ),
        pytest.param(
            "■VIP特典\n" + PRIVILEGES,
            N10_NOTICE.replace("・毎月の限定スタンプ", "・「毎月の限定スタンプ」"),
            id="이번 공지가 항목을 「」로 감쌈",
        ),
        pytest.param(
            "■VIP特典\n・毎月の限定スタンプがもらえます\n・イベントへの先行参加ができます\n"
            "・ルーム装飾枠＋１０",
            N10_NOTICE,
            id="항목 말끝만 다름",
        ),
        pytest.param(
            "【VIP特典】\n" + PRIVILEGES,
            "【VIP特典】\nこのお知らせはVIP会員の方にお送りしています。\n"
            "■毎月の限定スタンプ\n■イベントへの先行参加\n■ルーム装飾枠＋１０",
            id="이번 공지가 ■를 글머리표로 씀",
        ),
        pytest.param(
            "■VIP特典\n" + PRIVILEGES + "（1～3か月目）",
            N10_NOTICE.replace(
                "ルーム装飾枠＋１０", "ルーム装飾枠＋１０（1〜3か月目）"
            ),
            id="물결표 코드 포인트만 다름",
        ),
    ],
)
def test_same_privileges_written_differently_are_not_flagged(previous, notice):
    report = n10_report(previous, notice)
    assert flagged(report) == []
    assert report.verdict == "releasable"


@pytest.mark.parametrize(
    "previous",
    [
        pytest.param(
            "■VIP特典\n毎月の限定スタンプ、イベントへの先行参加、ルーム装飾枠+10、限定ボイス",
            id="、로 이은 항목",
        ),
        pytest.param(
            "■VIP特典\n①毎月の限定スタンプ\n②限定ボイス\n※変更となる場合があります。",
            id="원문자 번호와 ※ 주의",
        ),
    ],
)
def test_dropped_privilege_written_differently_is_still_critical(previous):
    report = n10_report(previous)
    [finding] = flagged(report)
    assert finding.status == "critical"
    assert finding.reason.endswith("限定ボイス")
