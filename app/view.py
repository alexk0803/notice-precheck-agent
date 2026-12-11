"""화면이 쓰는 순수 함수. Streamlit을 부르지 않아서 시험에서 바로 불러 쓴다."""

import copy
import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from html import escape
from pathlib import Path

from agent import Finding, Report, Side, load_bundle
from agent.check import covering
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
MODE_LABEL = {
    "recorded": "저장된 응답",
    "recorded_or_live": "저장된 응답, 없으면 실제 호출",
    "fake": "가짜 실패",
    "live": "실제 호출",
}
# 묶음 상태(5.4). 출고 가능과 차단은 리포트의 판정이고, 해제됨은 사람이 차단을 푼 것이다
STATE_LABEL = {"blocked": "차단", "releasable": "출고 가능", "unblocked": "해제됨"}
# 맨 위 흐름 띠. 주최 측이 물은 "무엇이 들어오고, AI가 무엇을 판단하고, 어디서 담당자가 확인하는지"
FLOW_STEPS = (
    "① 묶음 접수",
    "② AI가 값을 뽑고 코드가 대조·판정",
    "③ 담당자가 고치거나 사유를 적고 해제",
)
# 묶음 상태마다 지금 단계(FLOW_STEPS의 위치, 3이면 다 끝남)와 띠 아래 안내. 리포트가 없으면 None
FLOW_NOW = {
    None: (0, "샘플을 고르고 검수를 눌러 주세요."),
    "blocked": (
        2,
        "담당자를 기다려요. 번호마다 처리를 고르거나, 사유를 적고 차단을 풀어 주세요.",
    ),
    "releasable": (3, "출고 가능해요."),
    "unblocked": (3, "담당자가 차단을 풀었어요. 처리 기록에 남았어요."),
}
# 근거 행의 처리 버튼 셋(FR-18)과, 고르면 그 행에 나오는 안내. 에이전트는 아무것도 고치지 않는다(NFR-05)
CHOICE_LABEL = {
    "fix_wording": "문구를 고친다",
    "fix_settings": "설정을 고친다",
    "dismiss": "오탐으로 기각한다",
}
CHOICE_HINT = {
    "fix_wording": "위 근거 보기에서 문구를 고치고 검수를 다시 눌러 주세요.",
    "fix_settings": "위 근거 보기에서 설정을 고치고 검수를 다시 눌러 주세요.",
}
# 시연 장면 3의 비교표. 12/12 마지막 평가 1회와 사람 비교(3.4)로 채운다. 그 전에는 비워 둔다
COMPARISON_ROWS = (
    "사람",
    "공지만 LLM에 붙여 넣기",
    "묶음 전체를 LLM에 붙여 넣기",
    "에이전트",
)
COMPARISON_COLUMNS = (
    "재현 13 중 잡은 수",
    "정상 10 중 잘못 막은 수",
    "확인 불가 3 중 출고 가능으로 낸 수",
    "묶음당 시간",
)
# 비교표 수치 파일. 12/12에 eval.paste --score와 eval.comparison이 쓰고, 없으면 칸을 모두 미측정으로 둔다.
# 시험은 환경 변수 COMPARISON_FILE로 다른 파일을 가리킨다(tests/conftest.py)
COMPARISON_FILE = (
    Path(__file__).resolve().parent.parent / "eval" / "results" / "comparison.json"
)
COMPARISON_FILE_VAR = "COMPARISON_FILE"
UNMEASURED = "미측정"
UNMEASURED_NOTE = (
    "수치는 12/12 마지막 평가 1회와 사람 비교에서 채워요. 그 전에는 미측정으로 둬요."
)
# 수치가 하나라도 있으면 표 아래 첫 줄에 낸다. 채점 조건이 달라서 심사자가 표와 함께 읽는다(구현 계획서 3.4·3.6)
COMPARISON_CONDITION_NOTE = (
    "LLM 붙여 넣기와 사람은 심각도를 보지 않았고, "
    "에이전트는 심각도까지 맞아야 잡은 것으로 쳤어요."
)
STATUS_LABEL = {
    "critical": "치명적",
    "unverifiable": "확인 불가",
    "warning": "경고",
    "match": "일치",
}
# 5.3의 색. 일치는 접어 두므로 색이 없다
STATUS_COLOR = {"critical": "red", "unverifiable": "gray", "warning": "orange"}
CARD_ORDER = ("critical", "unverifiable", "warning")
CHECK_LABEL = {
    "discount": "할인율",
    "weekday": "요일",
    "price": "정가",
    "replica": "레플리카",
    "period": "기간",
    "recipe_no": "레시피 번호",
    "rarity": "레어도",
    "unlock_condition": "해금 조건",
    "tag": "태그",
    "name": "이름",
    "previous_notice": "이전 공지 항목",
    "push_time": "PUSH 시각",
    "schedule": "일정",
    "audience_count": "발송 인원",
}
METHOD_LABEL = {"code": "코드로 판정", "llm": "LLM이 뽑고 코드가 대조"}
# 검수 전 빈 검수 봇 칸에 적는 검사 범위. 검사마다 무엇과 무엇을 맞춰 보는지와 그 판정 방법(agent/의 각 검사)이다.
# 주최 측이 물은 "무엇이 들어오고, AI가 무엇을 판단하는지"에 첫 화면에서 답한다.
# 검사를 더하거나 판정 방법이 바뀌면 여기도 고친다. 어긋나면 tests/test_app.py가 잡는다
CHECK_SCOPE = {
    "discount": ("공지 ↔ 설정", "llm"),
    "weekday": ("문구에 적힌 요일 ↔ 그 날짜의 실제 요일", "code"),
    "price": (
        "설정 판매가 ↔ 아이템 정보 정가(세일 아이템은 정가에서 할인율만큼 뺀 값)",
        "code",
    ),
    "replica": ("설정의 레플리카 허용 ↔ 아이템 정보", "code"),
    "period": (
        "문구에 적힌 개최·응모 기간 ↔ 설정 기간, 그 기간의 시작 ↔ 끝",
        "code",
    ),
    "recipe_no": ("문구에 적힌 레시피 번호 ↔ 아이템 정보", "code"),
    "rarity": ("문구에 적힌 레어도 ↔ 아이템 정보", "code"),
    "unlock_condition": ("공지 ↔ 설정", "llm"),
    "tag": ("문구에 적힌 해시태그 ↔ 설정의 미션 태그", "code"),
    "name": ("문구에 적힌 「」로 감싼 이름 ↔ 설정·아이템 정보의 이름", "code"),
    "previous_notice": (
        "공지의 특전 머리말 아래 항목 ↔ 이전 공지의 같은 머리말 아래 항목",
        "code",
    ),
    "push_time": (
        "PUSH 문구가 진행 중이라고 말할 때 PUSH 발송 시각 ↔ 설정 기간의 시작",
        "code",
    ),
    "schedule": ("문구에 일정 이름과 함께 적힌 날짜·시각 ↔ 설정의 그 일정", "code"),
    "audience_count": ("공지에 적힌 메시지 발송 인원 ↔ 발송 대상 요약의 인원", "code"),
}
# 검사 범위 아래의 심각도 안내. 어긋나면 치명적, 대조하지 못하면 확인 불가로 막는다(agent/report.py의 verdict_of).
# 경고만 내는 검사(agent/report.py의 SEVERITY가 warning인 항목을 대조하는 검사)는 이름을 적는다.
# 이름 대조는 SEVERITY가 warning이지만 할인 판매의 이름은 agent/name.py가 치명적으로 올려서 따로 적는다.
# 이전 공지 대조는 SEVERITY가 critical이지만 표기만 바뀐 것 같으면 agent/previous.py가 경고로 낮춰서 따로 적는다.
# 심각도가 바뀌면 여기도 고친다. 어긋나면 tests/test_app.py가 잡는다
SCOPE_NOTE = (
    "어긋나거나 대조하지 못한 곳이 있으면 출고를 막아요. "
    "레시피 번호와 레어도는 어긋나도 막지 않고 경고로 알려요. "
    "이름은 할인 판매의 이름이 한 글자 다르면 막고, 그 밖의 이름은 경고로 알려요. "
    "이전 공지의 특전은 빠지면 막고, 비슷하게 바뀌었으면 경고로 알려요. "
    "어느 쪽을 고칠지는 담당자가 골라요."
)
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
    # 근거 행의 출처 줄이 두 쪽에서 한 줄로 끝나도록 짧게 쓴다. 가능·불가는 값에 나온다
    "replica_eligible": "레플리카",
    "unlock_condition": "해금 조건",
    "tag": "태그",
    "schedule": "일정",
    "privilege": "특전",
    "audience_condition": "발송 조건",
    "audience_count": "발송 인원",
    "name": "이름",
}
# 접수에서 고치는 설정 칸. 검사가 대조하는 설정 항목(ref의 항목)마다 하나이고,
# 값은 (설정의 표, 그 줄의 칸, 칸 이름표의 끝)이다. 기간은 줄이 하나인 표로 본다.
# 검사가 새 설정 항목을 대조하면 여기에 더한다. 빠지면 tests/test_app.py가 잡는다
SETTING_FIELDS = {
    "discount_pct": ("sales", "discount_pct", "할인율(%)"),
    "price": ("prices", "price", "판매가"),
    "replica_eligible": ("items", "replica_allowed", "레플리카 허용"),
    "start_date": ("period", "start", "시작 날짜"),
    "end_date": ("period", "end", "끝 날짜"),
    "unlock_condition": ("unlock_conditions", "condition", "해금 조건"),
    "tag": ("missions", "tag", "태그"),
}
# 검사가 대조하지만 접수에 칸을 두지 않는 설정 항목. 이름은 판매, 해금 대상, 일정, 이벤트 이름에 흩어져 있어
# 칸 하나로 고칠 수 없다. 어느 쪽을 고칠지는 담당자가 고른다(agent/name.py).
# 시작 시각(PUSH 시각 검사)과 일정은 시각까지 맞추는데, 접수의 일시 칸은 날짜만 고치는 칸이라(setting_input)
# 이 둘에는 칸을 두지 않는다. 문구를 고쳐 다시 검수하거나 사유를 적고 푼다(agent/push.py, agent/schedule.py)
UNEDITED_SETTING_FIELDS = frozenset({"name", "start_time", "schedule"})
# 설정, 아이템 정보, 발송 대상 안의 경로(event_settings.sales[0].discount_pct, item_info[0].list_price,
# audience_summary.count)에 나오는 칸 이름
PATH_LABEL = {
    "event_settings": "설정",
    "item_info": "아이템 정보",
    "period": "기간",
    "start": "시작",
    "end": "끝",
    "sales": "판매",
    "prices": "가격",
    "unlock_conditions": "해금 조건",
    "condition": "조건",
    "schedule": "일정",
    # 일정 줄의 일시(agent/schedule.py)
    "at": "시각",
    "missions": "미션",
    "items": "아이템",
    "replica_allowed": "레플리카 허용",
    # 이름 대조(agent/name.py)가 적는 이름의 자리
    "target": "대상",
    "sale_type": "세일 이름",
    "label": "이름",
    "event_name": "이벤트 이름",
    # 발송 인원 검사(agent/audience.py)가 적는 발송 대상 요약 안의 경로
    "audience_summary": "발송 대상",
    "count": "인원",
}


def load_samples(folder: Path) -> dict[str, dict]:
    """샘플 폴더의 묶음을 bundle_id 순으로 읽는다. 기준 답안 파일은 건너뛴다."""
    paths = sorted(p for p in folder.glob("*.json") if not p.stem.endswith(".expected"))
    bundles = (load_bundle(p) for p in paths)
    return {b["bundle_id"]: b for b in bundles}


def load_expected(folder: Path) -> dict[str, dict]:
    """샘플 폴더의 기준 답안을 bundle_id로 읽는다. 개발용 묶음 폴더만 넘긴다."""
    answers = (
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(folder.glob("*.expected.json"))
    )
    return {a["bundle_id"]: a for a in answers}


def expected_line(expected: dict) -> str:
    """기준 답안의 판정. "기준: 차단 · 정가", "기준: 출고 가능", "기준: 확인 불가".

    어긋난 쌍은 맡은 검사 이름으로, 맡은 검사가 없으면 항목 이름으로 쓴다. 경고는 앞에 "경고"를 붙인다.
    빠진 곳만 있는 묶음은 차단 대신 "확인 불가"만 쓴다.
    """
    mismatches, missing = expected["mismatches"], expected["missing"]
    parts = [] if missing and not mismatches else [STATE_LABEL[expected["verdict"]]]
    for mismatch in mismatches:
        refs = [side["ref"] for side in mismatch["sides"]]
        checks = sorted(covering(*refs))
        name = CHECK_LABEL[checks[0]] if checks else FIELD_LABEL[field_of(refs[0])]
        label = name if mismatch["severity"] == "critical" else f"경고 {name}"
        if label not in parts:
            parts.append(label)
    if missing:
        parts.append("확인 불가")
    return "기준: " + " · ".join(parts)


def sample_order(bundle_ids: list[str]) -> list[str]:
    """샘플 목록의 순서. 처음 고를 FIRST_SAMPLE을 맨 위에 두고 나머지는 원래 순서다.
    목록 칸은 몇 줄만 보여서, 맨 위가 아니면 처음 고른 샘플이 첫 화면 밖에 숨는다."""
    return sorted(bundle_ids, key=lambda i: i != FIRST_SAMPLE)


def sample_option(bundle: dict) -> str:
    """샘플 목록 한 줄의 이름: "겨울맞이 감사 세일 `dev-ko-winter-sale`".

    목록(st.radio)은 이 이름으로 고른 것을 가려서, 행사 이름이 같은 묶음을 id로 가른다.
    """
    return f"{bundle['event_name']} `{bundle['bundle_id']}`"


def sample_caption(bundle: dict, expected: dict | None = None) -> str:
    """샘플 이름 아래 줄: "한국어 · 기준: 차단 · 할인율 · 요일". 기준 답안이 없으면 원문 언어만 쓴다."""
    lang = LANG_LABEL[original_lang(bundle)]
    return f"{lang} · {expected_line(expected)}" if expected else lang


def setting_rows(settings: dict, table: str) -> list[dict]:
    """설정 표의 줄. 기간처럼 표가 아니라 칸 묶음 하나면 그것이 한 줄이다."""
    rows = settings.get(table, [])
    return [rows] if isinstance(rows, dict) else rows


def setting_row_name(bundle: dict, row: dict) -> str:
    """설정 줄의 이름. 판매는 "아이템 / 세일", 해금 조건은 그 대상, 미션은 mission_id, 아이템 줄은
    아이템 정보의 이름이고 없으면 item_id, 기간은 "기간"이다."""
    if "sale_type" in row:
        return f"{row['target']} / {row['sale_type']}"
    if "target" in row:
        return row["target"]
    if "mission_id" in row:
        return row["mission_id"]
    if "item_id" not in row:
        return "기간"
    names = {item["item_id"]: item["name"] for item in bundle.get("item_info", [])}
    return names.get(row["item_id"], row["item_id"])


def edited_bundle(
    bundle: dict, wording: dict[str, str], settings: dict[str, list]
) -> dict:
    """화면에서 고친 문구(원문)와 설정 값을 넣은 사본. 원래 묶음은 그대로 둔다.

    settings는 SETTING_FIELDS의 항목마다 설정 표의 줄 순서대로 놓은 값이다.
    """
    edited = copy.deepcopy(bundle)
    lang = original_lang(bundle)
    for doc, text in wording.items():
        edited["wording"][doc][lang] = text
    for name, values in settings.items():
        table, column, _ = SETTING_FIELDS[name]
        for row, value in zip(setting_rows(edited["event_settings"], table), values):
            row[column] = value
    return edited


def cards(findings) -> list[Finding]:
    """일치가 아닌 판정을 치명적, 확인 불가, 경고 순으로 놓는다."""
    shown = (f for f in findings if f.status != "match")
    return sorted(shown, key=lambda f: CARD_ORDER.index(f.status))


def headline(state: str, previous: str | None, findings) -> str:
    """ "차단 · 치명적 1 · 경고 0 · 확인 불가 0". 출고 가능이면 상태만 쓴다.

    해제됨은 늘 이 리포트의 차단을 사람이 푼 것이라 "차단 → 해제됨"으로 쓴다.
    """
    if state == "unblocked":
        previous = "blocked"
    line = state_line(state, previous)
    return line if state == "releasable" else f"{line} · {count_line(findings)}"


def count_line(findings) -> str:
    statuses = [f.status for f in findings]
    return " · ".join(
        f"{STATUS_LABEL[s]} {statuses.count(s)}"
        for s in ("critical", "warning", "unverifiable")
    )


def state_line(state: str, previous: str | None) -> str:
    """상태가 바뀌었으면 "차단 → 출고 가능"처럼 이전 상태를 앞에 붙인다."""
    label = STATE_LABEL[state]
    if previous and previous != state:
        return f"{STATE_LABEL[previous]} → {label}"
    return label


def state_label(state: str | None) -> str:
    """대화 머리의 상태 글. 리포트가 없으면 "검수 전"이다."""
    return STATE_LABEL[state] if state else "검수 전"


def received_line(event_name: str, again: bool) -> str:
    """대화의 접수 줄. "「겨울맞이 감사 세일」 묶음을 다시 접수했어요."."""
    return f"「{event_name}」 묶음을 {'다시 ' if again else ''}접수했어요."


def handled_lines(decisions: dict, release) -> list[str]:
    """지난 검수에서 담당자가 한 처리. "할인율 · 공지 · 아이템/세일 · 할인율 · 설정을 고친다"."""
    lines = [
        f"{target_line(key)} · {CHOICE_LABEL[d.choice]}"
        + (f" · 사유: {d.reason}" if d.reason else "")
        for key, d in decisions.items()
    ]
    if release:
        lines.append(f"차단 해제 · 사유: {release.reason}")
    return lines


def bot_line(state: str, previous: str | None, findings) -> str:
    """검수 봇이 판정 줄 아래에서 하는 말. 막은 까닭(어긋남, 대조 못 함)과 살펴볼 곳(경고)을 센다."""
    statuses = [f.status for f in findings]
    critical, unknown, warnings = (
        statuses.count(s) for s in ("critical", "unverifiable", "warning")
    )
    lines = []
    if state == "unblocked":
        lines.append("담당자가 사유를 적고 차단을 풀었어요.")
    elif state == "blocked":
        if critical:
            lines.append(
                f"이대로 내보내면 안 되는 곳이 {critical}군데예요. 번호마다 고칠 곳을 적었어요."
            )
        if unknown:
            lines.append(
                f"대조하지 못한 곳이 {unknown}군데라 막았어요. 확인한 뒤 사유를 적고 풀어 주세요."
            )
    elif previous == "blocked":
        lines.append("앞서 막았던 곳이 이제 모두 맞아요. 내보내도 돼요.")
    else:
        lines.append("막을 곳이 없어요. 내보내도 돼요.")
    if warnings:
        lines.append(f"막지는 않지만 살펴볼 곳이 {warnings}군데 있어요.")
    return " ".join(lines)


def particle(word: str, with_final: str, without_final: str) -> str:
    """마지막 한글 글자에 받침이 있으면 앞의 것을 고른다. 끝 요일과, 끝 날짜와."""
    last = next((c for c in reversed(word) if "가" <= c <= "힣"), "")
    return with_final if last and (ord(last) - ord("가")) % 28 else without_final


def fix_place(side: Side) -> str:
    """고칠 곳 하나. 문구는 원문 조각을, 설정과 아이템 정보는 그 안의 경로를 쓴다.

    이전 공지처럼 경로가 아닌 원문 조각이면 출처 이름을 붙여 인용한다. 여러 줄 조각은 한 줄로 잇는다.
    """
    doc = side.ref.partition("[")[0]
    if doc in WORDING_DOCS and side.quote:
        quote = " ".join(side.quote.lstrip("-*•・ ").strip().splitlines())
        return f"{DOC_LABEL[doc]} 문구 “{quote}”"
    if doc not in PATH_LABEL and side.quote:
        quote = " ".join(side.quote.strip().splitlines())
        return f"{DOC_LABEL.get(doc, doc)} “{quote}”"
    return quote_text(side) or side_source(side.ref)


def fix_line(finding: Finding) -> str:
    """근거 행의 고칠 곳. 두 쪽 가운데 어느 쪽이 맞는지는 단정하지 않는다(FR-15).

    두 쪽이 한 문구 조각에 있으면(날짜와 요일) 그 조각 하나와 그 안의 두 칸을 적는다.
    """
    places = list(dict.fromkeys(fix_place(side) for side in finding.sides))
    if len(places) > 1:
        return (
            f"고칠 곳은 {' 또는 '.join(places)} 가운데 틀린 쪽이에요. "
            "어느 쪽이 맞는지는 담당자가 골라 주세요."
        )
    first, second = (
        FIELD_LABEL.get(field_of(s.ref), field_of(s.ref)) for s in finding.sides
    )
    return (
        f"고칠 곳은 {places[0]}{particle(places[0], '이에요', '예요')}. "
        f"그 안의 {first}{particle(first, '과', '와')} {second} 가운데 "
        "어느 쪽이 맞는지는 담당자가 골라 주세요."
    )


def brief_line(finding: Finding) -> str:
    """지난 검수에 남기는 한 줄. ":red-badge[치명적] 할인율 · 30% ≠ 10%"."""
    badge = f":{STATUS_COLOR[finding.status]}-badge[{STATUS_LABEL[finding.status]}]"
    label = CHECK_LABEL.get(finding.check, finding.check)
    if finding.status == "unverifiable":
        return f"{badge} {label} · 대조하지 못함"
    left, right = finding.sides
    return (
        f"{badge} {label} · {value_text(left.ref, left.value)} ≠ "
        f"{value_text(right.ref, right.value)}"
    )


def scope_lines() -> list[str]:
    """검수 전 검수 봇 칸의 검사 범위. "- **할인율** · 공지 ↔ 설정 · LLM이 뽑고 코드가 대조"처럼 검사마다 한 줄이다.

    판정 방법은 근거 행에 붙는 이름(METHOD_LABEL)을 그대로 쓴다.
    """
    return [
        f"- **{CHECK_LABEL[check]}** · {pair} · {METHOD_LABEL[method]}"
        for check, (pair, method) in CHECK_SCOPE.items()
    ]


def target_line(key) -> str:
    """처리한 근거 행. 처리 기록의 대상 칸과 지난 검수에 쓴다. "할인율 · 공지 · 아이템/세일 · 할인율"."""
    check, refs = key
    return f"{CHECK_LABEL.get(check, check)} · {side_source(refs[0])}"


def flow_line(state: str | None) -> str:
    """맨 위 흐름 띠. 지난 단계는 초록, 지금 단계는 파랑(사람을 기다리면 주황), 남은 단계는 회색이다."""
    now, _ = FLOW_NOW[state]
    badges = []
    for i, step in enumerate(FLOW_STEPS):
        if i < now:
            color = "green"
        elif i == now:
            color = "orange" if state == "blocked" else "blue"
        else:
            color = "gray"
        badges.append(f":{color}-badge[{step}]")
    return " → ".join(badges)


def usage_line(report: Report) -> str:
    """검수 비용 한 줄. 저장된 응답만 재생했으면 시간이 실제 처리 시간이 아니라고 앞에 적고,
    recorded_or_live에서 실제로 부른 호출이 있으면 그 수를 같이 적는다."""
    llm = report.llm
    calls = f"LLM 호출 {llm.calls}회"
    if llm.mode == "recorded_or_live" and llm.live_calls:
        calls += f"(실제 호출 {llm.live_calls}회)"
    line = f"검수 시간 {report.elapsed_seconds:.2f}초 · {calls} · 토큰 {llm.total_tokens:,}"
    replayed_only = llm.mode in ("recorded", "recorded_or_live") and not llm.live_calls
    return f"{MODE_LABEL['recorded']} 재생 · {line}" if replayed_only else line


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
    """할인율에는 %를, 날짜에는 계산한 요일을 붙이고, 참거짓은 가능·불가로 쓴다. 2025-05-06 → "2025-05-06 (화)"."""
    field = field_of(ref)
    if value is None:
        return "없음"
    if isinstance(value, bool):
        return "가능" if value else "불가"
    if field == "discount_pct":
        return f"{value}%"
    if field.endswith("_date"):
        return f"{value} ({KO_WEEKDAYS[date.fromisoformat(value).weekday()]})"
    return str(value)


def quote_text(side: Side) -> str | None:
    """문구 쪽은 원문 부분을 그대로 쓴다. 설정, 아이템 정보, 발송 대상 쪽은 그 안의 경로를
    "설정 › 판매 1 › 할인율", "아이템 정보 1 › 정가", "발송 대상 › 인원"으로 읽는다."""
    if side.quote is None or not side.ref.startswith(
        ("event_settings[", "item_info[", "audience_summary[")
    ):
        return side.quote
    parts = []
    for part in side.quote.split("."):
        name, _, index = part.partition("[")
        label = PATH_LABEL.get(name) or FIELD_LABEL.get(name, name)
        parts.append(f"{label} {int(index.rstrip(']')) + 1}" if index else label)
    return " › ".join(parts)


# 문구 인용에서 값이 이 괄호에 싸여 있으면(요일) 괄호까지 긋는다. "25일(목)"의 "(목)"
BRACKETS = ("()", "（）")


@dataclass
class Mark:
    """문구 인용의 교정 표시 하나. 원문 안의 [start, end)에 긋고, 가리키는 행 번호를 단다."""

    start: int
    end: int
    status: str
    numbers: list[int] = field(default_factory=list)


def mark_span(excerpt: str, sides: list[Side]) -> tuple[int, int]:
    """문구 조각에서 표시할 곳. 쪽의 값이 조각에 글자 그대로 있으면 그 값(괄호에 싸였으면 괄호까지),
    없으면(일본어 "3割引", 응모 폼의 "7/2(金)") 조각 전체다."""
    for side in sides:
        if side.value is None:
            continue
        for value in dict.fromkeys((value_text(side.ref, side.value), str(side.value))):
            start = excerpt.find(value) if value else -1
            if start < 0:
                continue
            end = start + len(value)
            if (
                0 < start
                and end < len(excerpt)
                and excerpt[start - 1] + excerpt[end] in BRACKETS
            ):
                start, end = start - 1, end + 1
            return start, end
    return 0, len(excerpt)


def add_mark(marks: list[Mark], start: int, end: int, status: str, number: int):
    """표시를 더한다. 이미 있는 표시와 겹치면 새로 긋지 않고 그 표시에 번호만 더한다(앞 행의 색을 둔다)."""
    for mark in marks:
        if start < mark.end and mark.start < end:
            mark.numbers.append(number)
            return
    marks.append(Mark(start, end, status, [number]))


def line_spans(text: str, marks: list[Mark]) -> list[tuple[int, int]]:
    """표시가 든 원문 줄의 처음과 끝을 원문 순서로. 표시가 줄을 넘으면 그 줄들을 한 덩어리로 둔다."""
    spans: list[tuple[int, int]] = []
    for mark in sorted(marks, key=lambda m: m.start):
        start = text.rfind("\n", 0, mark.start) + 1
        end = text.find("\n", mark.end)
        end = len(text) if end < 0 else end
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return spans


def marked_line(text: str, span: tuple[int, int], marks: list[Mark]) -> str:
    """원문 한 덩어리를 이스케이프하고 그 안의 표시를 <mark>로 싼다. 덩어리 안의 줄바꿈은 <br>이다.
    번호(<sup>)는 눈으로 근거 행을 찾는 표지라 낭독기는 읽지 않는다. 근거 행에 같은 값과 원문이 있다."""
    start, end = span
    parts, at = [], start
    for mark in sorted(marks, key=lambda m: m.start):
        if start <= mark.start and mark.end <= end:
            numbers = ",".join(map(str, mark.numbers))
            parts += [
                escape(text[at : mark.start]),
                (
                    f'<mark class="{mark.status}">{escape(text[mark.start : mark.end])}'
                    f'<sup aria-hidden="true">{numbers}</sup></mark>'
                ),
            ]
            at = mark.end
    parts.append(escape(text[at:end]))
    return "<p>" + "".join(parts).replace("\n", "<br>") + "</p>"


def quote_figure(numbered: list[Finding], bundle: dict) -> str | None:
    """판정 아래의 문구 인용(HTML). 근거 행의 문구 조각이 든 원문 줄을 문구(공지, 응모 폼, PUSH)마다
    원문 순서로 모으고, 조각 안의 값에 교정 표시와 행 번호(numbered의 순서, 1부터)를 단다.
    표시 색은 근거 행의 판정이 정한다(style.css). 원문은 이스케이프한다.

    조각이 원문에 그대로 없으면(LLM이 두 줄을 " / "로 이은 조각) 원문 줄 뒤에 조각만 따로 둔다.
    문구 조각이 있는 근거 행이 없으면 None이다.
    """
    lang = original_lang(bundle)
    figures = []
    for doc in WORDING_DOCS:
        if doc not in bundle["wording"]:
            continue
        text = bundle["wording"][doc][lang]
        found: list[Mark] = []
        loose: dict[str, list[Mark]] = {}
        for number, finding in enumerate(numbered, 1):
            excerpts: dict[str, list[Side]] = {}
            for side in finding.sides:
                if side.quote and side.ref.partition("[")[0] == doc:
                    excerpts.setdefault(side.quote, []).append(side)
            for excerpt, sides in excerpts.items():
                start, end = mark_span(excerpt, sides)
                if (at := text.find(excerpt)) >= 0:
                    add_mark(found, at + start, at + end, finding.status, number)
                else:
                    add_mark(
                        loose.setdefault(excerpt, []),
                        start,
                        end,
                        finding.status,
                        number,
                    )
        lines = [marked_line(text, span, found) for span in line_spans(text, found)]
        lines += [marked_line(e, (0, len(e)), marks) for e, marks in loose.items()]
        if lines:
            figures.append(
                f"<figure><figcaption>{DOC_LABEL[doc]} 문구</figcaption>"
                f"<blockquote>{''.join(lines)}</blockquote></figure>"
            )
    return "".join(figures) or None


def item_line(item: dict) -> str:
    """아이템 정보 한 줄. "こもれびハンモック (item-20417) · 정가 300 · 레플리카 불가"."""
    fields = (
        f"{FIELD_LABEL[k]} {value_text(k, v)}"
        for k, v in item.items()
        if k in FIELD_LABEL and k != "name"
    )
    return " · ".join((f"{item['name']} ({item['item_id']})", *fields))


def period_text(period: dict) -> str:
    """설정의 기간을 "2025-04-27 15:00 ~ 2025-05-06 23:59"로 쓴다."""
    start, end = (
        datetime.fromisoformat(period[k]).strftime("%Y-%m-%d %H:%M")
        for k in ("start", "end")
    )
    return f"{start} ~ {end}"


def comparison_table(
    path: Path | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """비교표 탭의 줄과 표 아래 글. 파일이 없거나 읽지 못하면 네 방법의 칸이 모두 미측정이다.

    파일의 줄은 방법(COMPARISON_ROWS) 순서로 놓고, 모델이 있으면 방법 이름 뒤 괄호에 적는다.
    한 방법에 줄이 여럿이면(같은 질문을 두 모델로 돌림) 모두 싣는다. 파일에 없는 방법은 미측정 한 줄이다.
    """
    path = Path(path or os.environ.get(COMPARISON_FILE_VAR) or COMPARISON_FILE)
    unmeasured = dict.fromkeys(COMPARISON_COLUMNS, UNMEASURED)
    empty = [{"방법": method} | unmeasured for method in COMPARISON_ROWS]
    if not path.exists():
        return empty, [UNMEASURED_NOTE]
    try:
        measured = [
            (
                row["method"],
                f"{row['method']} ({row['model']})"
                if row.get("model")
                else row["method"],
                {c: str(row["cells"].get(c) or UNMEASURED) for c in COMPARISON_COLUMNS},
                str(row.get("note") or ""),
            )
            for row in json.loads(path.read_text(encoding="utf-8"))["rows"]
            if row["method"] in COMPARISON_ROWS
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return empty, ["비교표 수치 파일을 읽지 못해 미측정으로 둬요."]
    if not measured:
        return empty, [UNMEASURED_NOTE]
    rows, notes = [], [COMPARISON_CONDITION_NOTE]
    for method in COMPARISON_ROWS:
        found = [m for m in measured if m[0] == method]
        if not found:
            rows.append({"방법": method} | unmeasured)
        for _, label, cells, note in found:
            rows.append({"방법": label} | cells)
            if note:
                notes.append(f"{label}: {note}")
    return rows, notes
