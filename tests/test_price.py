"""정가 검사. LLM 없이 설정의 판매가를 아이템 정보의 정가와 맞춰 본다."""

import json
from pathlib import Path

import pytest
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


def sale_bundle(items, prices, sales, notice):
    """세일이 걸린 묶음. 할인 검사가 맞도록 공지의 세일을 그대로 뽑은 LLM 답을 함께 돌려준다."""
    made = item_bundle(items, prices=prices, sales=sales)
    made["wording"]["notice"]["ja"] = notice
    claims = [claim(sale, target, pct, f"{pct}%OFF") for sale, target, pct in sales]
    return made, StubLlm({"claims": claims})


def test_item_on_sale_at_discounted_price_is_match():
    made, stub = sale_bundle(
        [HAMMOCK],
        [("item-1", 200)],
        [("春セール", "ハンモック", 80)],
        "春セール「ハンモック」80%OFF",
    )
    report, [finding], _ = run(made, stub)
    assert report.verdict == "releasable"
    assert finding.status == "match"
    assert pair(finding) == {
        ("event_settings[ハンモック].price", 200),
        ("item_info[ハンモック].list_price", 1000),
    }
    assert finding.reason == (
        "설정 판매가 200은 아이템 정보 정가 1000에서 「ハンモック/春セール」 80% 할인한 값과 같음"
    )


def test_item_on_sale_at_wrong_price_is_critical():
    """세일 아이템이어도 판매가가 그 세일의 할인가와 다르면 막는다. 전에는 가격 줄을 건너뛰었다."""
    made, stub = sale_bundle(
        [HAMMOCK],
        [("item-1", 300)],
        [("春セール", "ハンモック", 80)],
        "春セール「ハンモック」80%OFF",
    )
    report, [finding], _ = run(made, stub)
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert finding.reason == (
        "설정 판매가 300은 아이템 정보 정가 1000과 다르고, 80%로 계산한 200과도 다름"
    )


def test_item_on_sale_at_list_price_stays_match():
    # 판매가 줄이 정가 그대로여도 전처럼 막지 않는다. 할인을 판매가에 적는지 세일 줄로만 거는지 설정마다 다르다
    made, stub = sale_bundle(
        [HAMMOCK],
        [("item-1", 1000)],
        [("春セール", "ハンモック", 80)],
        "春セール「ハンモック」80%OFF",
    )
    report, [finding], _ = run(made, stub)
    assert report.verdict == "releasable"
    assert finding.status == "match"


AJISAI = {"item_id": "item-7", "name": "あじさいランプ", "list_price": 1200}
GACHA_SALE = ("梅雨セール", "あじさいガチャ", 20)
GACHA_NOTICE = "梅雨セール「あじさいガチャ」20%OFF"


def test_item_in_gacha_on_sale_at_discounted_price_is_match():
    """세일 대상이 가챠 이름이면 그 안 아이템의 할인된 판매가를 막지 않는다(#100, 12/10 시제품)."""
    made, stub = sale_bundle([AJISAI], [("item-7", 960)], [GACHA_SALE], GACHA_NOTICE)
    report, [finding], _ = run(made, stub)
    assert report.verdict == "releasable"
    assert finding.status == "match"
    assert finding.reason == (
        "설정 판매가 960은 아이템 정보 정가 1200에서 「あじさいガチャ/梅雨セール」 20% 할인한 값과 같음"
    )


def test_item_in_gacha_on_sale_at_wrong_price_is_critical():
    made, stub = sale_bundle([AJISAI], [("item-7", 900)], [GACHA_SALE], GACHA_NOTICE)
    report, [finding], _ = run(made, stub)
    assert report.verdict == "blocked"
    assert finding.status == "critical"
    assert finding.reason == (
        "설정 판매가 900은 아이템 정보 정가 1200과 다르고, 20%로 계산한 960과도 다름"
    )


@pytest.mark.parametrize(
    ("price", "status"),
    [(699, "match"), (700, "match"), (698, "critical"), (701, "critical")],
    ids=["버림", "반올림·올림", "하나 모자람", "하나 넘침"],
)
def test_discounted_price_with_fraction_matches_floor_or_ceiling(price, status):
    # 999의 30% 할인은 699.3이다. 버림·반올림·올림 가운데 어느 것으로 끊었는지 설정마다 달라 모두 맞다고 본다
    lamp = {"item_id": "item-7", "name": "あじさいランプ", "list_price": 999}
    sale = ("梅雨セール", "あじさいガチャ", 30)
    made, stub = sale_bundle(
        [lamp], [("item-7", price)], [sale], "梅雨セール「あじさいガチャ」30%OFF"
    )
    _, [finding], _ = run(made, stub)
    assert finding.status == status
    if status == "critical":
        assert finding.reason == (
            f"설정 판매가 {price}은 아이템 정보 정가 999과 다르고, 30%로 계산한 699~700과도 다름"
        )


def test_item_sale_rate_is_the_only_rate_for_that_item():
    """아이템 이름이 세일 대상이면 그 세일의 할인율로만 맞춘다. 가챠 세일의 할인율로 맞아도 막는다."""
    sales = [("春セール", "ハンモック", 80), GACHA_SALE]
    made, stub = sale_bundle(
        [HAMMOCK],
        [("item-1", 800)],
        sales,
        f"春セール「ハンモック」80%OFF\n{GACHA_NOTICE}",
    )
    report, [finding], _ = run(made, stub)
    assert report.verdict == "blocked"
    assert finding.status == "critical"


def test_sale_on_another_item_does_not_excuse_a_discounted_price():
    """다른 아이템 이름이 대상인 세일은 그 아이템에만 걸린다. 그 할인율로 깎인 판매가는 막는다."""
    lamp = {"item_id": "item-2", "name": "どんぐりランプ", "list_price": 1000}
    made, stub = sale_bundle(
        [HAMMOCK, lamp],
        [("item-1", 1000), ("item-2", 800)],
        [("春セール", "ハンモック", 20)],
        "春セール「ハンモック」20%OFF",
    )
    report, findings, _ = run(made, stub)
    assert report.verdict == "blocked"
    assert [(f.sides[0].ref, f.status) for f in findings] == [
        ("event_settings[ハンモック].price", "match"),
        ("event_settings[どんぐりランプ].price", "critical"),
    ]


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


def test_sale_target_in_brackets_still_matches_the_item():
    # 할인 검사는 세일 대상의 「」를 벗겨 읽는다. 정가 검사도 같은 이름으로 봐야 세일 아이템의 할인가를 맞춘다
    sale = ("春セール", "「ハンモック」", 80)
    stub = StubLlm({"claims": [claim("春セール", "ハンモック", 80, "80%OFF")]})
    made = item_bundle([HAMMOCK], prices=[("item-1", 200)], sales=[sale])
    made["wording"]["notice"]["ja"] = "春セール「ハンモック」80%OFF"
    report, [finding], _ = run(made, stub)
    assert report.verdict == "releasable"
    assert finding.status == "match"


def test_dev_price_on_sale_bundle_matches_the_discounted_price():
    stub = StubLlm(
        {"claims": [claim("初夏セール", "こもれびハンモック", 20, "20%OFF")]}
    )
    report, findings, _ = run(load_bundle(DEV / "dev-price-on-sale.json"), stub)
    assert report.verdict == "releasable"
    assert [(f.sides[0].ref, f.status) for f in findings] == [
        ("event_settings[こもれびハンモック].price", "match"),
        ("event_settings[どんぐりランプ].price", "match"),
    ]
