"""이름 대조. 문구의 「」 이름을 묶음 안의 이름과 맞춘다. LLM은 쓰지 않는다.

한 글자만 다른 이름은 짚는다. 할인율, 레시피 번호, 레어도 검사도 같은 규칙(near_name)으로
한 글자 다른 이름을 묶음 안의 이름에 이어서 값을 대조한다. 두 글자 이상 다르면 잇지 않는다(#102).
"""

import re
import unicodedata
from dataclasses import dataclass

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.weekday import DOCS
from agent.wording import fold, original_text

CHECK = "name"
FIELD = "name"
# 아이템 이름은 「」나 『』로 감싸 적는다
NAME = re.compile(r"[「『]([^「」『』\n]+)[」』]")
# 이보다 짧은 이름은 한 글자 차이가 흔해서 오타로 보지 않는다. 공백을 빼고 NFKC로 맞춘 글자 수다
MIN_LENGTH = 4
# 다른 글자가 영문이면 오타가 아니라 다른 아이템으로 본다. ステッカーA와 ステッカーB
LATIN = re.compile(r"[A-Za-z]")


def another_name(letter: str) -> bool:
    """두 이름의 다른 글자가 이것이면 한 글자 다른 이름으로 잇지 않는다.

    숫자(한자 숫자 포함)와 영문은 다른 아이템을 가른다. ステッカー1과 ステッカー2, レインコート二.
    글자가 아닌 것(！☆♪#・ 같은 기호와 문장부호)은 이름에 붙인 꾸밈이라 오타로 보지 않는다.
    """
    if not letter:
        return False
    if not unicodedata.category(letter).startswith("L") or LATIN.match(letter):
        return True
    return unicodedata.numeric(letter, None) is not None


@dataclass(frozen=True)
class KnownName:
    """묶음 안의 이름 하나. ref는 리포트에 쓰는 쪽, path는 묶음 안의 자리, on_sale은 할인 판매의 이름인가다."""

    name: str
    ref: str
    path: str
    on_sale: bool

    @property
    def source(self) -> str:
        """이유에 쓰는 출처. 리포트의 출처 칸(설정, 아이템 정보)과 같은 말이다."""
        return "아이템 정보" if self.ref.startswith("item_info[") else "설정"


def known_names(bundle: dict) -> dict[str, KnownName]:
    """묶음 안의 이름을 맞춰 보는 꼴(agent/wording.py의 fold)로 모은다. 같은 이름이 여러 곳에 있으면 앞의 것이 이긴다.

    판매(아이템, 세일 이름), 아이템 정보, 해금 대상, 일정, 이벤트 이름 순이다. 이벤트 이름은
    설정 쪽으로 적는다.
    """
    settings = bundle.get("event_settings", {})
    # (줄 목록, 이름 칸, 묶음 안의 자리, 할인 판매인가)
    sources = (
        (
            settings.get("sales", []),
            ("target", "sale_type"),
            "event_settings.sales",
            True,
        ),
        (bundle.get("item_info", []), ("name",), "item_info", False),
        (
            settings.get("unlock_conditions", []),
            ("target",),
            "event_settings.unlock_conditions",
            False,
        ),
        (settings.get("schedule", []), ("label",), "event_settings.schedule", False),
    )
    found = [
        (row[column], f"{table}[{i}].{column}", on_sale)
        for rows, columns, table, on_sale in sources
        for i, row in enumerate(rows)
        for column in columns
    ]
    found.append((bundle.get("event_name", ""), "event_name", False))
    names: dict[str, KnownName] = {}
    for name, path, on_sale in found:
        doc = "item_info" if path.startswith("item_info") else "event_settings"
        if isinstance(name, str) and (key := fold(name)):
            ref = f"{doc}[{name}].{FIELD}"
            names.setdefault(key, KnownName(name, ref, path, on_sale))
    return names


def letter_apart(a: str, b: str) -> tuple[str, str] | None:
    """두 이름이 정확히 한 글자(바뀜, 빠짐, 더함)만 다르면 다른 두 글자. 빠짐·더함의 빈 쪽은 ""다."""
    if a == b or abs(len(a) - len(b)) > 1:
        return None
    if len(a) == len(b):
        diff = [(x, y) for x, y in zip(a, b, strict=True) if x != y]
        return diff[0] if len(diff) == 1 else None
    short, long = (a, b) if len(a) < len(b) else (b, a)
    for i, letter in enumerate(long):
        if long[:i] + long[i + 1 :] == short:
            return ("", letter) if long is b else (letter, "")
    return None


def near_name(written: str, names: dict[str, KnownName]) -> KnownName | None:
    """written이 묶음 안의 이름 하나와만 한 글자 다르면 그 이름. 같은 이름이 있으면 None이다.

    두 이름 모두 MIN_LENGTH 글자 이상이어야 하고, 다른 글자가 숫자, 영문, 기호면 잇지 않는다(another_name).
    한 글자 다른 이름이 둘 이상이면 어느 것인지 몰라 잇지 않는다.
    """
    key = fold(written)
    if key in names or len(key) < MIN_LENGTH:
        return None
    close = [
        (other, diff)
        for other in names
        if len(other) >= MIN_LENGTH and (diff := letter_apart(key, other))
    ]
    if len(close) != 1:
        return None
    [(other, diff)] = close
    return None if any(another_name(letter) for letter in diff) else names[other]


def check_names(bundle: dict, llm: LlmClient) -> list[Finding]:
    """문구의 「」 이름마다 묶음 안의 같은 이름이면 일치, 한 글자만 다르면 짚는다.

    할인 판매의 이름이면 치명적, 그 밖은 경고다. 다만 같은 문구에 맞는 이름도 「」로 적혀 있으면 한 글자 다른
    이름은 오타가 아니라 다른 이름(지난 세일, 대상 외 아이템)일 수 있어 경고로 둔다. 묶음 안에 없는 이름은
    무엇인지 몰라 건너뛴다.
    """
    names = known_names(bundle)
    findings = []
    for doc in DOCS:
        if doc not in bundle["wording"]:
            continue
        seen = set()
        quoted = {fold(name) for name in NAME.findall(original_text(bundle, doc))}
        for match in NAME.finditer(original_text(bundle, doc)):
            written = match[1]
            if (key := fold(written)) in seen:
                continue
            seen.add(key)
            if (known := names.get(key)) is not None:
                status, reason = (
                    "match",
                    f"문구와 {known.source} 모두 「{known.name}」",
                )
            elif (known := near_name(written, names)) is not None:
                beside = fold(known.name) in quoted
                status = (
                    "critical"
                    if known.on_sale and not beside
                    else mismatch_status(known.ref)
                )
                reason = (
                    f"문구에는 「{written}」, {known.source}에는 「{known.name}」"
                    "(한 글자 다름)"
                )
            else:
                continue
            sides = (
                Side(f"{doc}[{written}].{FIELD}", written, match[0]),
                Side(known.ref, known.name, known.path),
            )
            findings.append(Finding(CHECK, status, sides, reason, "code", "compare"))
    return findings
