"""화면이 쓰는 순수 함수. Streamlit을 부르지 않아서 시험에서 바로 불러 쓴다."""

import copy
from pathlib import Path

from agent import Finding, load_bundle
from agent.wording import original_lang

WORDING_DOCS = ("notice", "entry_form", "push")
DOC_LABEL = {
    "notice": "공지",
    "entry_form": "응모 폼",
    "push": "PUSH",
    "event_settings": "설정",
    "item_info": "아이템 정보",
    "previous_notice": "이전 공지",
    "audience_summary": "발송 대상",
}
MODE_LABEL = {"recorded": "저장된 응답", "fake": "가짜 실패", "live": "실제 호출"}
VERDICT_LABEL = {"blocked": "차단", "releasable": "출고 가능"}
STATUS_LABEL = {
    "critical": "치명적",
    "unverifiable": "확인 불가",
    "warning": "경고",
    "match": "일치",
}
# 5.3의 색. 일치는 접어 두므로 색이 없다
STATUS_COLOR = {"critical": "red", "unverifiable": "gray", "warning": "orange"}
CARD_ORDER = ("critical", "unverifiable", "warning")
CHECK_LABEL = {"discount": "할인율", "weekday": "요일"}
METHOD_LABEL = {"code": "코드로 판정", "llm": "LLM이 뽑고 코드가 대조"}


def load_samples(folder: Path) -> dict[str, dict]:
    """샘플 폴더의 묶음을 bundle_id 순으로 읽는다. 기준 답안 파일은 건너뛴다."""
    paths = sorted(p for p in folder.glob("*.json") if not p.stem.endswith(".expected"))
    bundles = (load_bundle(p) for p in paths)
    return {b["bundle_id"]: b for b in bundles}


def sample_label(bundle: dict) -> str:
    return f"{bundle['event_name']} ({bundle['bundle_id']})"


def edited_bundle(bundle: dict, wording: dict[str, str], discounts: list[int]) -> dict:
    """화면에서 고친 문구(원문)와 할인율을 넣은 사본. 원래 묶음은 그대로 둔다."""
    edited = copy.deepcopy(bundle)
    lang = original_lang(bundle)
    for doc, text in wording.items():
        edited["wording"][doc][lang] = text
    for row, pct in zip(edited["event_settings"].get("sales", []), discounts):
        row["discount_pct"] = pct
    return edited


def cards(findings) -> list[Finding]:
    """일치가 아닌 판정을 치명적, 확인 불가, 경고 순으로 놓는다."""
    shown = (f for f in findings if f.status != "match")
    return sorted(shown, key=lambda f: CARD_ORDER.index(f.status))


def count_line(findings) -> str:
    statuses = [f.status for f in findings]
    return " · ".join(
        f"{STATUS_LABEL[s]} {statuses.count(s)}"
        for s in ("critical", "warning", "unverifiable")
    )


def verdict_line(verdict: str, previous: str | None) -> str:
    """판정이 바뀌었으면 "차단 → 출고 가능"처럼 이전 판정을 앞에 붙인다."""
    label = VERDICT_LABEL[verdict]
    if previous and previous != verdict:
        return f"{VERDICT_LABEL[previous]} → {label}"
    return label


def side_source(ref: str) -> str:
    """notice[아이템/세일].discount_pct를 "공지 · 아이템/세일"로 읽는다."""
    doc, _, rest = ref.partition("[")
    target = rest.rpartition("]")[0]
    return f"{DOC_LABEL.get(doc, doc)} · {target}"


def value_text(value) -> str:
    return "없음" if value is None else str(value)
