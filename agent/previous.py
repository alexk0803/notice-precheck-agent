"""이전 공지 대조(FR-10). 같은 특전 머리말 아래 이전 공지에 있던 항목이 이번 공지에서 빠지면 짚는다. LLM은 쓰지 않는다.

머리말은 줄 첫머리의 【…】와 ■…다. 특전 머리말(特典, 특전, 혜택으로 끝남)만 대조한다. 기간, 안내 문장처럼
공지마다 바뀌는 머리말은 대조하지 않는다. 머리말 아래 항목은 줄, 。, ／, 、로 나누고, ※ 주의 줄은 항목으로
세지 않는다. 글머리표 줄이 있으면 그 줄만 항목이고, 안내·맺음 문장은 세지 않는다. 항목 뒤에 빈 줄이 오고
글머리표가 없는 줄이 이어지면 머리말 아래가 끝난 것으로 본다. 머리말이 다르거나 머리말 표시가 없는 곳은
대조하지 않는다. 글 뜻이 같은지(글 뜻 대조)는 보지 않는다. 빠진 항목이 이번 공지의 새 항목과 비슷하면 표기가
바뀐 것일 수 있어 경고로 둔다.
"""

import difflib
import re
from dataclasses import dataclass, field

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.wording import fold, original_lang, original_text, squash

CHECK = "previous_notice"
# 기준 답안(재현 2026-02-02 VIP 특전)이 쓰는 항목. 빠지면 자격에 걸려서 치명적이다
FIELD = "privilege"
# 줄 첫머리의 머리말. 【VIP特典】 뒤에 같은 줄로 적은 글은 그 머리말의 항목이다
BRACKET_HEADING = re.compile(r"【\s*([^】]+?)\s*】(.*)")
BULLET_HEADING = re.compile(r"■\s*(.+)")
# 대조하는 머리말의 끝(squash한 꼴). 특전이 빠지면 자격에 걸린다
PRIVILEGE_HEADINGS = ("特典", "특전", "혜택")
# 항목을 나누는 곳. ASCII /는 날짜(4/8)에도 쓰여서 나누지 않는다
SPLIT = re.compile(r"[。／、]")
# 항목 앞의 목록 표시. ・, -, •, *, ●, ■, ✓, ▼ 같은 글머리표, 1., 1), (1), ①, 一、, 特典1：
MARK = re.compile(
    r"^(?:[・･•\-*●○◎◆◇■□★☆▶►▷✓✔▼▽▲△]|[(（]\d+[)）]|\d+[.)．）]|[①-⑳]"
    r"|[一二三四五六七八九十]+[、.．]|(?:特典|특전|혜택)\s*\d+\s*[：:])\s*"
)
# 이 글자로 시작하는 줄은 주의 문장이라 항목이 아니다
NOTE = "※"
# 항목을 감싸기도 하는 괄호. 있고 없고는 보지 않는다
QUOTES = str.maketrans(dict.fromkeys("「」『』"))
# 이번 공지의 항목이 이만큼 길고 이전 항목 안에 들어 있으면 말끝만 바꿔 쓴 같은 항목으로 본다
MIN_INNER = 4
# 이전 항목을 더 나누어 볼 때 쓰는 곳. ・는 이름 안에도 쓰여서 항목을 나눌 때는 쓰지 않고, 조각이 모두
# 이번 글에 있는지 볼 때만 쓴다. 壁紙・称号・ボイス와 壁紙／称号／ボイス
FRAGMENT = re.compile(r"[・,]")
# 빠진 항목이 이번 공지의 짝 없는 항목과 이만큼 비슷하면 표기가 바뀐 것으로 본다(difflib 비율)
REWORDED = 0.6
JOIN = "／"


@dataclass
class Section:
    """머리말 하나와 그 아래 줄들. head는 머리말이 있는 줄 그대로다."""

    heading: str
    head: str
    lines: list[str] = field(default_factory=list)

    @property
    def items(self) -> list[str]:
        """머리말 아래의 항목. 글머리표 줄이 있으면 그 줄만 세고, 없으면(문장으로 이은 특전) 모든 줄을 센다."""
        found = []
        marked = [line for line in self.lines if MARK.match(line)]
        for line in marked or self.lines:
            if line.startswith(NOTE):
                continue
            for part in SPLIT.split(MARK.sub("", line)):
                if item := MARK.sub("", part.strip()).strip(" 　"):
                    found.append(item)
        return found

    @property
    def text(self) -> str:
        return "\n".join([self.head, *self.lines])


def plain(text: str) -> str:
    """항목을 맞춰 보는 꼴. 전각·반각, 공백, 장음·물결표의 꼴, 「」『』를 보지 않는다."""
    return fold(text).translate(QUOTES)


def listed(lines: list[str], at: int) -> bool:
    """at 줄이 ■로 시작하는 줄 둘 이상이 이어진 목록 안에 있는가. 그러면 ■는 머리말이 아니라 글머리표다."""
    return any(
        0 <= i < len(lines) and lines[i].startswith("■") for i in (at - 1, at + 1)
    )


def sections(text: str) -> dict[str, Section]:
    """머리말(squash한 꼴)마다 그 아래 줄. 첫 머리말 앞의 줄은 버린다. 같은 머리말이 또 나오면 잇는다.

    머리말 아래에 ■ 줄이 둘 이상 이어지면 머리말이 아니라 그 머리말의 목록으로 읽는다. 항목 뒤에 빈 줄이 오고
    글머리표가 없는 줄(맺음말, 다음 안내)이 이어지면 머리말 아래가 끝난다. 글머리표 줄이 이어지면 같은 목록이다.
    """
    found: dict[str, Section] = {}
    current = None
    gap = False
    lines = [line.strip() for line in text.splitlines()]
    for at, line in enumerate(lines):
        if bracket := BRACKET_HEADING.match(line):
            heading, rest = bracket[1], bracket[2].strip()
        elif (bullet := BULLET_HEADING.match(line)) and not (
            current is not None and listed(lines, at)
        ):
            heading, rest = bullet[1].strip(), ""
        else:
            if current is None:
                continue
            if not line:
                gap = gap or bool(current.lines)
            elif gap and not MARK.match(line):
                current = None
            else:
                current.lines.append(line)
            continue
        current = found.setdefault(squash(heading), Section(heading, line))
        gap = False
        if rest:
            current.lines.append(rest)
    return found


def present(item: str, written: str, inner: list[str]) -> bool:
    """이전 항목 item이 이번 공지의 그 머리말 아래 글(written, plain한 꼴)에 있는가.

    그대로 들어 있거나, 이번 항목(inner)이 item 안에 들어 있거나(말끝만 바꿈), item을 ・와 ，로 더 나눈 조각이
    모두 들어 있으면 있는 것이다.
    """
    key = plain(item)
    if key in written or any(k in key for k in inner):
        return True
    fragments = [f for f in FRAGMENT.split(key) if f]
    return len(fragments) > 1 and all(f in written for f in fragments)


def reworded(dropped: list[str], before: list[str], after: list[str]) -> list[str]:
    """빠진 항목마다 이전 항목과 짝이 없는 이번 항목 가운데 가장 비슷한 것(REWORDED 이상). 하나라도 없으면 []다.

    이번 항목 하나는 빠진 항목 하나에만 짝짓는다.
    """
    olds = [plain(item) for item in before]
    loose = [
        item
        for item in after
        if not any(plain(item) in old or old in plain(item) for old in olds)
    ]
    pairs = []
    for item in dropped:
        scored = [
            (difflib.SequenceMatcher(None, plain(item), plain(new)).ratio(), new)
            for new in loose
        ]
        best = max(scored, default=(0.0, ""))
        if best[0] < REWORDED:
            return []
        loose.remove(best[1])
        pairs.append(best[1])
    return pairs


def check_previous_notice(bundle: dict, llm: LlmClient) -> list[Finding]:
    """이전 공지와 이번 공지에 같은 특전 머리말이 있으면 이전 항목이 이번 공지에 모두 있는지 본다.

    이번 공지의 그 머리말 아래 글에 이전 항목이 (plain한 꼴로) 들어 있으면 있는 것이다. 이번 공지의
    항목(MIN_INNER 글자 이상)이 이전 항목 안에 들어 있어도 있는 것이다. 말끝만 바꿔 쓴 경우다.
    빠진 항목마다 비슷한 새 항목이 있으면 표기가 바뀐 것일 수 있어 경고, 그 밖에는 치명적이다.
    """
    previous = bundle.get("previous_notice", {}).get(original_lang(bundle))
    if not previous:
        return []
    now = sections(original_text(bundle, "notice"))
    findings = []
    for key, before in sections(previous).items():
        if key not in now or not key.endswith(PRIVILEGE_HEADINGS) or not before.items:
            continue
        after = now[key]
        written = plain("\n".join(after.lines))
        inner = [k for item in after.items if len(k := plain(item)) >= MIN_INNER]
        dropped = [item for item in before.items if not present(item, written, inner)]
        heading = after.heading
        sides = (
            Side(f"notice[{heading}].{FIELD}", JOIN.join(after.items), after.text),
            Side(
                f"previous_notice[{heading}].{FIELD}",
                JOIN.join(before.items),
                before.text,
            ),
        )
        if dropped and (pairs := reworded(dropped, before.items, after.items)):
            status = "warning"
            reason = (
                f"이전 공지의 「{heading}」 아래에 있던 {len(dropped)}개가 이번 공지에 다르게 적힘: "
                + ", ".join(
                    f"{old} → {new}" for old, new in zip(dropped, pairs, strict=True)
                )
            )
        elif dropped:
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
