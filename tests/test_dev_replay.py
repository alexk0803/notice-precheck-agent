"""개발용 묶음을 저장된 실제 응답으로 다시 돌려 기준 답안대로 판정되는지 본다."""

import json
from pathlib import Path

import pytest

from agent import LlmClient, check_bundle, load_bundle

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
DEV_BUNDLES = sorted(p for p in DEV.glob("*.json") if not p.stem.endswith(".expected"))


def sides_of(finding):
    return {(side.ref, side.value) for side in finding.sides}


@pytest.mark.parametrize("path", DEV_BUNDLES, ids=lambda p: p.stem)
def test_dev_bundle_replays_to_expected_answer(path):
    expected = json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text(encoding="utf-8")
    )
    report = check_bundle(load_bundle(path), LlmClient("recorded", DEV / "responses"))

    assert report.verdict == expected["verdict"]
    for mismatch in expected["mismatches"]:
        want = {(side["ref"], side["value"]) for side in mismatch["sides"]}
        statuses = [f.status for f in report.findings if sides_of(f) == want]
        assert mismatch["severity"] in statuses, f"불일치를 못 찾음: {want}"
    unverifiable_refs = {
        side.ref
        for f in report.findings
        if f.status == "unverifiable"
        for side in f.sides
    }
    assert set(expected["missing"]) <= unverifiable_refs
