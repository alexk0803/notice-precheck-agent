"""문구에서 아이템 이름에 붙여 적은 값(레시피 번호, 레어도)을 아이템 정보와 맞추는 공용 부분. LLM은 쓰지 않는다."""

from collections.abc import Callable, Iterator

from agent.name import NAME, known_names, near_name
from agent.price import item_path
from agent.report import Finding, Side, mismatch_status
from agent.weekday import DOCS
from agent.wording import clean, fold, original_text, squash

# 이유에 쓰는 항목 이름
FIELD_LABEL = {"recipe_no": "레시피 번호", "rarity": "레어도"}
# 문구 원문에서 (아이템 이름, 값, 원문 부분)을 읽는 함수
Reader = Callable[[str], Iterator[tuple[str, str, str]]]


def named_before(text: str, at: int) -> str | None:
    """at 자리의 값 앞에 적힌 아이템 이름.

    값이 있는 줄에 이름이 있으면 그 줄에서 값 앞의 가장 가까운 것이고, 그 줄에 이름이 값 뒤에만
    있으면 어느 아이템인지 몰라 None이다. 줄에 이름이 없으면 앞 줄들에서 가장 가까운 것이다.
    """
    line_start = text.rfind("\n", 0, at) + 1
    line_end = text.find("\n", at)
    if before := NAME.findall(text, line_start, at):
        return before[-1]
    if NAME.search(text, at, len(text) if line_end < 0 else line_end):
        return None
    earlier = NAME.findall(text, 0, line_start)
    return earlier[-1] if earlier else None


def check_item_field(
    bundle: dict,
    check: str,
    field: str,
    read: Reader,
) -> list[Finding]:
    """문구에서 읽은 값을 아이템 정보의 같은 칸과 맞춘다. 전각·반각, 공백, 장음·물결표의 꼴은 보지 않는다.

    아이템 정보의 이름과 한 글자만 다르면(agent/name.py의 near_name) 그 아이템으로 이어 대조한다.
    한 글자 차이는 이름 대조가 짚는다. 그 밖에 아이템 정보에 없는 이름은 어느 아이템인지 몰라 건너뛴다.
    아이템은 있는데 그 칸이 비었으면 대조할 근거가 없어 확인 불가다.
    """
    items = {
        fold(clean(item["name"])): (i, item)
        for i, item in enumerate(bundle.get("item_info", []))
    }
    names = known_names(bundle)
    label = FIELD_LABEL[field]
    findings = []
    for doc in DOCS:
        if doc not in bundle["wording"]:
            continue
        for written_name, value, quote in read(original_text(bundle, doc)):
            if (hit := items.get(fold(clean(written_name)))) is None:
                near = near_name(clean(written_name), names)
                if near is None or (hit := items.get(fold(near.name))) is None:
                    continue
            position, item = hit
            name, listed = item["name"], item.get(field)
            sides = (
                Side(f"{doc}[{name}].{field}", value, quote),
                Side(f"item_info[{name}].{field}", listed, item_path(position, field)),
            )
            if listed is None:
                status = "unverifiable"
                reason = f"{label}: 문구에는 {value}, 아이템 정보에는 값이 없음"
            elif squash(value) == squash(listed):
                status, reason = "match", f"{label}: 문구와 아이템 정보 모두 {listed}"
            else:
                status = mismatch_status(sides[0].ref)
                reason = f"{label}: 문구에는 {value}, 아이템 정보에는 {listed}"
            findings.append(Finding(check, status, sides, reason, "code", "compare"))
    return findings
