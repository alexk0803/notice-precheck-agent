"""정가 검사. LLM 없이 설정의 판매가를 아이템 정보의 정가와 맞춰 본다."""

import json
from pathlib import Path

from stub_llm import StubLlm, bundle, claim, findings_of, item_bundle, pair

from agent import check_bundle, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
HAMMOCK = {"item_id": "item-1", "name": "ハンモック", "list_price": 1000}


def run(made, stub=None):
    stub = stub or StubLlm()
    report = check_bundle(made, stub)
    return report, findings_of(report, "price"), stub


def test_price_different_from_list_price_is_critical_and_blocked():
    report, [finding], stub = run(item_bundle([HAMMOCK], prices=[("item-1", 200)]))
    assert stub.calls == 0
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert pair(finding) == {
        ("event_settings[ハンモック].price", 200),
        ("item_info[ハンモック].list_price", 1000),
    }
    assert finding.reason == "설정 판매가 200은 아이템 정보 정가 1000과 다름"
    assert [s.quote for s in finding.sides] == [
        "event_settings.prices[0].price",
        "item_info[0].list_price",
    ]


def test_price_equal_to_list_price_is_match_and_releasable():
    report, [finding], stub = run(item_bundle([HAMMOCK], prices=[("item-1", 1000)]))
    assert stub.calls == 0
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_item_on_sale_gets_no_price_finding():
    sale = ("春セール", "ハンモック", 80)
    stub = StubLlm({"claims": [claim(*sale[:2], 80, "80%OFF")]})
    made = item_bundle([HAMMOCK], prices=[("item-1", 200)], sales=[sale])
    made["wording"]["notice"]["ja"] = "春セール「ハンモック」80%OFF"
    report, findings, _ = run(made, stub)
    assert findings == []
    assert report.verdict == "releasable"


def test_item_missing_from_item_info_is_unverifiable():
    report, [finding], stub = run(item_bundle([], prices=[("item-9", 200)]))
    assert stub.calls == 0
    assert report.verdict == "blocked"
    assert finding.status == "unverifiable"
    assert finding.stage == "compare"
    # 아이템 정보에 자리가 없으니 원본 위치도 없다
    assert finding.sides[1].quote is None


def test_item_without_list_price_is_unverifiable():
    item = {"item_id": "item-1", "name": "ハンモック"}
    report, [finding], _ = run(item_bundle([item], prices=[("item-1", 200)]))
    assert report.verdict == "blocked"
    assert finding.status == "unverifiable"
    assert pair(finding) == {
        ("event_settings[ハンモック].price", 200),
        ("item_info[ハンモック].list_price", None),
    }


def test_bundle_without_prices_gets_no_price_finding():
    _, findings, stub = run(bundle("新アイテム登場"))
    assert findings == []
    assert stub.calls == 0


def test_dev_price_incident_is_blocked_with_expected_pair():
    path = DEV / "dev-mock-r04-price.json"
    expected = json.loads(
        path.with_name("dev-mock-r04-price.expected.json").read_text(encoding="utf-8")
    )
    report, findings, stub = run(load_bundle(path))
    assert stub.calls == 0
    assert report.verdict == "blocked"
    assert [(pair(f), f.status) for f in findings] == [
        ({(s["ref"], s["value"]) for s in m["sides"]}, m["severity"])
        for m in expected["mismatches"]
    ]


def test_sale_target_in_brackets_still_skips_the_item():
    # 할인 검사는 세일 대상의 「」를 벗겨 읽는다. 정가 검사도 같은 이름으로 봐야 세일 아이템을 막지 않는다
    sale = ("春セール", "「ハンモック」", 80)
    stub = StubLlm({"claims": [claim("春セール", "ハンモック", 80, "80%OFF")]})
    made = item_bundle([HAMMOCK], prices=[("item-1", 200)], sales=[sale])
    made["wording"]["notice"]["ja"] = "春セール「ハンモック」80%OFF"
    _, findings, _ = run(made, stub)
    assert findings == []
