"""goldset/의 묶음과 기준 답안이 bundle.schema.json을 따르는지 확인한다.

가린 묶음(holdout/)과 저장된 응답(responses/)은 읽지 않는다.
"""

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

GOLDSET = Path(__file__).resolve().parent.parent / "goldset"
SCHEMA = json.loads((GOLDSET / "bundle.schema.json").read_text(encoding="utf-8"))
BUNDLE_VALIDATOR = Draft202012Validator(SCHEMA)
EXPECTED_VALIDATOR = Draft202012Validator(
    {"$ref": "#/$defs/expected", "$defs": SCHEMA["$defs"]}
)


def visible(path):
    parts = path.relative_to(GOLDSET).parts
    return "holdout" not in parts and "responses" not in parts


BUNDLES = sorted(
    p
    for p in GOLDSET.rglob("*.json")
    if visible(p)
    and p.name != "bundle.schema.json"
    and not p.name.endswith(".expected.json")
)
EXPECTED = sorted(p for p in GOLDSET.rglob("*.expected.json") if visible(p))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def errors(validator, data):
    return [
        f"{list(e.absolute_path)}: {e.message}" for e in validator.iter_errors(data)
    ]


def test_goldset_has_bundles():
    assert BUNDLES


@pytest.mark.parametrize("path", BUNDLES, ids=lambda p: p.stem)
def test_bundle_follows_schema(path):
    bundle = load(path)
    assert errors(BUNDLE_VALIDATOR, bundle) == []
    assert bundle["bundle_id"] == path.stem
    assert path.with_name(f"{path.stem}.expected.json").exists()


@pytest.mark.parametrize("path", EXPECTED, ids=lambda p: p.stem)
def test_expected_follows_schema(path):
    expected = load(path)
    assert errors(EXPECTED_VALIDATOR, expected) == []
    assert expected["bundle_id"] == path.name.removesuffix(".expected.json")


def test_ref_pattern_lists_the_same_fields_as_field_enum():
    pattern = SCHEMA["$defs"]["ref"]["pattern"]
    fields = re.search(r"\\\.\(([^)]*)\)\$$", pattern).group(1).split("|")
    assert fields == SCHEMA["$defs"]["field"]["enum"]


@pytest.mark.parametrize(
    ("ref", "valid"),
    [
        ("notice[わんわんベーカリー/あなただけのセール].discount_pct", True),
        ("notice[応募期間].end_weekday", True),
        ("event_settings[応募期間].end_date", True),
        ("notice.discount_pct", False),
        ("ticket[応募期間].end_date", False),
        ("notice[応募[期間]].end_date", False),
        ("notice[応募期間].weekday", False),
    ],
)
def test_ref_format(ref, valid):
    validator = Draft202012Validator({"$ref": "#/$defs/ref", "$defs": SCHEMA["$defs"]})
    assert validator.is_valid(ref) is valid
