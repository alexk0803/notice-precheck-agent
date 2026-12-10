"""레시피 번호와 레어도 검사. LLM 없이 문구에 적힌 값을 아이템 정보와 맞춘다."""

import pytest
from stub_llm import StubLlm, bundle, findings_of, pair

from agent import check_bundle

SOFA = {"item_id": "item-1", "name": "雲のソファ", "recipe_no": "2591"}
LANTERN = {"item_id": "item-2", "name": "月あかりのランタン", "rarity": "スーパーレア"}


def run(notice, items, check, lang=None):
    made = bundle(notice, lang=lang)
    made["item_info"] = list(items)
    stub = StubLlm()
    report = check_bundle(made, stub)
    assert stub.calls == 0
    return report, findings_of(report, check)


def test_recipe_number_differs_is_warning_and_releasable():
    report, [finding] = run(
        "「雲のソファ」のレシピ番号は2951です。", [SOFA], "recipe_no"
    )
    assert report.verdict == "releasable"
    assert finding.status == "warning"
    assert pair(finding) == {
        ("notice[雲のソファ].recipe_no", "2951"),
        ("item_info[雲のソファ].recipe_no", "2591"),
    }
    assert finding.reason == "레시피 번호: 문구에는 2951, 아이템 정보에는 2591"
    assert [s.quote for s in finding.sides] == [
        "レシピ番号は2951",
        "item_info[0].recipe_no",
    ]


@pytest.mark.parametrize(
    "notice",
    [
        pytest.param("・「雲のソファ」　レシピNo.２５９１", id="전각 숫자"),
        pytest.param(
            "「雲のソファ」のレシピを追加しました。\nレシピ番号：No.2591",
            id="앞 줄의 이름",
        ),
    ],
)
def test_recipe_number_written_another_way_matches(notice):
    _, [finding] = run(notice, [SOFA], "recipe_no")
    assert finding.status == "match"


def test_recipe_number_of_unknown_item_is_skipped():
    """아이템 정보에 없는 이름은 어느 아이템인지 몰라 건너뛴다."""
    _, findings = run("「星のベッド」のレシピ番号は2951です。", [SOFA], "recipe_no")
    assert findings == []


def test_recipe_number_missing_in_item_info_is_unverifiable():
    item = {"item_id": "item-1", "name": "雲のソファ"}
    report, [finding] = run("「雲のソファ」レシピNo.2951", [item], "recipe_no")
    assert finding.status == "unverifiable"
    assert report.verdict == "blocked"


def test_rarity_reads_whole_word_not_substring():
    """ウルトラレア 안의 レア를 따로 읽지 않는다."""
    report, [finding] = run(
        "「月あかりのランタン」（ウルトラレア）が「よぞらガチャ」に登場！",
        [LANTERN],
        "rarity",
    )
    assert report.verdict == "releasable"
    assert finding.status == "warning"
    assert pair(finding) == {
        ("notice[月あかりのランタン].rarity", "ウルトラレア"),
        ("item_info[月あかりのランタン].rarity", "スーパーレア"),
    }


def test_rarity_written_as_sentence():
    item = {"item_id": "item-2", "name": "月明かりのランタン", "rarity": "ノーマル"}
    _, [finding] = run("「月明かりのランタン」のレア度はレアです。", [item], "rarity")
    assert finding.status == "warning"
    assert finding.sides[0].value == "レア"


def test_bracket_that_is_not_rarity_is_skipped():
    _, findings = run("「月あかりのランタン」（期間限定）が登場！", [LANTERN], "rarity")
    assert findings == []


def test_rarity_missing_in_item_info_is_unverifiable():
    item = {"item_id": "item-2", "name": "月あかりのランタン"}
    report, [finding] = run("「月あかりのランタン」（スーパーレア）", [item], "rarity")
    assert finding.status == "unverifiable"
    assert finding.sides[1].value is None
    assert report.verdict == "blocked"


def test_korean_rarity_ignores_space():
    item = {"item_id": "item-2", "name": "달빛 랜턴", "rarity": "슈퍼레어"}
    _, [finding] = run("「달빛 랜턴」(슈퍼 레어)이 등장!", [item], "rarity", lang="ko")
    assert finding.status == "match"
