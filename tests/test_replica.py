"""레플리카 검사. LLM 없이 설정의 레플리카 허용을 아이템 정보의 레플리카 가능 여부와 맞춰 본다."""

import json
from pathlib import Path

import pytest
from stub_llm import StubLlm, bundle, findings_of, item_bundle, pair

from agent import check_bundle, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"


def umbrella(eligible):
    return {"item_id": "item-1", "name": "和傘", "replica_eligible": eligible}


def run(made):
    stub = StubLlm()
    report = check_bundle(made, stub)
    assert stub.calls == 0
    return report, findings_of(report, "replica")


def test_allowed_but_not_eligible_is_critical_and_blocked():
    report, [finding] = run(item_bundle([umbrella(False)], items=[("item-1", True)]))
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("event_settings[和傘].replica_eligible", True),
        ("item_info[和傘].replica_eligible", False),
    }
    assert finding.reason == "설정은 레플리카 허용인데 아이템 정보는 레플리카 불가"
    assert finding.sides[1].quote == "item_info[0].replica_eligible"


def test_allowed_and_eligible_is_match():
    report, [finding] = run(item_bundle([umbrella(True)], items=[("item-1", True)]))
    assert report.verdict == "releasable"
    assert finding.status == "match"


@pytest.mark.parametrize("eligible", [True, False])
def test_not_allowed_is_never_critical(eligible):
    report, [finding] = run(
        item_bundle([umbrella(eligible)], items=[("item-1", False)])
    )
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_item_missing_or_without_eligibility_is_unverifiable():
    no_flag = {"item_id": "item-1", "name": "和傘"}
    for item_info in ([], [no_flag]):
        report, [finding] = run(item_bundle(item_info, items=[("item-1", True)]))
        assert report.verdict == "blocked"
        assert (finding.status, finding.stage) == ("unverifiable", "compare")


def test_bundle_without_items_gets_no_replica_finding():
    _, findings = run(bundle("新アイテム登場"))
    assert findings == []


def test_dev_replica_incident_is_blocked_with_expected_pair():
    path = DEV / "dev-mock-r07-replica.json"
    expected = json.loads(
        path.with_name("dev-mock-r07-replica.expected.json").read_text(encoding="utf-8")
    )
    report, findings = run(load_bundle(path))
    assert report.verdict == "blocked"
    assert [(pair(f), f.status) for f in findings] == [
        ({(s["ref"], s["value"]) for s in m["sides"]}, m["severity"])
        for m in expected["mismatches"]
    ]


def test_dev_normal_replica_bundle_gets_only_matches():
    report = check_bundle(
        load_bundle(DEV / "dev-mock-n09-schedule-replica.json"), StubLlm()
    )
    item_findings = findings_of(report, "replica") + findings_of(report, "price")
    assert [f.status for f in item_findings] == ["match", "match"]
    assert report.verdict == "releasable"
