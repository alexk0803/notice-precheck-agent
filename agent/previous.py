"""이전 공지 대조(2층, FR-10). 같은 머리말 아래 이전 공지에 있던 항목이 이번 공지에서 빠지면 짚는다. LLM은 쓰지 않는다.

머리말은 줄 첫머리의 【…】와 ■…다. 머리말 아래 항목은 줄, 。, ／로 나눈다. 머리말이 다르거나
머리말 표시가 없는 곳은 대조하지 않는다. 글 뜻이 같은지(3층)는 보지 않는다.
"""

import re
from dataclasses import dataclass, field

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.wording import original_lang, original_text, squash

CHECK = "previous_notice"
# 기준 답안(재현 2026-02-02 VIP 특전)이 쓰는 항목. 빠지면 자격에 걸려서 치명적이다
FIELD = "privilege"
# 줄 첫머리의 머리말. 【VIP特典】 뒤에 같은 줄로 적은 글은 그 머리말의 항목이다
BRACKET_HEADING = re.compile(r"【\s*([^】]+?)\s*】(.*)")
BULLET_HEADING = re.compile(r"■\s*(.+)")
# 항목을 나누는 곳. ASCII /는 날짜(4/8)에도 쓰여서 나누지 않는다
SPLIT = re.compile(r"[。／]")
# 항목 앞의 목록 표시. ・, -, •, *, 1., 1)
MARK = re.compile(r"^(?:[・•\-*]|\d+[.)．）])\s*")
JOIN = "／"


@dataclass
class Section:
    """머리말 하나와 그 아래 줄들. head는 머리말이 있는 줄 그대로다."""

    heading: str
    head: str
    lines: list[str] = field(default_factory=list)

    @property
    def items(self) -> list[str]:
        found = []
        for line in self.lines:
            for part in SPLIT.split(line):
                if item := MARK.sub("", part.strip()).strip(" 　、"):
                    found.append(item)
        return found

    @property
    def text(self) -> str:
        return "\n".join([self.head, *self.lines])


def sections(text: str) -> dict[str, Section]:
    """머리말(squash한 꼴)마다 그 아래 줄. 첫 머리말 앞의 줄은 버린다. 같은 머리말이 또 나오면 잇는다."""
    found: dict[str, Section] = {}
    current = None
    for line in text.splitlines():
        line = line.strip()
        if bracket := BRACKET_HEADING.match(line):
            heading, rest = bracket[1], bracket[2].strip()
        elif bullet := BULLET_HEADING.match(line):
            heading, rest = bullet[1].strip(), ""
        else:
            if current is not None and line:
                current.lines.append(line)
            continue
        current = found.setdefault(squash(heading), Section(heading, line))
        if rest:
            current.lines.append(rest)
    return found


def check_previous_notice(bundle: dict, llm: LlmClient) -> list[Finding]:
    """이전 공지와 이번 공지에 같은 머리말이 있으면 이전 항목이 이번 공지에 모두 있는지 본다.

    이번 공지의 그 머리말 아래 글에 이전 항목이 (전각·반각, 공백을 빼고) 들어 있으면 있는 것이다.
    """
    previous = bundle.get("previous_notice", {}).get(original_lang(bundle))
    if not previous:
        return []
    now = sections(original_text(bundle, "notice"))
    findings = []
    for key, before in sections(previous).items():
        if key not in now or not before.items:
            continue
        after = now[key]
        written = squash("\n".join(after.lines))
        dropped = [item for item in before.items if squash(item) not in written]
        heading = after.heading
        sides = (
            Side(f"notice[{heading}].{FIELD}", JOIN.join(after.items), after.text),
            Side(
                f"previous_notice[{heading}].{FIELD}",
                JOIN.join(before.items),
                before.text,
            ),
        )
        if dropped:
            status = mismatch_status(sides[0].ref)
            reason = (
                f"이전 공지의 「{heading}」 아래에 있던 {len(dropped)}개가 이번 공지에 없음: "
                + ", ".join(dropped)
            )
        else:
            status = "match"
            reason = f"이전 공지의 「{heading}」 아래 항목이 이번 공지에 모두 있음"
        findings.append(Finding(CHECK, status, sides, reason, "code", "compare"))
    return findings
