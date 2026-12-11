"""정가 검사. 설정의 판매가를 아이템 정보의 정가와 코드로 맞춰 본다. LLM은 쓰지 않는다."""

from agent.discount import clean, squash
from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status

CHECK = "price"


def item_path(position: int | None, field: str) -> str | None:
    """아이템 정보 안의 경로(item_info[0].list_price). 아이템 정보에 없는 아이템이면 None이다."""
    return None if position is None else f"item_info[{position}].{field}"


def sale_prices(list_price: int, pct: int) -> tuple[int, int]:
    """정가에서 할인율만큼 뺀 값의 버림과 올림. 반올림은 언제나 둘 중 하나와 같다."""
    hundredths = list_price * (100 - pct)
    return hundredths // 100, -(-hundredths // 100)


def check_price(bundle: dict, llm: LlmClient) -> list[Finding]:
    settings = bundle["event_settings"]
    item_info = bundle.get("item_info", [])
    # 아이템 id → (아이템 정보 안의 위치, 아이템). 위치는 근거 행에 원본 자리로 적는다
    info = {item["item_id"]: (i, item) for i, item in enumerate(item_info)}
    # 세일에 걸린 아이템의 판매가는 정가에서 할인율만큼 뺀 값이어도 맞다.
    # 이름은 할인 검사와 같이 「」를 벗겨 맞춘다
    item_names = {squash(clean(item["name"])) for item in item_info}
    sales_by_target: dict[str, list[dict]] = {}
    for sale in settings.get("sales", []):
        sales_by_target.setdefault(squash(clean(sale["target"])), []).append(sale)
    # 대상이 아이템 이름이 아닌 세일(가챠·상점 세일)은 어느 아이템이 드는지 설정에 없다.
    # 그래서 대상으로 이름이 걸리지 않은 아이템은 이 세일들 가운데 하나로 깎였어도 맞다고 본다(#100)
    open_sales = [
        sale
        for target, group in sales_by_target.items()
        if target not in item_names
        for sale in group
    ]
    findings = []
    for index, row in enumerate(settings.get("prices", [])):
        position, item = info.get(row["item_id"], (None, {}))
        # 아이템 정보에 없는 아이템은 이름을 몰라 item_id를 대상 자리에 쓴다
        name = item.get("name", row["item_id"])
        # 아이템 이름이 세일 대상이면 그 세일의 할인율로만 맞춘다
        sales = sales_by_target.get(squash(clean(name)), open_sales)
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
        elif sale := next(
            (s for s in sales if price in sale_prices(list_price, s["discount_pct"])),
            None,
        ):
            status = "match"
            reason = (
                f"설정 판매가 {price}은 아이템 정보 정가 {list_price}에서 "
                f"「{clean(sale['target'])}/{clean(sale['sale_type'])}」 "
                f"{sale['discount_pct']}% 할인한 값과 같음"
            )
        else:
            status = mismatch_status(sides[0].ref)
            reason = f"설정 판매가 {price}은 아이템 정보 정가 {list_price}과 다름"
            if sales:
                reason = (
                    f"설정 판매가 {price}은 아이템 정보 정가 {list_price}과 다르고, "
                    f"{discounted(list_price, sales)}과도 다름"
                )
        findings.append(Finding(CHECK, status, sides, reason, "code", "compare"))
    return findings


def discounted(list_price: int, sales: list[dict]) -> str:
    """이유에 적는 세일 할인가. "20%로 계산한 960", 끝수가 있으면 "30%로 계산한 699~700"이다."""
    parts = []
    for pct in sorted({s["discount_pct"] for s in sales}):
        low, high = sale_prices(list_price, pct)
        parts.append(f"{pct}%로 계산한 {low if low == high else f'{low}~{high}'}")
    return ", ".join(parts)
