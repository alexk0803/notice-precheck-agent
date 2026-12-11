"""발송 인원 검사. LLM 없이 공지가 메시지를 보낸다고 적은 인원을 발송 대상 요약의 인원과 맞춘다."""

from pathlib import Path

from stub_llm import StubLlm, bundle, findings_of, pair

from agent import check_bundle, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"


def audience_bundle(notice, count, lang=None):
    made = bundle(notice, lang=lang)
    made["audience_summary"] = {"condition": "当選者", "count": count}
    return made


def run(made):
    stub = StubLlm()
    report = check_bundle(made, stub)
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


def test_two_counts_or_no_audience_summary_are_not_compared():
    two = "上位10名の方へ報酬メッセージを、上位100名の方へ参加賞メッセージをお送りします。"
    assert run(audience_bundle(two, 1200))[1] == []
    assert run(bundle("当選された20名の方へ任命メッセージをお送りします。"))[1] == []
