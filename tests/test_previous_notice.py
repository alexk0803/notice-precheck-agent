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


R08 = load_bundle(GOLDSET / "dev" / "dev-mock-r08-vip-perk.json")
R08_PRIVILEGES = (
    "■VIP特典\n・限定アバターフレーム\n・ログインボーナス2倍\n・専用ラウンジへの入室"
)
R08_PREVIOUS = "【VIP特典のご案内】\nVIP会員の方は、以下の特典をご利用いただけます。\n"
R08_NOTICE = "【VIP特典のご案内（再掲）】\nVIP特典の内容に変更はありません。\n"
SENTENCES = "【VIP特典】\n限定アイテムを受け取れます。専用ショップを利用できます。"


def r08_report(previous, notice):
    """VIP 특전 묶음(dev-mock-r08, LLM 호출 없음)의 이전 공지와 공지를 바꿔 검수한다."""
    made = copy.deepcopy(R08)
    made["previous_notice"]["ja"] = previous
    made["wording"]["notice"]["ja"] = notice
    return check_bundle(made, StubLlm())


@pytest.mark.parametrize(
    ("previous", "notice"),
    [
        pytest.param(
            "【VIP特典】\n・毎月の限定スタンプ\n・イベントへの先行参加\n"
            "対象期間：2026年1月1日～1月31日",
            "【VIP特典】\n・毎月の限定スタンプ\n・イベントへの先行参加\n"
            "対象期間：2026年2月1日～2月28日",
            id="목록 뒤 기간 줄만 다름",
        ),
        pytest.param(
            "【VIP特典】\n・毎月の限定スタンプ\n・イベントへの先行参加\n\n"
            "今後ともよろしくお願いいたします。",
            "【VIP特典】\n・毎月の限定スタンプ\n・イベントへの先行参加\n\n"
            "引き続きお楽しみください。",
            id="빈 줄 뒤 맺음말만 다름",
        ),
        pytest.param(
            SENTENCES + "\n\n今後ともよろしくお願いいたします。",
            SENTENCES + "\n\n引き続きお楽しみください。",
            id="문장형 특전 뒤 빈 줄과 맺음말",
        ),
        pytest.param(
            R08_PREVIOUS + R08_PRIVILEGES + "\n\n今後ともよろしくお願いいたします。",
            R08_NOTICE + R08_PRIVILEGES + "\n\n引き続きお楽しみください。",
            id="공지 끝 맺음말이 다름",
        ),
        pytest.param(
            R08_PREVIOUS
            + R08_PRIVILEGES
            + "\n\n今後とも「ポケコロ」をよろしくお願いいたします。",
            R08_NOTICE + R08_PRIVILEGES,
            id="이전 공지에만 맺음말",
        ),
        pytest.param(
            R08_PREVIOUS
            + R08_PRIVILEGES.replace(
                "■VIP特典\n",
                "■VIP特典\nVIP会員の方は以下の特典をご利用いただけます。\n",
            ),
            R08_NOTICE
            + R08_PRIVILEGES.replace(
                "■VIP特典\n", "■VIP特典\n引き続き、下記の特典がご利用いただけます。\n"
            ),
            id="특전 머리말 아래 안내 문장",
        ),
        pytest.param(
            "【VIP特典】以下のとおりです\n・限定アバターフレーム\n・専用ラウンジへの入室",
            "【VIP特典】\n・限定アバターフレーム\n・専用ラウンジへの入室",
            id="머리말과 같은 줄의 글",
        ),
        pytest.param(
            R08_PREVIOUS
            + R08_PRIVILEGES.replace(
                "■VIP特典\n", "■VIP特典\n詳細は後日お知らせします。\n"
            ),
            R08_NOTICE + R08_PRIVILEGES,
            id="예고의 詳細は後日",
        ),
        pytest.param(
            R08_PREVIOUS
            + R08_PRIVILEGES
            + "\n＊特典内容は予告なく変更になる場合があります。",
            R08_NOTICE + R08_PRIVILEGES,
            id="※가 아닌 ＊ 주의",
        ),
        pytest.param(
            "■VIP特典\n・壁紙\n・称号",
            "■VIP特典\n・壁紙\n\n・称号",
            id="이번 공지 목록 가운데 빈 줄",
        ),
        pytest.param(
            "■VIP特典\n壁紙・称号・ボイス",
            "■VIP特典\n壁紙／称号／ボイス",
            id="짧은 항목을 ・로 이음",
        ),
        pytest.param(
            "【VIP特典のご案内】\n■VIP特典\n壁紙，称号，ボイス",
            "【VIP特典のご案内】\n■VIP特典\n壁紙、称号、ボイス",
            id="짧은 항목을 ，로 이음",
        ),
        pytest.param(
            "■VIP特典\n✓壁紙\n▼称号",
            "■VIP特典\n・壁紙\n・称号",
            id="✓·▼ 글머리",
        ),
        pytest.param(
            "■VIP特典\n一、壁紙\n二、称号",
            "■VIP特典\n・壁紙\n・称号",
            id="한자 번호",
        ),
        pytest.param(
            "■VIP特典\n特典1：壁紙\n特典2：称号",
            "■VIP特典\n・壁紙\n・称号",
            id="특전 번호 꼬리표",
        ),
    ],
)
def test_same_privileges_around_other_lines_are_not_flagged(previous, notice):
    report = r08_report(previous, notice)
    assert flagged(report) == []
    assert report.verdict == "releasable"


@pytest.mark.parametrize(
    ("previous", "notice", "lang"),
    [
        pytest.param(
            R08_PREVIOUS + R08_PRIVILEGES,
            R08_NOTICE + R08_PRIVILEGES.replace("ボーナス2倍", "ボーナスが2倍"),
            None,
            id="조사를 더함",
        ),
        pytest.param(
            R08_PREVIOUS + R08_PRIVILEGES,
            R08_NOTICE + R08_PRIVILEGES.replace("2倍", "二倍"),
            None,
            id="한자 숫자",
        ),
        pytest.param(
            R08_PREVIOUS + R08_PRIVILEGES,
            R08_NOTICE
            + R08_PRIVILEGES.replace("ラウンジへの入室", "ラウンジに入室できます"),
            None,
            id="말을 바꿈",
        ),
        pytest.param(
            "【VIP特典】\n限定アイテムを受け取れます。専用ショップを利用できます。"
            "イベント先行参加ができます。",
            "【VIP特典】\n限定アイテムを受け取ることができます。専用ショップを利用できます。"
            "イベント先行参加ができます。",
            None,
            id="문장형 말끝",
        ),
        pytest.param(
            "■VIP 혜택\n・한정 스탬프\n・로그인 보너스 2배",
            "■VIP 혜택\n・한정 스탬프\n・로그인 보너스가 2배",
            "ko",
            id="한국어 조사",
        ),
        pytest.param(
            "【秋のおでかけイベント】\n■参加特典\n・「秋のスタンプ」\n・ルーム壁紙「月の夜」",
            "【冬のおでかけイベント】\n■参加特典\n・「冬のスタンプ」\n・ルーム壁紙「雪の夜」",
            None,
            id="회차마다 바뀌는 참가 특전",
        ),
    ],
)
def test_privilege_written_a_little_differently_is_a_warning(previous, notice, lang):
    """빠진 항목마다 이전 항목과 짝이 없는 이번 항목 가운데 비슷한 것이 있으면 표기가 바뀐 것일 수 있다.
    출고는 막지 않고 경고로 알린다."""
    if lang == "ko":
        made = copy.deepcopy(R08)
        made["lang"] = "ko"
        made["previous_notice"] = {"ko": previous}
        made["wording"]["notice"] = {"ko": notice}
        report = check_bundle(made, StubLlm())
    else:
        report = r08_report(previous, notice)
    [finding] = flagged(report)
    assert finding.status == "warning"
    assert report.verdict == "releasable"


def test_dropped_privilege_beside_an_unrelated_new_one_is_still_critical():
    """새로 더한 특전이 빠진 특전과 비슷하지 않으면 그대로 치명적이다."""
    report = r08_report(
        R08_PREVIOUS + R08_PRIVILEGES,
        R08_NOTICE
        + R08_PRIVILEGES.replace("・ログインボーナス2倍", "・限定ボイスの配信"),
    )
    [finding] = flagged(report)
    assert finding.status == "critical"
    assert "ログインボーナス2倍" in finding.reason


def test_dropped_item_after_a_blank_line_in_previous_list_is_still_critical():
    """이전 공지 목록 가운데 빈 줄이 있어도 뒤의 글머리표 항목은 같은 특전이다."""
    report = r08_report("■VIP特典\n・壁紙\n\n・称号", "■VIP特典\n・壁紙")
    [finding] = flagged(report)
    assert finding.status == "critical"
    assert finding.reason.endswith("称号")


def test_short_items_joined_by_dot_are_still_checked_one_by_one():
    report = r08_report("■VIP特典\n壁紙・称号・ボイス", "■VIP特典\n壁紙／称号")
    [finding] = flagged(report)
    assert finding.status == "critical"
