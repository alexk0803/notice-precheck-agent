"""발송 인원 검사. LLM 없이 공지가 메시지를 보낸다고 적은 인원을 발송 대상 요약의 인원과 맞춘다.

최종 평가 범위에서 뺀 검사라(12/11 사수 결정, 향후 확장) check_bundle은 부르지 않는다. 시험은 이 검사를
CHECKS에 넣어 묶음 전체를 돌린다(stub_llm.check_with).
"""

from pathlib import Path

from stub_llm import StubLlm, bundle, check_with, findings_of, pair

from agent import audience, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"


def audience_bundle(notice, count, lang=None):
    made = bundle(notice, lang=lang)
    made["audience_summary"] = {"condition": "当選者", "count": count}
    return made


def run(made):
    stub = StubLlm()
    report = check_with(audience.CHECK, audience.check_audience_count, made, stub)
    assert stub.calls == 0
    return report, findings_of(report, "audience_count")


def test_notice_count_different_from_the_audience_is_critical():
    """개발용 r13: 공지는 당첨된 20명에게 보낸다는데 발송 대상은 1200명이다."""
    report, [finding] = run(load_bundle(DEV / "dev-mock-r13-audience.json"))
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("notice[任命メッセージ].audience_count", 20),
        ("audience_summary[任命メッセージ].audience_count", 1200),
    }
    assert finding.sides[0].quote == "20名の方へ任命メッセージをお送り"
    assert finding.sides[1].quote == "audience_summary.count"
    assert finding.reason == "공지의 발송 인원은 20명, 발송 대상 요약은 1200명"


def test_same_count_is_a_match():
    notice = "当選された20名の方へ任命メッセージをお送りします。"
    report, [finding] = run(audience_bundle(notice, 20))
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_korean_count_different_from_the_audience_is_critical():
    notice = "엄정한 심사 결과, 당첨된 20명에게 임명 메시지를 보내 드립니다."
    report, [finding] = run(audience_bundle(notice, 1200, lang="ko"))
    assert report.verdict == "blocked"
    assert pair(finding) == {
        ("notice[임명 메시지].audience_count", 20),
        ("audience_summary[임명 메시지].audience_count", 1200),
    }


def test_count_that_is_not_who_gets_this_message_is_not_compared():
    """경품 인원, 나중에 따로 보내는 메시지, 이미 보낸 메시지, 인원 없는 대상은 이 메시지의 발송 인원이 아니다."""
    for notice in (
        "抽選で20名様に限定アイテムをお届けします。",
        "ランキング上位100名の方へ、後日報酬メッセージをお送りします。",
        "ランキング上位100名の方へ報酬メッセージをお送りしました。",
        "上位100名の方に報酬メッセージを配信いたしました。",
        "このお知らせはVIP会員の方にお送りしています。",
        "公認モデルに任命された皆さまへ：任命トークをお届けします。",
    ):
        report, found = run(audience_bundle(notice, 1200))
        assert found == [], notice
        assert report.verdict == "releasable", notice
    korean = "상위 100명에게 보상 메시지를 보내 드렸습니다."
    report, found = run(audience_bundle(korean, 1200, lang="ko"))
    assert found == []


def test_message_sent_separately_to_the_winners_is_not_compared():
    """당첨자에게는 따로(別途·個別に·별도로) 메시지를 보낸다는 말은 응모자 전원에게 가는 이 공지의 발송 인원이 아니다."""
    for notice in (
        "ご応募ありがとうございました。当選された20名の方へは、別途任命メッセージをお送りします。",
        "ご応募ありがとうございました。当選された20名の方には個別にメッセージをお送りします。",
    ):
        report, found = run(audience_bundle(notice, 1200))
        assert found == [], notice
        assert report.verdict == "releasable", notice
    korean = "응모해 주셔서 감사합니다. 당첨된 20명에게는 별도로 임명 메시지를 보내 드립니다."
    report, found = run(audience_bundle(korean, 1200, lang="ko"))
    assert found == []
    assert report.verdict == "releasable"


def test_rough_count_or_finished_sending_is_not_compared():
    """約·약처럼 어림으로 적은 인원과 발송 완료했다는 말은 발송 대상 요약의 인원과 맞추지 않는다."""
    report, found = run(audience_bundle("約3000名の方へお知らせをお送りします。", 3124))
    assert found == []
    assert report.verdict == "releasable"
    for korean in (
        "약 3000명에게 이벤트 안내를 보내 드립니다.",
        "상위 100명에게 보상 메시지를 발송 완료했습니다.",
    ):
        report, found = run(audience_bundle(korean, 3124, lang="ko"))
        assert found == [], korean
        assert report.verdict == "releasable", korean


def test_message_name_leaves_out_particles():
    """대상 이름은 메시지 이름만이다. 20名へのメッセージ의 の, 20명에게는의 는은 넣지 않는다."""
    _, [finding] = run(
        audience_bundle("当選者20名へのメッセージをお送りします。", 1200)
    )
    assert finding.status == "critical"
    assert finding.sides[0].ref == "notice[メッセージ].audience_count"
    korean = "당첨된 20명에게는 임명 메시지를 보내 드립니다."
    _, [finding] = run(audience_bundle(korean, 1200, lang="ko"))
    assert finding.status == "critical"
    assert finding.sides[0].ref == "notice[임명 메시지].audience_count"


def test_two_counts_or_no_audience_summary_are_not_compared():
    two = "上位10名の方へ報酬メッセージを、上位100名の方へ参加賞メッセージをお送りします。"
    assert run(audience_bundle(two, 1200))[1] == []
    two_lines = (
        "上位10名の方へ報酬メッセージをお送りします。\n"
        "上位100名の方へ参加賞メッセージをお送りします。"
    )
    assert run(audience_bundle(two_lines, 1200))[1] == []
    assert run(bundle("当選された20名の方へ任命メッセージをお送りします。"))[1] == []
