"""일정 검사. LLM 없이 문구가 일정 이름과 함께 적은 날짜·시각을 설정의 같은 이름 일정과 맞춘다.

최종 평가 범위에서 뺀 검사라(12/11 사수 결정, 향후 확장) check_bundle은 부르지 않는다. 시험은 이 검사를
CHECKS에 넣어 묶음 전체를 돌린다(stub_llm.check_with).
"""

from pathlib import Path

from stub_llm import StubLlm, bundle, check_with, findings_of, pair

from agent import load_bundle, schedule

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
PERIOD = ("2027-03-01T15:00:00+09:00", "2027-03-15T14:59:00+09:00")


def schedule_bundle(notice, *entries, period=PERIOD, lang=None):
    """공지와 설정 일정이 있는 묶음. entries는 (일정 이름, 일시)의 목록이다."""
    made = bundle(notice, period=period, lang=lang)
    made["event_settings"]["schedule"] = [
        {"label": label, "at": at} for label, at in entries
    ]
    return made


def run(made):
    stub = StubLlm()
    report = check_with(schedule.CHECK, schedule.check_schedule, made, stub)
    assert stub.calls == 0
    return report, findings_of(report, "schedule")


def test_notice_switch_time_different_from_the_schedule_is_critical():
    """개발용 r12: 공지는 3/15 15:00에 상설로 바뀐다는데 설정 일정은 4/15 15:00이다."""
    report, [finding] = run(load_bundle(DEV / "dev-mock-r12-schedule.json"))
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("notice[常設ガチャ].schedule", "2027-03-15T15:00:00+09:00"),
        ("event_settings[常設ガチャ].schedule", "2027-04-15T15:00:00+09:00"),
    }
    assert finding.sides[0].quote == "※3/15(月)15:00以降は常設ガチャに移ります"
    assert finding.sides[1].quote == "event_settings.schedule[0].at"
    assert finding.reason == (
        "「常設ガチャ」 일정이 문구는 2027-03-15 15:00, 설정은 2027-04-15 15:00"
    )


def test_notice_switch_time_same_as_the_schedule_is_a_match():
    """개발용 n09: 공지와 설정 일정이 6/15 15:00으로 같다."""
    report, [finding] = run(load_bundle(DEV / "dev-mock-n09-schedule-replica.json"))
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_date_without_time_is_compared_by_date():
    notice = "「星空のティールーム」は3/4から常設ガチャになります。"
    same = schedule_bundle(notice, ("星空のティールーム", "2027-03-04T00:00:00+09:00"))
    report, [finding] = run(same)
    assert report.verdict == "releasable"
    assert finding.status == "match"

    other = schedule_bundle(notice, ("星空のティールーム", "2027-03-05T00:00:00+09:00"))
    report, [finding] = run(other)
    assert report.verdict == "blocked"
    assert pair(finding) == {
        ("notice[星空のティールーム].schedule", "2027-03-04"),
        ("event_settings[星空のティールーム].schedule", "2027-03-05T00:00:00+09:00"),
    }


def test_minutes_are_compared_too():
    notice = "※3/15(月)15:30以降は常設ガチャに移ります。"
    report, [finding] = run(
        schedule_bundle(notice, ("常設ガチャ", "2027-03-15T15:00:00+09:00"))
    )
    assert report.verdict == "blocked"
    assert finding.sides[0].value == "2027-03-15T15:30:00+09:00"


def test_year_is_read_near_the_schedule():
    """연도 없는 날짜는 그 일정의 일시에 가까운 해로 읽는다. 기간에서 반년 넘게 떨어진 일정도 같은 해다."""
    notice = "※9/15以降は常設ガチャに移ります。"
    report, [finding] = run(
        schedule_bundle(notice, ("常設ガチャ", "2027-09-15T15:00:00+09:00"))
    )
    assert report.verdict == "releasable"
    assert finding.status == "match"
    assert finding.sides[0].value == "2027-09-15"


def test_sentence_that_restates_the_period_start_or_end_is_not_compared():
    """일정 이름이 든 문장의 시점이 설정 기간의 시작이나 끝과 같고 일정과 다르면 개최 기간을 적은 것일 수 있어 맞추지 않는다.

    가챠 공지 첫 문장(「あじさいガチャ」は3/1から開催)처럼 일정 이름과 기간의 시작·끝이 한 문장에 흔히 함께 나온다.
    """
    switch = ("常設ガチャ", "2027-03-15T15:00:00+09:00")
    report, [finding] = run(
        schedule_bundle("※3/15(月)以降は常設ガチャに移ります。", switch)
    )
    assert finding.status == "match", "기간 끝 날짜와 같아도 일정 날짜와 같으면 일치다"
    ends_at_switch = (PERIOD[0], "2027-03-15T15:00:00+09:00")
    report, [finding] = run(
        schedule_bundle(
            "※3/15(月)15:00以降は常設ガチャに移ります。", switch, period=ends_at_switch
        )
    )
    assert finding.status == "match", "기간 끝 시각과 같아도 일정과 같으면 일치다"
    for notice, entries, period in (
        ("3/1(月)15:00から開催、終了後は常設ガチャへ移ります。", [switch], PERIOD),
        (
            "「あじさいガチャ」は3/1(月)15:00から開催！",
            [("あじさいガチャ", "2027-03-15T15:00:00+09:00")],
            PERIOD,
        ),
        ("常設ガチャのラインナップは3/1(月)に更新しました。", [switch], PERIOD),
        (
            "期間限定ガチャは3/15(月)14:59に終了し、常設ガチャに移ります。",
            [switch],
            PERIOD,
        ),
        (
            "「星空のティールーム」は2/18(木)から開催中です。",
            [("星空のティールーム", "2027-03-04T00:00:00+09:00")],
            ("2027-02-18T15:00:00+09:00", "2027-03-03T14:59:00+09:00"),
        ),
    ):
        report, found = run(schedule_bundle(notice, *entries, period=period))
        assert found == [], notice
        assert report.verdict == "releasable", notice


def test_korean_decimal_is_not_read_as_a_date():
    notice = "상설 가챠에서는 확률이 1.5배입니다."
    report, found = run(
        schedule_bundle(notice, ("상설 가챠", "2027-03-15T15:00:00+09:00"), lang="ko")
    )
    assert found == []
    assert report.verdict == "releasable"


def test_afternoon_hour_is_read_as_the_24_hour_clock():
    notice = "3/15(月)午後3時から常設ガチャに移ります。"
    report, [finding] = run(
        schedule_bundle(notice, ("常設ガチャ", "2027-03-15T15:00:00+09:00"))
    )
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_korean_notice_switch_time_different_from_the_schedule_is_critical():
    notice = "※3월 15일(월) 15:00 이후에는 상설 가챠로 바뀝니다."
    report, [finding] = run(
        schedule_bundle(notice, ("상설 가챠", "2027-04-15T15:00:00+09:00"), lang="ko")
    )
    assert report.verdict == "blocked"
    assert finding.sides[0].value == "2027-03-15T15:00:00+09:00"


def test_sentence_that_does_not_state_one_moment_is_not_compared():
    """한 문장에서 일정의 한 시점을 분명히 읽을 수 없으면 아무것도 내지 않는다.

    날짜가 끝(まで)이거나, 날짜나 시각이 둘 이상이거나, 시각이 날짜 바로 뒤에 있지 않거나, 午後12時처럼
    정오인지 자정인지 갈리거나, 頃처럼 어림이거나, 일정 이름이 둘이거나, ガチャ처럼 짧은 이름이면 건너뛴다.
    """
    switch = ("常設ガチャ", "2027-03-15T15:00:00+09:00")
    for notice, entries in (
        ("期間限定ガチャは3/15(月)14:59まで、その後常設ガチャに移ります。", [switch]),
        ("3/15(月)14:59に終了し、15:00から常設ガチャに移ります。", [switch]),
        (
            "3/16(火)12:00にメンテナンスを終え、15:00から常設ガチャに移ります。",
            [switch],
        ),
        ("現在の常設ガチャは3/10(水)まで引けます。", [switch]),
        ("常設ガチャ：3/1(月)15:00～3/15(月)14:59", [switch]),
        ("※常設ガチャは3/16(火)から、ショップは3/20(土)から変わります。", [switch]),
        ("3/16(火)の15:00から常設ガチャに移ります。", [switch]),
        ("3/16(火)午後12時から常設ガチャに移ります。", [switch]),
        (
            "3/20(土)からガチャの内容が変わります。",
            [("ガチャ", "2027-03-15T15:00:00+09:00")],
        ),
        ("3/20(土)頃に常設ガチャへ移ります。", [switch]),
        (
            "3/16(火)から常設ガチャと復刻ガチャに移ります。",
            [switch, ("復刻ガチャ", "2027-03-15T15:00:00+09:00")],
        ),
        ("3/16(火)15:00から常設ガチャに移ります。", [switch, switch]),
        ("※3/16(火)以降はショップでも購入できます。", [switch]),
    ):
        report, found = run(schedule_bundle(notice, *entries))
        assert found == [], notice
        assert report.verdict == "releasable", notice


def test_push_send_schedule_is_left_to_the_push_check():
    notice = "PUSH配信：3/1(月)12:00"
    _, found = run(schedule_bundle(notice, ("PUSH配信", "2027-03-01T15:00:00+09:00")))
    assert found == []
