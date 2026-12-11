"""PUSH 시각 검사. LLM 없이 PUSH 문구의 진행 중 표현을 PUSH 발송 시각, 설정 기간의 시작과 맞춘다.

최종 평가 범위에서 뺀 검사라(12/11 사수 결정, 향후 확장) check_bundle은 부르지 않는다. 시험은 이 검사를
CHECKS에 넣어 묶음 전체를 돌린다(stub_llm.check_with).
"""

from pathlib import Path

from stub_llm import StubLlm, bundle, check_with, findings_of, pair

from agent import LlmClient, load_bundle
from agent.push import CHECK, check_push_time

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
START = "2027-06-18T18:00:00+09:00"
END = "2027-06-20T23:59:00+09:00"


def push_bundle(push, *sends, period=(START, END), lang=None):
    """공지와 PUSH 문구, 설정 일정이 있는 묶음. sends는 (일정 이름, 일시)의 목록이다."""
    made = bundle("【ほたる夜市 開催】", period=period, lang=lang, push=push)
    made["event_name"] = "ほたる夜市"
    made["event_settings"]["schedule"] = [
        {"label": label, "at": at} for label, at in sends
    ]
    return made


def run(made):
    stub = StubLlm()
    report = check_with(CHECK, check_push_time, made, stub)
    assert stub.calls == 0
    return report, findings_of(report, "push_time")


def test_push_saying_in_progress_before_the_start_is_critical():
    """개발용 r10: PUSH는 12:00에 '開催中'이라고 보내는데 이벤트는 18:00에 시작한다."""
    report, [finding] = run(load_bundle(DEV / "dev-mock-r10-push-time.json"))
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("push[ほたる夜市].start_time", "12:00"),
        ("event_settings[ほたる夜市].start_time", "18:00"),
    }
    assert finding.sides[0].quote == "ほたる夜市、ただいま開催中！屋台をのぞいてみてね"
    assert finding.sides[1].quote == "event_settings.period.start"
    assert finding.reason == (
        "PUSH는 2027-06-18 12:00에 보내는데 이벤트 시작은 2027-06-18 18:00이라, "
        "진행 중이라는 문구와 맞지 않음"
    )


def test_push_sent_after_the_start_is_a_match():
    """개발용 n06: PUSH를 시작 뒤 19:00에 보내므로 진행 중이라고 해도 맞다.

    n06은 할인율과 해금 조건을 LLM이 뽑아서 저장된 응답으로 돌린다. PUSH 시각 검사는 LLM을 쓰지 않는다.
    """
    llm = LlmClient("recorded", DEV / "responses")
    n06 = load_bundle(DEV / "dev-mock-n06-condition-push.json")
    report = check_with(CHECK, check_push_time, n06, llm)
    [finding] = findings_of(report, "push_time")
    assert report.verdict == "releasable"
    assert finding.status == "match"
    assert pair(finding) == {
        ("push[ひまわり広場ミニゲーム].start_time", "19:00"),
        ("event_settings[ひまわり広場ミニゲーム].start_time", "18:00"),
    }


def test_push_sent_at_the_start_is_a_match():
    """시작 시각에 정확히 보내면 이벤트는 이미 열려 있어 진행 중이라고 해도 맞다."""
    report, [finding] = run(
        push_bundle("ほたる夜市、ただいま開催中！", ("PUSH配信", START))
    )
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_push_saying_kaisai_shite_imasu_before_the_start_is_critical():
    report, [finding] = run(
        push_bundle(
            "ほたる夜市を開催しています。屋台をのぞいてみてね",
            ("PUSH配信", "2027-06-18T12:00:00+09:00"),
        )
    )
    assert report.verdict == "blocked"
    assert finding.status == "critical"


def test_push_about_something_else_in_progress_and_the_event_starting_later_is_not_compared():
    """다른 일이 진행 중이라면서 이 이벤트는 앞으로 시작한다고(から·スタート·부터) 말하는 PUSH는 맞추지 않는다."""
    noon = "2027-06-18T12:00:00+09:00"
    for push, label, lang in (
        ("ログインボーナス実施中！ほたる夜市は今夜18時スタート", "PUSH配信", None),
        (
            "現在、復刻イベントを開催しています。ほたる夜市は18時から！",
            "PUSH配信",
            None,
        ),
        ("출석 이벤트 진행 중! 반딧불 야시장은 오늘 18시부터", "PUSH 발송", "ko"),
    ):
        report, found = run(push_bundle(push, (label, noon), lang=lang))
        assert found == [], push
        assert report.verdict == "releasable", push


def test_push_sent_on_an_earlier_day_shows_the_dates():
    made = push_bundle(
        "ほたる夜市、開催中です。", ("PUSH配信", "2027-06-17T20:00:00+09:00")
    )
    _, [finding] = run(made)
    assert finding.status == "critical"
    assert pair(finding) == {
        ("push[ほたる夜市].start_time", "2027-06-17 20:00"),
        ("event_settings[ほたる夜市].start_time", "2027-06-18 18:00"),
    }


def test_korean_push_saying_in_progress_before_the_start_is_critical():
    made = push_bundle(
        "반딧불 야시장, 지금 진행 중! 포장마차를 둘러봐요",
        ("PUSH 발송", "2027-06-18T12:00:00+09:00"),
        lang="ko",
    )
    report, [finding] = run(made)
    assert report.verdict == "blocked"
    assert finding.status == "critical"


def test_push_that_does_not_say_in_progress_is_not_compared():
    """앞으로 열린다는 말(まもなく開催), 기간을 뜻하는 開催中は·開催中の는 진행 중이라는 말이 아니다."""
    early = ("PUSH配信", "2027-06-18T12:00:00+09:00")
    for push in (
        "ほたる夜市、まもなく開催！",
        "今夜18時からほたる夜市！開催中はログインでプレゼント",
        "開催中のイベントをチェックしてね",
        "지금 진행 중인 이벤트를 확인해요",
    ):
        report, found = run(push_bundle(push, early))
        assert found == [], push
        assert report.verdict == "releasable", push


def test_push_about_something_before_the_event_is_not_compared():
    """사전 등록·예약처럼 이벤트 전의 일이 진행 중이라는 PUSH는 이벤트 시작과 맞추지 않는다."""
    made = push_bundle(
        "ほたる夜市の事前登録キャンペーン実施中！",
        ("PUSH配信", "2027-06-18T12:00:00+09:00"),
    )
    report, found = run(made)
    assert found == []
    assert report.verdict == "releasable"


def test_without_one_push_send_or_a_period_nothing_is_compared():
    """보내는 시각을 하나로 정할 수 없거나 이벤트 시작이 없으면 아무것도 내지 않는다."""
    push = "ほたる夜市、ただいま開催中！"
    noon = ("PUSH配信", "2027-06-18T12:00:00+09:00")
    evening = ("PUSH配信（再送）", "2027-06-18T19:00:00+09:00")
    for made in (
        push_bundle(push),
        push_bundle(push, ("常設ガチャ", "2027-06-18T12:00:00+09:00")),
        push_bundle(push, noon, evening),
        push_bundle(push, noon, period=None),
    ):
        report, found = run(made)
        assert found == []
        assert report.verdict == "releasable"
