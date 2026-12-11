"""태그 검사. 문구의 해시태그를 설정의 미션 태그와 코드로 맞춰 본다. LLM은 쓰지 않는다."""

import difflib
import re

from agent.discount import squash
from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.weekday import DOCS, NOTATIONS, heading_of
from agent.wording import original_lang, original_text

CHECK = "tag"
# 해시태그. 전각 ＃도 받고, 공백과 괄호, 문장 부호에서 끊는다
HASHTAG = re.compile(r"[#＃][^\s#＃「」『』（）()【】、。，,！!？?]+")


def written_tags(bundle: dict) -> list[tuple[str, str | None, str]]:
    """문구의 (문서, 머리말, 태그). 머리말은 태그 줄 위의 가장 가까운 머리말이다."""
    notation = NOTATIONS[original_lang(bundle)]
    found = []
    for doc in DOCS:
        if doc not in bundle["wording"]:
            continue
        heading = None
        for line in original_text(bundle, doc).splitlines():
            if tags := HASHTAG.findall(line):
                found += [(doc, heading, tag) for tag in tags]
            else:
                heading = heading_of(notation, line) or heading
    return found


def check_tag(bundle: dict, llm: LlmClient) -> list[Finding]:
    """미션마다 문구에 같은 태그가 있으면 일치다. 없으면, 미션이 하나일 때만 문구에서 설정과
    가장 비슷한 태그를 그 미션의 태그로 보고 치명적으로 낸다. 미션이 여럿이면 어느 미션의
    태그인지 정할 수 없어 건너뛴다.

    대상 이름은 기간 검사처럼 태그 줄 위의 머리말이고, 머리말이 없으면 설정의 mission_id다.
    """
    missions = bundle["event_settings"].get("missions", [])
    written = written_tags(bundle)
    # 대조할 쌍이 처음부터 없으면 검사 항목을 만들지 않는다(FR-17)
    if not missions or not written:
        return []
    findings = []
    for index, mission in enumerate(missions):
        configured = mission["tag"]
        same = [w for w in written if squash(w[2]) == squash(configured)]
        if same:
            hit, status = same[0], "match"
            reason = f"문구와 설정의 태그가 {configured}로 같음"
        elif len(missions) == 1:
            hit = max(written, key=lambda w: similarity(w[2], configured))
            status = mismatch_status(f"{hit[0]}[{CHECK}].{CHECK}")
            reason = f"문구는 {hit[2]}, 설정은 {configured}"
        else:
            continue
        doc, heading, tag = hit
        name = heading or mission["mission_id"]
        sides = (
            Side(f"{doc}[{name}].{CHECK}", tag, tag),
            Side(
                f"event_settings[{name}].{CHECK}",
                configured,
                f"event_settings.missions[{index}].{CHECK}",
            ),
        )
        findings.append(Finding(CHECK, status, sides, reason, "code", "compare"))
    return findings


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, squash(a), squash(b)).ratio()
