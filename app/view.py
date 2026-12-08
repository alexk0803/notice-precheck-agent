"""화면이 쓰는 순수 함수. Streamlit을 부르지 않아서 시험에서 바로 불러 쓴다."""

import copy
from datetime import date, datetime
from pathlib import Path

from agent import Finding, Side, load_bundle
from agent.weekday import KO_WEEKDAYS
from agent.wording import original_lang

# 심사위원이 처음 여는 화면. 할인율과 요일이 둘 다 틀린 한국어 장면을 먼저 보인다
FIRST_SAMPLE = "dev-ko-winter-sale"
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
LANG_LABEL = {"ja": "일본어", "ko": "한국어"}
# ref의 마지막 칸. 목록은 goldset/bundle.schema.json의 $defs/field와 같다
FIELD_LABEL = {
    "discount_pct": "할인율",
    "price": "가격",
    "list_price": "정가",
    "start_date": "시작 날짜",
    "start_weekday": "시작 요일",
    "end_date": "끝 날짜",
    "end_weekday": "끝 요일",
    "start_time": "시작 시각",
    "end_time": "끝 시각",
    "rarity": "레어도",
    "recipe_no": "레시피 번호",
    "replica_eligible": "레플리카 가능 여부",
    "unlock_condition": "해금 조건",
    "tag": "태그",
    "schedule": "일정",
    "privilege": "특전",
    "audience_condition": "발송 조건",
    "audience_count": "발송 인원",
}
# 설정 안의 경로(event_settings.sales[0].discount_pct)에 나오는 칸 이름
SETTINGS_LABEL = {
    "event_settings": "설정",
    "period": "기간",
    "start": "시작",
    "end": "끝",
    "sales": "판매",
    "prices": "가격",
    "unlock_conditions": "해금 조건",
    "schedule": "일정",
    "missions": "미션",
    "items": "아이템",
}


def load_samples(folder: Path) -> dict[str, dict]:
    """샘플 폴더의 묶음을 bundle_id 순으로 읽는다. 기준 답안 파일은 건너뛴다."""
    paths = sorted(p for p in folder.glob("*.json") if not p.stem.endswith(".expected"))
    bundles = (load_bundle(p) for p in paths)
    return {b["bundle_id"]: b for b in bundles}


def first_sample_index(bundle_ids: list[str]) -> int:
    """처음 고를 샘플의 위치. FIRST_SAMPLE이 없으면 맨 앞 샘플이다."""
    return bundle_ids.index(FIRST_SAMPLE) if FIRST_SAMPLE in bundle_ids else 0


def sample_label(bundle: dict) -> str:
    """ "[한국어] 겨울맞이 감사 세일 (dev-ko-winter-sale)"처럼 원문 언어를 앞에 붙인다."""
    lang = LANG_LABEL[original_lang(bundle)]
    return f"[{lang}] {bundle['event_name']} ({bundle['bundle_id']})"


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


def headline(verdict: str, previous: str | None, findings) -> str:
    """ "차단 · 치명적 1 · 경고 0 · 확인 불가 0". 출고 가능이면 판정만 쓴다."""
    line = verdict_line(verdict, previous)
    return f"{line} · {count_line(findings)}" if verdict == "blocked" else line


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


def field_of(ref: str) -> str:
    return ref.rpartition(".")[2]


def side_source(ref: str) -> str:
    """notice[아이템/세일].discount_pct를 "공지 · 아이템/세일 · 할인율"로 읽는다.

    정할 수 없는 대상(*)은 ?로 쓴다. *는 화면의 마크다운에서 기울임이 된다.
    """
    doc, _, rest = ref.partition("[")
    target, _, field = rest.rpartition("].")
    target = target.replace("*", "?")
    return f"{DOC_LABEL.get(doc, doc)} · {target} · {FIELD_LABEL.get(field, field)}"


def value_text(ref: str, value) -> str:
    """할인율에는 %를, 날짜에는 계산한 요일을 붙인다. 2025-05-06 → "2025-05-06 (화)"."""
    field = field_of(ref)
    if value is None:
        return "없음"
    if field == "discount_pct":
        return f"{value}%"
    if field.endswith("_date"):
        return f"{value} ({KO_WEEKDAYS[date.fromisoformat(value).weekday()]})"
    return str(value)


def quote_text(side: Side) -> str | None:
    """문구 쪽은 원문 부분을 그대로, 설정 쪽은 설정 안의 경로를 "설정 › 판매 1 › 할인율"로 읽는다."""
    if side.quote is None or not side.ref.startswith("event_settings["):
        return side.quote
    parts = []
    for part in side.quote.split("."):
        name, _, index = part.partition("[")
        label = SETTINGS_LABEL.get(name) or FIELD_LABEL.get(name, name)
        parts.append(f"{label} {int(index.rstrip(']')) + 1}" if index else label)
    return " › ".join(parts)


def period_text(period: dict) -> str:
    """설정의 기간을 "2025-04-27 15:00 ~ 2025-05-06 23:59"로 쓴다."""
    start, end = (
        datetime.fromisoformat(period[k]).strftime("%Y-%m-%d %H:%M")
        for k in ("start", "end")
    )
    return f"{start} ~ {end}"
