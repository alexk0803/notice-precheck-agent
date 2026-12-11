"""개발용 묶음을 저장된 실제 응답으로 다시 돌려 기준대로인지 본다.

기준대로의 뜻은 구현 계획서 3.2이고, 자동 검증(tools/verify.py)과 같은 채점(eval/score.py)을 쓴다.
"""

import json

import pytest
from coverage_gap import uncovered

from agent import check_bundle, load_bundle
from agent.llm import DEFAULT_PROVIDER, PROVIDERS, LlmClient
from agent.wording import original_lang
from app.limits import DEMO_PROVIDER
from tools.verify import KNOWN_GAPS_PATH, bundle_paths, load_known_gaps, score_path

DEV_BUNDLES = [path for folder, path in bundle_paths() if folder == "dev"]
# 저장된 실제 응답으로는 아직 기준대로가 아닌 묶음과 그 이유. 고치면 strict xfail이 알린다
KNOWN_GAPS = load_known_gaps()
# 배포 데모는 DEMO_PROVIDER(Groq)의 저장된 응답으로 개발용 묶음을 샘플로 돌리고 기준 답안을 함께 보인다.
# 그 응답으로는 아직 기준대로가 아닌 묶음과 그 이유. 지시문을 바꿔야 고칠 수 있어 #61에 남는다
DEMO_GAPS = {
    "dev-mock-n02-wari": "한 문장에 아이템 둘이 있으면 두 번째 근거를 원문 그대로 인용하지 않아 확인 불가로 막음(#61)",
    "dev-mock-u03-max-rate": "最大30%OFF를 두 아이템 모두 30으로 단정해 확인 불가 이유가 기준 답안과 다름(#61)",
}


class AskedFor(LlmClient):
    """저장된 응답만 재생하면서, 검사가 찾은 응답 파일 이름을 모은다."""

    def __init__(self, responses_dir, provider):
        super().__init__(
            "recorded", responses_dir, False, provider, PROVIDERS[provider]
        )
        self.asked = set()

    def _replay(self, instruction, text):
        self.asked.add(self._path(instruction, text).stem)
        return super()._replay(instruction, text)


def test_every_saved_response_is_one_the_checks_ask_for():
    """저장된 응답(개발용, 재현)은 모두 지금 검사가 모델마다 묻는 (지시문, 문구)의 응답이다.

    지시문을 바꾸고 옛 응답을 지우지 않았거나, 쓰지 않는 응답을 올렸으면 실패한다.
    """
    asked, saved = set(), set()
    for folder, path in bundle_paths():
        responses = path.parent / "responses"
        saved |= {f"{folder}/{p.stem}" for p in responses.glob("*.json")}
        for provider in PROVIDERS:
            llm = AskedFor(responses, provider)
            check_bundle(load_bundle(path), llm)
            asked |= {f"{folder}/{key}" for key in llm.asked}
    assert saved <= asked


def test_known_gaps_name_dev_bundles():
    assert set(KNOWN_GAPS) <= {p.stem for p in DEV_BUNDLES}, KNOWN_GAPS_PATH


@pytest.mark.parametrize("path", DEV_BUNDLES, ids=lambda p: p.stem)
def test_dev_bundle_replays_to_expected_answer(path, request):
    gap = KNOWN_GAPS.get(path.stem)
    replays_to_expected(path, request, DEFAULT_PROVIDER, gap and gap["reason"])


@pytest.mark.parametrize("path", DEV_BUNDLES, ids=lambda p: p.stem)
def test_dev_bundle_replays_to_expected_answer_in_the_demo(path, request):
    """데모 화면은 판정 옆에 기준 답안을 보인다. 데모 모델의 저장된 응답으로도 둘이 같아야 한다."""
    replays_to_expected(path, request, DEMO_PROVIDER, DEMO_GAPS.get(path.stem))


def replays_to_expected(path, request, provider: str, gap: str | None):
    expected = json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text(encoding="utf-8")
    )
    if missing_checks := uncovered(expected):
        pytest.xfail(f"검사 없음: {', '.join(missing_checks)}")
    if gap:
        request.applymarker(pytest.mark.xfail(reason=gap, strict=True))
    score = score_path("dev", path, provider)
    # 한국어 묶음의 응답은 아직 실제 호출로 기록하지 않았다. 일본어 묶음은 응답이 없으면 실패한다
    recording_missing = any(f.cause == "recording_missing" for f in score.faults)
    if recording_missing and original_lang(load_bundle(path)) == "ko":
        pytest.skip(f"한국어 묶음의 저장된 응답을 아직 기록하지 않음: {score.detail}")

    # 3.2는 이유 일치를 따로 세지만, 맞던 이유가 틀어지는 것도 새로 생긴 틀림으로 막는다
    assert score.as_expected and score.reason_match is not False, score
