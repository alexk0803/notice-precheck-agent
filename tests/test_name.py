"""이름 대조. 문구의 「」 이름이 묶음 안의 이름과 한 글자만 다르면 짚고, 그 이름으로 이어서 값도 대조한다."""

import copy
from pathlib import Path

import pytest
from stub_llm import StubLlm, bundle, claim, findings_of, pair

from agent import check_bundle, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
WINTER = load_bundle(DEV / "dev-ko-winter-sale-fixed.json")
RECIPES = load_bundle(DEV / "dev-mock-n05-recipe-rarity.json")
SALE = "겨울맞이 감사 세일"
MUFFLER = "포근포근 머플러"
GLOVES = "반짝반짝 눈꽃 장갑"


def winter(old, new, claims):
    """겨울 세일 공지에서 old를 new로 바꾸고, 모델이 공지의 이름을 그대로 돌려줬다고 친다."""
    made = copy.deepcopy(WINTER)
    made["wording"]["notice"]["ko"] = made["wording"]["notice"]["ko"].replace(old, new)
    return check_bundle(made, StubLlm({"claims": claims}))


def winter_claim(item, pct, sale=SALE):
    return claim(sale, item, pct, f"「{item}」 {pct}% 할인")


def flagged(report, check):
    return [f for f in findings_of(report, check) if f.status != "match"]


def test_one_letter_sale_item_typo_is_critical_and_rate_still_compared():
    report = winter(
        "머플러",
        "미플러",
        [winter_claim("포근포근 미플러", 20), winter_claim(GLOVES, 30)],
    )
    assert report.verdict == "blocked"
    [name] = flagged(report, "name")
    assert name.status == "critical"
    assert pair(name) == {
        ("notice[포근포근 미플러].name", "포근포근 미플러"),
        (f"event_settings[{MUFFLER}].name", MUFFLER),
    }
    assert name.method == "code"
    # 이름을 이은 뒤 할인율을 대조한다. 미플러 20%와 머플러 20%는 일치다
    rates = {
        f.sides[1].ref: (f.status, f.sides[0].value)
        for f in findings_of(report, "discount")
    }
    assert rates == {
        f"event_settings[{MUFFLER}/{SALE}].discount_pct": ("match", 20),
        f"event_settings[{GLOVES}/{SALE}].discount_pct": ("match", 30),
    }


def test_one_letter_sale_name_typo_is_critical_and_rates_still_compared():
    typo = "겨울맞이 감사 새일"
    report = winter(
        "감사 세일",
        "감사 새일",
        [winter_claim(MUFFLER, 20, typo), winter_claim(GLOVES, 30, typo)],
    )
    [name] = flagged(report, "name")
    assert name.status == "critical"
    assert pair(name) == {
        (f"notice[{typo}].name", typo),
        (f"event_settings[{SALE}].name", SALE),
    }
    assert {f.status for f in findings_of(report, "discount")} == {"match"}
    assert len(findings_of(report, "discount")) == 2


def test_one_letter_recipe_item_typo_is_warning_and_recipe_number_compared():
    made = copy.deepcopy(RECIPES)
    notice = made["wording"]["notice"]["ja"]
    made["wording"]["notice"]["ja"] = notice.replace(
        "ほしくずのオルゴール", "ほしくずのオルコール"
    ).replace("５０２１", "５０９９")
    report = check_bundle(made, StubLlm())
    assert report.verdict == "releasable"
    [name] = flagged(report, "name")
    assert name.status == "warning"
    assert pair(name) == {
        ("notice[ほしくずのオルコール].name", "ほしくずのオルコール"),
        ("item_info[ほしくずのオルゴール].name", "ほしくずのオルゴール"),
    }
    [recipe] = flagged(report, "recipe_no")
    assert recipe.status == "warning"
    assert pair(recipe) == {
        ("notice[ほしくずのオルゴール].recipe_no", "5099"),
        ("item_info[ほしくずのオルゴール].recipe_no", "5021"),
    }
    # 레어도도 이은 이름으로 대조한다
    assert {f.status for f in findings_of(report, "rarity")} == {"match"}
    assert len(findings_of(report, "rarity")) == 2


def test_two_letters_apart_stays_unverifiable_as_before():
    """두 글자 이상 다르면 이름으로 잇지 않는다. 할인율은 지금처럼 확인 불가다(#102)."""
    report = winter(
        "장갑",
        "모자",
        [winter_claim(MUFFLER, 20), winter_claim("반짝반짝 눈꽃 모자", 30)],
    )
    assert flagged(report, "name") == []
    reasons = [
        f.reason for f in findings_of(report, "discount") if f.status == "unverifiable"
    ]
    assert any(r.startswith("설정에 같은 판매 조건이 없음") for r in reasons)


def item(name, recipe_no="2591"):
    return {"item_id": f"item-{name}", "name": name, "recipe_no": recipe_no}


def recipe_report(notice, items):
    made = bundle(notice)
    made["item_info"] = list(items)
    return check_bundle(made, StubLlm())


@pytest.mark.parametrize(
    ("written", "listed"),
    [
        pytest.param("星のステッカー2", "星のステッカー1", id="숫자만 다름"),
        pytest.param("星のステッカーB", "星のステッカーA", id="영문만 다름"),
        pytest.param("星のステッカー１２", "星のステッカー1", id="전각 숫자를 더함"),
        pytest.param("ベット", "ベッド", id="네 글자보다 짧음"),
        pytest.param("星のランタン", "雲のソファー", id="여러 글자 다름"),
        pytest.param(
            "ほしくずのオルゴール！", "ほしくずのオルゴール", id="느낌표를 더함"
        ),
        pytest.param(
            "ほしくずのオルゴール☆", "ほしくずのオルゴール", id="꾸밈 기호를 더함"
        ),
        pytest.param(
            "＃ほしくずのオルゴール", "ほしくずのオルゴール", id="해시 기호를 더함"
        ),
        pytest.param(
            "あじさいのレインコート二", "あじさいのレインコート", id="한자 숫자를 더함"
        ),
        pytest.param(
            "あじさいのレインコート三",
            "あじさいのレインコート二",
            id="한자 숫자만 다름",
        ),
    ],
)
def test_names_that_are_another_item_are_not_linked(written, listed):
    report = recipe_report(f"「{written}」のレシピ番号は2951です。", [item(listed)])
    assert findings_of(report, "name") == []
    assert findings_of(report, "recipe_no") == []


def test_name_with_several_one_letter_candidates_is_not_linked():
    report = recipe_report(
        "「日のランタン」のレシピ番号は2951です。",
        [item("月のランタン"), item("星のランタン")],
    )
    assert findings_of(report, "name") == []
    assert findings_of(report, "recipe_no") == []


@pytest.mark.parametrize(
    "written",
    [
        pytest.param("ほしくずの オルゴール", id="띄어쓰기"),
        pytest.param("ほしくずのｵﾙｺﾞｰﾙ", id="반각 가타카나"),
        pytest.param("ほしくずのオルゴ－ル", id="장음 대신 전각 하이픈"),
        pytest.param("ほしくずのオルゴ―ル", id="장음 대신 가로줄"),
    ],
)
def test_spacing_and_width_differences_are_the_same_name(written):
    report = recipe_report(
        f"「{written}」のレシピ番号は5021です。", [item("ほしくずのオルゴール", "5021")]
    )
    assert {f.status for f in findings_of(report, "name")} == {"match"}
    [recipe] = findings_of(report, "recipe_no")
    assert recipe.status == "match"


def test_unlock_target_typo_is_warning():
    made = bundle("「ひみつの花畑ルーム」はランク10以上で解放されます。")
    made["event_settings"]["unlock_conditions"] = [
        {"target": "ひみつの花園ルーム", "condition": "ランク10以上"}
    ]
    report = check_bundle(made, StubLlm({"claims": []}))
    [name] = flagged(report, "name")
    assert name.status == "warning"
    assert name.sides[1].ref == "event_settings[ひみつの花園ルーム].name"


def test_dev_and_repro_bundles_have_no_name_typo():
    """지금 개발용·재현 묶음에는 한 글자 오타가 없다. 이름 대조는 판정을 바꾸지 않는다."""
    from agent import LlmClient

    root = DEV.parent
    for folder in ("dev", "repro"):
        llm = LlmClient("recorded", root / folder / "responses")
        for path in sorted((root / folder).glob("*.json")):
            if path.stem.endswith(".expected"):
                continue
            report = check_bundle(load_bundle(path), llm)
            assert flagged(report, "name") == [], path.stem


def winter_notice(notice, claims, **docs):
    """겨울 세일 묶음의 공지를 notice로 바꾸고 문구를 더한다. 모델은 claims를 돌려준다고 친다."""
    made = copy.deepcopy(WINTER)
    made["wording"]["notice"]["ko"] = notice
    for doc, text in docs.items():
        made["wording"][doc] = {"ko": text}
    return check_bundle(made, StubLlm({"claims": claims}))


TYPO_MUFFLER = "포근포근 미플러"
TYPO_SALE = "겨울맞이 감사 새일"


@pytest.mark.parametrize(
    ("notice", "claims"),
    [
        pytest.param(
            f"「{SALE}」 안내\n- {TYPO_MUFFLER} 20% 할인\n- 「{GLOVES}」 30% 할인",
            [
                claim(SALE, TYPO_MUFFLER, 20, f"{TYPO_MUFFLER} 20% 할인"),
                winter_claim(GLOVES, 30),
            ],
            id="괄호 없는 아이템 이름",
        ),
        pytest.param(
            f"{TYPO_SALE} 안내\n- 「{MUFFLER}」 20% 할인\n- 「{GLOVES}」 30% 할인",
            [
                winter_claim(MUFFLER, 20, TYPO_SALE),
                winter_claim(GLOVES, 30, TYPO_SALE),
            ],
            id="괄호 없는 세일 이름",
        ),
    ],
)
def test_one_letter_typo_outside_quotes_stays_unverifiable(notice, claims):
    """이름 대조는 「」『』 안의 이름만 읽는다. 괄호 밖의 오타를 판매에 이으면 아무도 짚지 않으므로
    잇지 않고 지금처럼 확인 불가로 막는다(#102)."""
    report = winter_notice(notice, claims)
    assert report.verdict == "blocked"
    assert flagged(report, "name") == []
    reasons = [
        f.reason for f in findings_of(report, "discount") if f.status == "unverifiable"
    ]
    assert any(r.startswith("설정에 같은 판매 조건이 없음") for r in reasons)


def test_one_letter_typo_in_heading_brackets_stays_unverifiable():
    """【】 머리말은 이름 대조가 읽지 않는다. 【初夏セル】은 판매에 잇지 않는다."""
    made = load_bundle(DEV / "dev-price-on-sale.json")
    notice = made["wording"]["notice"]["ja"]
    made["wording"]["notice"]["ja"] = notice.replace("【初夏セール】", "【初夏セル】")
    reply = {
        "claims": [
            claim(
                "初夏セル", "こもれびハンモック", 20, "「こもれびハンモック」が20%OFF！"
            )
        ]
    }
    report = check_bundle(made, StubLlm(reply))
    assert report.verdict == "blocked"
    [problem, *_] = [
        f for f in findings_of(report, "discount") if f.status == "unverifiable"
    ]
    assert problem.reason.startswith("설정에 같은 판매 조건이 없음")


@pytest.mark.parametrize(
    "push",
    [
        pytest.param(f"「{SALE}!」 지금 확인하세요", id="세일 이름에 느낌표"),
        pytest.param(f"「{SALE}♪」 진행 중", id="세일 이름에 음표"),
    ],
)
def test_decorated_sale_name_in_push_is_not_a_typo(push):
    report = winter_notice(
        WINTER["wording"]["notice"]["ko"],
        [winter_claim(MUFFLER, 20), winter_claim(GLOVES, 30)],
        push=push,
    )
    assert report.verdict == "releasable"
    assert flagged(report, "name") == []


N01 = load_bundle(DEV / "dev-mock-n01-fullwidth.json")
N01_MUFFLER = "「ゆきうさぎのマフラー」３０％ＯＦＦ"
N01_PIERCE = "「こおりの結晶ピアス」１５％ＯＦＦ"


def n01_names(old, new, targets=None):
    """n01 공지에서 old를 new로 바꾸고 판매 아이템 이름을 targets로 바꿔 이름 대조만 돌린다(LLM 없음)."""
    from agent.name import check_names

    made = copy.deepcopy(N01)
    notice = made["wording"]["notice"]["ja"]
    assert old in notice, old
    made["wording"]["notice"]["ja"] = notice.replace(old, new)
    for sale, target in zip(
        made["event_settings"]["sales"], targets or (), strict=False
    ):
        if target:
            sale["target"] = target
    return [f for f in check_names(made, None) if f.status != "match"]


@pytest.mark.parametrize(
    ("old", "new", "targets"),
    [
        pytest.param(
            "「冬のごほうびセール」で",
            "前回の「秋のごほうびセール」に続き、「冬のごほうびセール」で",
            None,
            id="지난 세일 이름",
        ),
        pytest.param(
            N01_PIERCE,
            N01_PIERCE + "\n次回「春のごほうびセール」もお楽しみに！",
            None,
            id="다음 세일 예고",
        ),
        pytest.param(
            N01_MUFFLER,
            "「ゆきうさぎのマフラー（白）」３０％ＯＦＦ\n"
            "※「ゆきうさぎのマフラー（黒）」はセール対象外です。",
            ["ゆきうさぎのマフラー（白）"],
            id="색만 다른 대상 외 아이템",
        ),
        pytest.param(
            N01_MUFFLER,
            "「しろねこのマフラー」３０％ＯＦＦ\n※「くろねこのマフラー」は対象外です。",
            ["しろねこのマフラー"],
            id="しろ와 くろ",
        ),
        pytest.param(
            N01_PIERCE,
            "「こおりの結晶ピアス（小）」１５％ＯＦＦ\n"
            "※「こおりの結晶ピアス（大）」は対象外です。",
            [None, "こおりの結晶ピアス（小）"],
            id="크기만 다른 대상 외 아이템",
        ),
        pytest.param(
            N01_PIERCE,
            "「白い帽子」１５％ＯＦＦ\n※「黒い帽子」は対象外です。",
            [None, "白い帽子"],
            id="네 글자 이름",
        ),
    ],
)
def test_other_real_name_beside_the_sale_name_is_only_a_warning(old, new, targets):
    """할인 판매 이름과 한 글자 다른 이름이 같은 문구에 맞는 이름과 함께 「」로 적혀 있으면 오타가 아니라
    다른 이름일 수 있다. 출고는 막지 않고 경고로 알린다."""
    flagged_names = n01_names(old, new, targets)
    assert [f.status for f in flagged_names] == ["warning"]


def test_sale_name_typo_without_the_right_name_beside_it_stays_critical():
    [name] = n01_names(N01_MUFFLER, "「ゆきうさぎのマフラ」３０％ＯＦＦ")
    assert name.status == "critical"
