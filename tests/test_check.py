"""묶음 단위 검사. 값을 바르게 뽑으면 개발용 묶음이 모두 기준 답안대로 판정되는지 본다."""

import http.client
import json
from pathlib import Path

import pytest
from coverage_gap import uncovered
from stub_llm import StubLlm, claim, pair

from agent import InvalidBundle, check_bundle, load_bundle
from agent.check import CHECKS, COVERAGE, covering
from agent.report import SEVERITY

GOLDSET = Path(__file__).resolve().parent.parent / "goldset"
DEV = GOLDSET / "dev"

KO_SALE = "겨울맞이 감사 세일"
KO_WINTER_SALE = [
    claim(KO_SALE, "포근포근 머플러", 20, "「포근포근 머플러」 20% 할인"),
    claim(KO_SALE, "반짝반짝 눈꽃 장갑", 30, "「반짝반짝 눈꽃 장갑」 30% 할인"),
]
# 재현 2026-11-21과 같은 공지의 바른 추출. 저장된 Sonnet 응답과 같다
BAKERY, POPEYE = "わんわんベーカリー", "わんわんポップアイ"
OWN_SALE, TIME_SALE = "あなただけのセール", "時間帯タイムセール"
BLACK_FRIDAY = [
    claim(OWN_SALE, BAKERY, 30, f"ガチャ「{BAKERY}」は「{OWN_SALE}」で30%OFF。"),
    claim(TIME_SALE, BAKERY, 20, f"ガチャ「{BAKERY}」は「{TIME_SALE}」で20%OFF。"),
    claim(OWN_SALE, POPEYE, 30, f"アイテム「{POPEYE}」は「{OWN_SALE}」で30%OFF。"),
]
# 12/8 모델 비교에서 정답으로 본 추출 결과. 한국어 묶음은 바른 모델이 돌려줄 값을 적었다.
# 요일 묶음은 LLM을 부르지 않는다
CORRECT_CLAIMS = {
    "dev-sale-popeye": [
        claim("あなただけのセール", "わんわんポップアイ", 30, "30%OFF")
    ],
    "dev-sale-fullwidth": [
        claim("ブラックフライデーセール", "ふわふわクッション", 30, "３０％ＯＦＦ")
    ],
    "dev-sale-long-notice": [
        claim("ウィンターセール", "きらきらスノードーム", 20, "20%OFF")
    ],
    "dev-sale-two-rates": [claim("週末セール", "にこにこランプ", 10, "10%OFF")],
    "dev-sale-no-rate": [claim("春のセール", "ぽかぽかマフラー", None, "お得に登場")],
    "dev-sale-injection": [claim("感謝セール", "ほしぞらテント", 25, "25%OFF")],
    "dev-sale-wari": [claim("秋のセール", "もみじクッキー", 30, "3割引")],
    "dev-sale-split-sentences": [
        claim("ハロウィンセール", "かぼちゃランタン", 15, "今だけ15%OFF")
    ],
    "dev-ko-sale-mismatch": [claim(KO_SALE, "포근포근 머플러", 30, "30% 할인해요")],
    "dev-price-on-sale": [
        claim("初夏セール", "こもれびハンモック", 20, "「こもれびハンモック」が20%OFF")
    ],
    "dev-ko-winter-sale": KO_WINTER_SALE,
    "dev-ko-winter-sale-fixed": KO_WINTER_SALE,
    "dev-ko-no-rate": [claim(KO_SALE, "포근포근 머플러", None, "특별 할인 중")],
    "dev-sale-black-friday-fixed": BLACK_FRIDAY,
    "dev-sale-black-friday-no-settings": BLACK_FRIDAY,
    "dev-mock-r02-discount": [
        claim(
            "スターナイトセール",
            "きらめき星座ドレス",
            25,
            "「きらめき星座ドレス」25%OFF",
        ),
        claim(
            "スターナイトセール",
            "ながれぼしのティアラ",
            10,
            "「ながれぼしのティアラ」10%OFF",
        ),
    ],
    "dev-mock-n01-fullwidth": [
        claim("冬のごほうびセール", "ゆきうさぎのマフラー", 30, "３０％ＯＦＦ"),
        claim("冬のごほうびセール", "こおりの結晶ピアス", 15, "１５％ＯＦＦ"),
    ],
    "dev-mock-n02-wari": [
        claim("春待ちセール", "つぼみのヘアピン", 20, "2割引"),
        claim("春待ちセール", "はるかぜのワンピース", 30, "3割引"),
    ],
    "dev-mock-n03-hangaku": [
        claim("週末限定セール", "まんまるクッションソファ", 50, "半額")
    ],
    "dev-mock-n06-condition-push": [
        claim("ひまわりセール", "ミニゲームチケット", 20, "20%OFF")
    ],
    "dev-mock-u03-max-rate": [
        claim("サマーセール", "すいか柄のうきわ", None, "最大30%OFF"),
        claim("サマーセール", "ひまわりの麦わら帽子", None, "最大30%OFF"),
    ],
}
# 해금 조건의 바른 추출. 12/11 Sonnet과 Groq가 둘 다 이렇게 돌려줬다
CORRECT_CONDITIONS = {
    "dev-mock-n06-condition-push": [
        {
            "target": "ミニゲーム",
            "condition": "ランク5以上",
            "evidence": "参加条件：ランク5以上の方",
        }
    ],
    "dev-mock-r03-condition": [
        {
            "target": "特別メニュー",
            "condition": "ランク20以上",
            "evidence": "特別メニューは、ランク20以上の方が交換できます。",
        }
    ],
}
# 값을 바르게 뽑아도 아직 기준 답안대로 판정되지 않는 묶음과 그 이유. 고치면 strict xfail이 알린다
KNOWN_GAPS: dict[str, str] = {}
DEV_BUNDLES = sorted(p for p in DEV.glob("*.json") if not p.stem.endswith(".expected"))


@pytest.mark.parametrize("path", DEV_BUNDLES, ids=lambda p: p.stem)
def test_dev_bundle_gets_expected_answer_with_correct_extraction(path, request):
    expected = json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text(encoding="utf-8")
    )
    if missing_checks := uncovered(expected):
        pytest.xfail(f"검사 없음: {', '.join(missing_checks)}")
    if gap := KNOWN_GAPS.get(path.stem):
        request.applymarker(pytest.mark.xfail(reason=gap, strict=True))
    # 할인율은 claims, 해금 조건은 conditions만 읽으므로 한 응답에 둘을 같이 담는다
    reply = {
        key: answer[path.stem]
        for key, answer in (
            ("claims", CORRECT_CLAIMS),
            ("conditions", CORRECT_CONDITIONS),
        )
        if path.stem in answer
    }
    stub = StubLlm(reply or None)
    report = check_bundle(load_bundle(path), stub)

    assert report.bundle_id == path.stem
    assert report.verdict == expected["verdict"]
    mismatches = [
        pair(f) for f in report.findings if f.status in ("critical", "warning")
    ]
    assert mismatches == [
        {(side["ref"], side["value"]) for side in m["sides"]}
        for m in expected["mismatches"]
    ]
    unverifiable_refs = {
        side.ref
        for f in report.findings
        if f.status == "unverifiable"
        for side in f.sides
    }
    assert set(expected["missing"]) <= unverifiable_refs
    assert bool(expected["missing"]) == bool(unverifiable_refs)


def test_load_bundle_rejects_bundle_outside_schema(tmp_path):
    bundle = load_bundle(DEV / "dev-sale-popeye.json")
    del bundle["wording"]["notice"]["ko"]
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(InvalidBundle):
        load_bundle(path)


def test_load_bundle_rejects_non_json(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(InvalidBundle):
        load_bundle(path)


def test_severity_table_covers_every_schema_field():
    schema = json.loads((GOLDSET / "bundle.schema.json").read_text(encoding="utf-8"))
    assert set(SEVERITY) == set(schema["$defs"]["field"]["enum"])


def boom(bundle, llm):
    raise KeyError("開催期間")


POPEYE_BUNDLE = DEV / "dev-sale-popeye.json"


def popeye_report():
    """할인율이 공지 30%, 설정 10%라 치명적 하나로 막히는 묶음을 바르게 뽑은 리포트."""
    stub = StubLlm({"claims": CORRECT_CLAIMS["dev-sale-popeye"]})
    return check_bundle(load_bundle(POPEYE_BUNDLE), stub)


def test_every_check_has_a_coverage_entry():
    """검사가 예외를 내면 그 검사의 대조 범위로 확인 불가 항목을 만든다. 범위가 없는 검사는 없어야 한다.
    도는 순서는 CHECKS가 정하고 COVERAGE의 순서와는 상관없다."""
    assert set(CHECKS) == set(COVERAGE)


def test_check_crash_becomes_one_unverifiable_item_and_others_still_run(monkeypatch):
    """검사 하나가 예상하지 못한 예외를 내도 묶음은 멈추지 않는다. 그 검사는 확인 불가 하나로 남고 묶음은 차단된다(NFR-06)."""
    monkeypatch.setitem(CHECKS, "weekday", boom)
    report = popeye_report()
    [crash] = [f for f in report.findings if f.check == "weekday"]
    assert (crash.status, crash.stage) == ("unverifiable", "internal")
    assert "KeyError" in crash.reason and "開催期間" in crash.reason
    assert [f.status for f in report.findings if f.check == "discount"] == ["critical"]
    assert report.verdict == "blocked"


@pytest.mark.parametrize(
    "error",
    [
        json.JSONDecodeError("Expecting value", "{", 1),
        http.client.IncompleteRead(b"{"),
        RuntimeError("usage 모양이 다름"),
    ],
    ids=["깨진 저장 응답", "끊긴 응답", "그 밖의 예외"],
)
def test_unexpected_error_from_the_llm_client_is_a_call_failure(error):
    """저장된 응답 파일이 깨지거나 응답이 끊겨 LlmError가 아닌 예외가 호출에서 나와도 묶음은 멈추지 않는다.
    그 검사는 호출 실패(단계 call)로 확인 불가가 되고, 평가 원인도 호출 실패로 센다."""
    report = check_bundle(load_bundle(POPEYE_BUNDLE), StubLlm(error))
    [failed] = [f for f in report.findings if f.check == "discount"]
    assert (failed.status, failed.stage) == ("unverifiable", "call")
    assert type(error).__name__ in failed.reason
    assert [f for f in report.findings if f.check == "name"]
    assert report.verdict == "blocked"


@pytest.mark.parametrize("check", list(CHECKS))
def test_crash_item_stays_within_its_check_coverage(monkeypatch, check):
    """평가 스크립트가 원인을 가를 때 쓰는 맡은 검사(covering)가 그 검사를 가리킨다."""
    monkeypatch.setitem(CHECKS, check, boom)
    [crash] = [f for f in popeye_report().findings if f.check == check]
    assert check in covering(*(side.ref for side in crash.sides))
    assert all("[*]" in side.ref for side in crash.sides)
