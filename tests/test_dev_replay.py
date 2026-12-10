"""개발용 묶음을 저장된 실제 응답으로 다시 돌려 기준대로인지 본다.

기준대로의 뜻은 구현 계획서 3.2이고, 자동 검증(tools/verify.py)과 같은 채점(eval/score.py)을 쓴다.
"""

import json

import pytest
from coverage_gap import uncovered

from agent import load_bundle
from agent.wording import original_lang
from tools.verify import KNOWN_GAPS_PATH, bundle_paths, load_known_gaps, score_path

DEV_BUNDLES = [path for folder, path in bundle_paths() if folder == "dev"]
# 저장된 실제 응답으로는 아직 기준대로가 아닌 묶음과 그 이유. 고치면 strict xfail이 알린다
KNOWN_GAPS = load_known_gaps()


def test_known_gaps_name_dev_bundles():
    assert set(KNOWN_GAPS) <= {p.stem for p in DEV_BUNDLES}, KNOWN_GAPS_PATH


@pytest.mark.parametrize("path", DEV_BUNDLES, ids=lambda p: p.stem)
def test_dev_bundle_replays_to_expected_answer(path, request):
    expected = json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text(encoding="utf-8")
    )
    if missing_checks := uncovered(expected):
        pytest.xfail(f"검사 없음: {', '.join(missing_checks)}")
    if gap := KNOWN_GAPS.get(path.stem):
        request.applymarker(pytest.mark.xfail(reason=gap["reason"], strict=True))
    score = score_path("dev", path)
    # 한국어 묶음의 응답은 아직 실제 호출로 기록하지 않았다. 일본어 묶음은 응답이 없으면 실패한다
    recording_missing = any(f.cause == "recording_missing" for f in score.faults)
    if recording_missing and original_lang(load_bundle(path)) == "ko":
        pytest.skip(f"한국어 묶음의 저장된 응답을 아직 기록하지 않음: {score.detail}")

    # 3.2는 이유 일치를 따로 세지만, 맞던 이유가 틀어지는 것도 새로 생긴 틀림으로 막는다
    assert score.as_expected and score.reason_match is not False, score
