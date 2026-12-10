"""레플리카 검사. 설정이 레플리카를 허용한 아이템이 아이템 정보에서도 레플리카 가능인지 코드로 본다. LLM은 쓰지 않는다."""

from agent.llm import LlmClient
from agent.price import item_path
from agent.report import Finding, Side, mismatch_status

CHECK = "replica"


def check_replica(bundle: dict, llm: LlmClient) -> list[Finding]:
    info = {
        item["item_id"]: (i, item) for i, item in enumerate(bundle.get("item_info", []))
    }
    findings = []
    for index, row in enumerate(bundle["event_settings"].get("items", [])):
        position, item = info.get(row["item_id"], (None, {}))
        # 아이템 정보에 없는 아이템은 이름을 몰라 item_id를 대상 자리에 쓴다
        name = item.get("name", row["item_id"])
        allowed, eligible = row["replica_allowed"], item.get("replica_eligible")
        # 설정 칸 이름은 replica_allowed지만 기준 답안은 양쪽을 같은 항목 replica_eligible로 쓴다
        sides = (
            Side(
                f"event_settings[{name}].replica_eligible",
                allowed,
                f"event_settings.items[{index}].replica_allowed",
            ),
            Side(
                f"item_info[{name}].replica_eligible",
                eligible,
                item_path(position, "replica_eligible"),
            ),
        )
        if not item:
            status = "unverifiable"
            reason = f"아이템 정보에 {row['item_id']}가 없어 레플리카 가능 여부를 맞춰 볼 수 없음"
        elif eligible is None:
            status, reason = "unverifiable", "아이템 정보에 레플리카 가능 여부가 없음"
        elif allowed and not eligible:
            status = mismatch_status(sides[1].ref)
            reason = "설정은 레플리카 허용인데 아이템 정보는 레플리카 불가"
        else:
            status = "match"
            reason = (
                f"설정은 레플리카 {'허용' if allowed else '불허'}, "
                f"아이템 정보는 레플리카 {'가능' if eligible else '불가'}"
            )
        findings.append(Finding(CHECK, status, sides, reason, "code", "compare"))
    return findings
