"""개발용 묶음을 저장된 실제 응답으로 다시 돌려 기준 답안대로 판정되는지 본다."""

import json
from pathlib import Path

import pytest
from coverage_gap import uncovered

from agent import LlmClient, check_bundle, load_bundle
from agent.llm import RecordingNotFound
from agent.wording import original_lang

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
DEV_BUNDLES = sorted(p for p in DEV.glob("*.json") if not p.stem.endswith(".expected"))
# 저장된 실제 응답으로는 아직 기준 답안대로 판정되지 않는 묶음과 그 이유(#61). 고치면 strict xfail이 알린다
KNOWN_GAPS = {
    "dev-mock-n02-wari": "한 문장의 두 번째 아이템 근거를 모델이 이어 붙여 만들어 확인 불가가 됨",
    "dev-mock-n03-hangaku": "半額은 공지에서 센 할인율(notice_rates)에 들어가지 않아 확인 불가가 됨",
    "dev-mock-u03-max-rate": "最大30%OFF를 모델이 30으로 단정해 확인 불가가 나오지 않음",
}


def sides_of(finding):
    return {(side.ref, side.value) for side in finding.sides}


class Replay(LlmClient):
    """저장된 응답을 재생하고, 없어서 못 찾은 호출을 남긴다."""

    def __init__(self):
        super().__init__("recorded", DEV / "responses")
        self.not_found = []

    def extract(self, instruction, text):
        try:
            return super().extract(instruction, text)
        except RecordingNotFound as error:
            self.not_found.append(str(error))
            raise


@pytest.mark.parametrize("path", DEV_BUNDLES, ids=lambda p: p.stem)
def test_dev_bundle_replays_to_expected_answer(path, request):
    expected = json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text(encoding="utf-8")
    )
    if missing_checks := uncovered(expected):
        pytest.xfail(f"검사 없음: {', '.join(missing_checks)}")
    if gap := KNOWN_GAPS.get(path.stem):
        request.applymarker(pytest.mark.xfail(reason=gap, strict=True))
    bundle = load_bundle(path)
    llm = Replay()
    report = check_bundle(bundle, llm)
    # 한국어 묶음의 응답은 아직 실제 호출로 기록하지 않았다. 일본어 묶음은 응답이 없으면 실패한다
    if llm.not_found and original_lang(bundle) == "ko":
        pytest.skip(f"한국어 묶음의 저장된 응답을 아직 기록하지 않음: {llm.not_found}")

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
