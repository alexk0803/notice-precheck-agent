"""사람 비교 카드가 공정하고, 답을 채점할 수 있고, 내용을 보지 않고 대조할 수 있는지 확인한다.

가린 묶음 대신 dev의 정상·확인 불가 묶음을 임시 holdout으로 복사해 쓴다.
"""

import json
import re
import shutil
import traceback
import zipfile
from pathlib import Path

import pytest

from eval.human import render

REPO = Path(__file__).resolve().parents[1]
GOLDSET = REPO / "goldset"
FORBIDDEN = ("bundle_id", "event_name", "source", "fabricated", "expected")
KIND_WORDS = ("repro", "normal", "unverifiable")


def stand_ins(missing):
    """기준 답안에 어긋남이 없고, missing이 있거나(확인 불가) 없는(정상) dev 묶음."""
    found = []
    for path in sorted((GOLDSET / "dev").glob("*.expected.json")):
        expected = json.loads(path.read_text(encoding="utf-8"))
        if not expected["mismatches"] and bool(expected["missing"]) == missing:
            found.append(path.with_name(path.name.replace(".expected", "")))
    return found


def make_goldset(root, normal=10, unverifiable=3):
    shutil.copytree(GOLDSET / "repro", root / "repro")
    holdout = root / "holdout"
    holdout.mkdir()
    for path in stand_ins(False)[:normal] + stand_ins(True)[:unverifiable]:
        shutil.copy(path, holdout / path.name)
        expected = path.with_name(path.stem + ".expected.json")
        shutil.copy(expected, holdout / expected.name)
    return root


def card_for(path, label_pack=1, number=1):
    c = render.Card(label_pack, number, path, "repro", render.bundle_digest(path))
    return render.card(render.load_bundle(path), c)


def test_card_does_not_include_answer_or_source_metadata(tmp_path):
    bundle = {
        "bundle_id": "private-bundle-name",
        "event_name": "PRIVATE-EVENT-TITLE",
        "lang": "ko",
        "wording": {"notice": {"ko": "Public notice"}},
        "event_settings": {"sale": {"discount_pct": 20}},
        "source": "PRIVATE-SOURCE",
        "fabricated": True,
        "expected": "PRIVATE-ANSWER",
    }
    c = render.Card(1, 3, tmp_path / "x.json", "unverifiable", "ab" * 32)
    rendered = render.card(bundle, c)
    assert "Public notice" in rendered
    for secret in ("private-bundle-name", "PRIVATE-EVENT-TITLE", "PRIVATE-SOURCE"):
        assert secret not in rendered
    assert "PRIVATE-ANSWER" not in rendered
    for word in FORBIDDEN + KIND_WORDS:
        assert word not in rendered


def test_original_and_translation_share_a_row_and_settings_are_numbered():
    rendered = card_for(GOLDSET / "repro" / "repro-2026-08-31-mission-tag.json")
    rows = re.findall(r"<tr>.*?</tr>", rendered)
    assert any("#ポケコロ15周年記念" in r and "#포케코로15주년기념" in r for r in rows)
    assert any(
        "<td class='no'>S" in r
        and "<td>미션 1 › 태그</td>" in r
        and "<td>#ポケコロ15周年</td>" in r
        for r in rows
    )


def test_empty_settings_say_so_without_a_blank_row():
    # 레시피 번호 재현 묶음은 설정이 비어 있다. 이름 없는 S1 줄 대신 비어 있다고 쓴다
    rendered = card_for(GOLDSET / "repro" / "repro-2025-12-08-recipe-no.json")
    settings = rendered.split("<h2>설정</h2>", 1)[1].split("</section>", 1)[0]
    assert "값이 없어요" in settings
    assert "<td class='no'>S1</td>" not in settings


def schema_properties(node, defs):
    if "$ref" in node:
        node = defs[node["$ref"].rsplit("/", 1)[1]]
    for key, child in node.get("properties", {}).items():
        yield key
        yield from schema_properties(child, defs)
    if isinstance(node.get("items"), dict):
        yield from schema_properties(node["items"], defs)


def test_every_schema_field_has_a_korean_label():
    schema = json.loads((GOLDSET / "bundle.schema.json").read_text(encoding="utf-8"))
    keys = {
        key
        for section in ("event_settings", "item_info", "audience_summary")
        for key in schema_properties(schema["properties"][section], schema["$defs"])
    }
    assert keys
    assert keys - render.CARD_LABEL.keys() == set()


def pack_view(cards):
    return {
        pack: [c for c in cards if c.pack == pack]
        for pack in range(1, render.PACKS + 1)
    }


@pytest.mark.parametrize(
    ("normal", "unverifiable", "sizes", "per_pack"),
    [(10, 3, [9, 9, 8], ("unverifiable", 1)), (6, 0, [7, 6, 6], ("normal", 2))],
)
def test_plan_splits_into_three_packs(tmp_path, normal, unverifiable, sizes, per_pack):
    kinds = render.collect(make_goldset(tmp_path, normal, unverifiable))
    cards = render.plan(kinds)
    packs = pack_view(cards)
    assert [len(packs[p]) for p in packs] == sizes
    kind, count = per_pack
    assert all(sum(c.kind == kind for c in packs[p]) == count for p in packs)
    assert [c.number for c in packs[1]] == list(range(1, sizes[0] + 1))
    assert sorted(c.path for c in cards) == sorted(
        p for paths in kinds.values() for p in paths
    )
    assert render.plan(kinds) == cards
    other = pack_view(render.plan(kinds, seed=render.SEED + 1))
    assert any([c.path for c in other[p]] != [c.path for c in packs[p]] for p in packs)


def test_collect_rejects_too_few_normal_bundles(tmp_path):
    with pytest.raises(ValueError):
        render.collect(make_goldset(tmp_path, normal=5, unverifiable=0))


MARKER = "HOLDOUT-MARKER-7f3a"


@pytest.mark.parametrize(
    ("broken", "check_reads_it"),
    [
        # JSON이 아니면 만들 때도 대조할 때도 읽지 못한다
        (lambda bundle: "{" + json.dumps(MARKER) + ": ", True),
        # 형식만 틀리면 대조는 내용이 바뀐 카드로 센다
        (lambda bundle: json.dumps({**bundle, "lang": MARKER}), False),
    ],
)
def test_broken_holdout_error_hides_content_and_file_name(
    tmp_path, broken, check_reads_it
):
    goldset = make_goldset(tmp_path)
    path = render.bundle_files(goldset / "holdout")[4]
    path.write_text(broken(json.loads(path.read_text(encoding="utf-8"))), "utf-8")
    hashes = tmp_path / "hashes.csv"
    hashes.write_text("벌,카드,확인 번호\n", encoding="utf-8")

    actions = [lambda: render.collect(goldset)]
    if check_reads_it:
        actions.append(lambda: render.check(hashes, goldset))
    for action in actions:
        with pytest.raises(ValueError) as error:
            action()
        screen = "".join(traceback.format_exception(error.value))
        assert "가린 묶음 5번째 파일" in screen
        assert MARKER not in screen
        assert path.stem not in screen


def test_generate_writes_packs_and_check_detects_changed_content(
    tmp_path, monkeypatch, capsys
):
    goldset = make_goldset(tmp_path / "goldset")
    private = tmp_path / "private"
    monkeypatch.setattr(render, "PRIVATE", private)
    out = private / "cards"
    render.generate(out, goldset=goldset)
    assert sorted(p.name for p in out.iterdir()) == [
        "hashes.csv",
        "pack-1.zip",
        "pack-2.zip",
        "pack-3.zip",
        "private-manifest.json",
    ]

    names = [p.stem for p in render.bundle_files(goldset / "repro")] + [
        p.stem for p in render.bundle_files(goldset / "holdout")
    ]
    shown = [(out / "hashes.csv").read_text(encoding="utf-8-sig")]
    for pack in (1, 2, 3):
        with zipfile.ZipFile(out / f"pack-{pack}.zip") as archive:
            members = archive.namelist()
            assert f"pack-{pack}/00-guide.html" in members
            assert f"pack-{pack}/answers.csv" in members
            assert f"pack-{pack}/questions.csv" in members
            assert f"pack-{pack}/{pack}-01.html" in members
            assert all(m.isascii() for m in members)
            shown += [archive.read(m).decode("utf-8-sig") for m in members]
    for text in shown:
        assert not any(name in text for name in names)

    hashes = out / "hashes.csv"
    assert render.check(hashes, goldset=goldset) == []

    manifest = json.loads((out / "private-manifest.json").read_text(encoding="utf-8"))
    label, entry = next(
        (label, e) for label, e in manifest.items() if e["kind"] == "normal"
    )
    path = goldset / "holdout" / f"{entry['bundle_id']}.json"
    bundle = json.loads(path.read_text(encoding="utf-8"))
    path.write_bytes(
        json.dumps(bundle, ensure_ascii=False, indent=4)
        .replace("\n", "\r\n")
        .encode("utf-8")
    )
    assert render.check(hashes, goldset=goldset) == []

    notice = bundle["wording"]["notice"]
    notice[next(iter(notice))] += "。"
    path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert render.check(hashes, goldset=goldset) == [label]
    printed = capsys.readouterr().out
    assert entry["bundle_id"] not in printed


@pytest.mark.parametrize(
    "argv", [["--out", "eval/private/x", "--check", "hashes.csv"], []]
)
def test_cli_needs_exactly_one_action(argv):
    with pytest.raises(SystemExit) as error:
        render.main(argv)
    assert error.value.code == 2
