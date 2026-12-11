"""정가 검사. 설정의 판매가를 아이템 정보의 정가와 코드로 맞춰 본다. LLM은 쓰지 않는다."""

from agent.discount import clean, squash
from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status

CHECK = "price"


def item_path(position: int | None, field: str) -> str | None:
    """아이템 정보 안의 경로(item_info[0].list_price). 아이템 정보에 없는 아이템이면 None이다."""
    return None if position is None else f"item_info[{position}].{field}"


def check_price(bundle: dict, llm: LlmClient) -> list[Finding]:
    settings = bundle["event_settings"]
    # 아이템 id → (아이템 정보 안의 위치, 아이템). 위치는 근거 행에 원본 자리로 적는다
    info = {
        item["item_id"]: (i, item) for i, item in enumerate(bundle.get("item_info", []))
    }
    # 세일에 걸린 아이템의 판매가는 정가와 달라야 맞다. 할인가를 계산해 맞춰 보는 일은 뒤로 미룬다.
    # 이름은 할인 검사와 같이 「」를 벗겨 맞춘다
    on_sale = {squash(clean(sale["target"])) for sale in settings.get("sales", [])}
    findings = []
    for index, row in enumerate(settings.get("prices", [])):
        position, item = info.get(row["item_id"], (None, {}))
        # 아이템 정보에 없는 아이템은 이름을 몰라 item_id를 대상 자리에 쓴다
        name = item.get("name", row["item_id"])
        if squash(clean(name)) in on_sale:
            continue
        price, list_price = row["price"], item.get("list_price")
        sides = (
            Side(
                f"event_settings[{name}].price",
                price,
                f"event_settings.prices[{index}].price",
            ),
            Side(
                f"item_info[{name}].list_price",
                list_price,
                item_path(position, "list_price"),
            ),
        )
        if not item:
            status = "unverifiable"
            reason = f"아이템 정보에 {row['item_id']}가 없어 정가와 맞춰 볼 수 없음"
        elif list_price is None:
            status, reason = "unverifiable", "아이템 정보에 정가가 없음"
        elif price == list_price:
            status, reason = "match", f"설정 판매가와 아이템 정보 정가가 {price}로 같음"
        else:
            status = mismatch_status(sides[0].ref)
            reason = f"설정 판매가 {price}은 아이템 정보 정가 {list_price}과 다름"
        findings.append(Finding(CHECK, status, sides, reason, "code", "compare"))
    return findings
