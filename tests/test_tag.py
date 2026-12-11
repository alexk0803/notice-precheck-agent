"""태그 검사. LLM 없이 문구의 해시태그를 설정의 미션 태그와 맞춘다."""

from stub_llm import StubLlm, bundle, findings_of, pair

from agent import check_bundle


def mission_bundle(notice, *tags):
    made = bundle(notice)
    made["event_settings"]["missions"] = [
        {"mission_id": f"mission-{i}", "tag": tag} for i, tag in enumerate(tags)
    ]
    return made


def run(made):
    stub = StubLlm()
    report = check_bundle(made, stub)
    assert stub.calls == 0
    return report, findings_of(report, "tag")


def test_different_tag_under_a_heading_is_critical_and_named_by_heading():
    notice = "【3周年】\n■投稿ミッション\nハッシュタグ「#森3周年記念」をつけて投稿！"
    report, [finding] = run(mission_bundle(notice, "#森3周年"))
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("notice[投稿ミッション].tag", "#森3周年記念"),
        ("event_settings[投稿ミッション].tag", "#森3周年"),
    }
    assert finding.reason == "문구는 #森3周年記念, 설정은 #森3周年"
    assert finding.sides[1].quote == "event_settings.missions[0].tag"


def test_without_heading_the_target_is_the_mission_id():
    _, [finding] = run(mission_bundle("投稿には #森3周年記念 を付けてね。", "#森3周年"))
    assert {side.ref for side in finding.sides} == {
        "notice[mission-0].tag",
        "event_settings[mission-0].tag",
    }


def test_fullwidth_hash_is_the_same_tag():
    report, [finding] = run(
        mission_bundle("「＃森のおさんぽ部」をつけてね", "#森のおさんぽ部")
    )
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_other_hashtags_do_not_matter_when_the_mission_tag_is_written():
    notice = "#森3周年 をつけて投稿！公式 #ポケコロ もフォローしてね"
    report, [finding] = run(mission_bundle(notice, "#森3周年"))
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_closest_hashtag_is_compared_for_a_single_mission():
    notice = "公式 #ポケコロ をフォロー、投稿には #森3周年記念 をつけてね"
    _, [finding] = run(mission_bundle(notice, "#森3周年"))
    assert finding.sides[0].value == "#森3周年記念"


def test_several_missions_without_a_written_tag_are_skipped():
    report, found = run(
        mission_bundle("#森3周年記念 をつけてね", "#森3周年", "#森の写真")
    )
    assert found == []
    assert report.verdict == "releasable"


def test_no_hashtag_or_no_mission_makes_no_finding():
    assert run(mission_bundle("投稿してね", "#森3周年"))[1] == []
    assert run(bundle("#森3周年 をつけてね"))[1] == []
