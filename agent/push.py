"""PUSH 시각 검사. PUSH 문구가 이벤트가 진행 중이라고 말하는데 PUSH를 보내는 시각이 이벤트 시작보다 이르면
짚는다(FR-08, 재현 2026-01-31). LLM은 쓰지 않는다.

12/11 사수 결정으로 최종 평가 범위에서 뺐다. 향후 확장. check_bundle은 부르지 않는다(agent/check.py의 CHECKS).
재현 점수를 더 올리지 못하고 가린 정상 묶음을 잘못 막을 위험만 있어서다. 단위 시험은 tests/test_push_time.py다.

진행 중이라는 말은 開催中·実施中·開催しています(한국어 진행 중·개최 중) 같은 분명한 표현만 본다. 開催中は·
開催中の처럼 기간을 뜻할 수 있는 쓰임, まもなく開催처럼 앞으로 열린다는 말, 사전 등록·예약처럼 이벤트 전의
일을 말하는 PUSH, ログインボーナス実施中！ほたる夜市は18時から처럼 앞으로 시작한다는 말(から·スタート·부터)이
함께 있어 진행 중인 것이 다른 일일 수 있는 PUSH는 보지 않는다. 그 밖의 표현이 진행 중으로 읽히는지는 LLM 판단(FR-12)의 몫이라 하지 않는다.

보내는 시각은 설정 일정 가운데 이름에 PUSH(プッシュ, 푸시)가 든 줄이고, 이벤트 시작은 설정 기간의 시작이다.
그런 줄이 하나가 아니거나 설정에 기간이 없으면 어느 시각을 맞출지 정할 수 없어 아무것도 내지 않는다.
"""

import re
from datetime import datetime

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.wording import line_of, nfkc, original_lang, original_text

CHECK = "push_time"
FIELD = "start_time"
DOC = "push"
# 설정 일정 가운데 PUSH를 보내는 줄의 이름. PUSH配信, プッシュ通知, 푸시 발송
PUSH_LABEL = re.compile(r"push|プッシュ|푸시", re.IGNORECASE)
# 진행 중이라는 말 바로 뒤. 문장이나 머리말이 끝나야 한다(開催中！, 開催中です。, 【開催中】).
# 開催中は·開催中の는 기간이나 다른 행사를 가리킬 수 있어 보지 않는다
SENTENCE_END = r"(?=[!！。．.♪☆★…~〜～】\s]|$)"
IN_PROGRESS = {
    "ja": re.compile(
        rf"(?:開催|実施)中(?:です)?{SENTENCE_END}|(?:開催|実施)して(?:います|おります)"
    ),
    "ko": re.compile(rf"(?:진행|개최)\s*중(?:입니다|이에요|이야)?{SENTENCE_END}"),
}
# 이벤트 전의 일을 말하는 PUSH. 진행 중인 것이 이 이벤트가 아닐 수 있다
BEFORE_EVENT = re.compile(
    r"事前|予約|予告|まもなく|もうすぐ|明日|前夜|사전|예약|예고|곧|내일|전야"
)
# 앞으로 시작한다는 말. 함께 있으면 진행 중인 것은 이 이벤트가 아니라 다른 일일 수 있다
STARTS_LATER = re.compile(r"から|より|スタート|開始|始ま|부터|시작")


def check_push_time(bundle: dict, llm: LlmClient) -> list[Finding]:
    if DOC not in bundle["wording"]:
        return []
    text = original_text(bundle, DOC)
    said = IN_PROGRESS[original_lang(bundle)].search(text)
    if said is None or BEFORE_EVENT.search(text) or STARTS_LATER.search(text):
        return []
    settings = bundle["event_settings"]
    period = settings.get("period")
    sends = [
        entry
        for entry in settings.get("schedule", [])
        if PUSH_LABEL.search(nfkc(entry["label"]))
    ]
    if period is None or len(sends) != 1:
        return []
    sent, start = moment(sends[0]["at"]), moment(period["start"])
    if sent is None or start is None:
        return []
    name = bundle["event_name"]
    shown = clock if sent.date() == start.date() else stamp
    sides = (
        Side(f"{DOC}[{name}].{FIELD}", shown(sent), line_of(text, said.start())),
        Side(
            f"event_settings[{name}].{FIELD}",
            shown(start),
            "event_settings.period.start",
        ),
    )
    if sent < start:
        status = mismatch_status(sides[0].ref)
        reason = (
            f"PUSH는 {stamp(sent)}에 보내는데 이벤트 시작은 {stamp(start)}이라, "
            "진행 중이라는 문구와 맞지 않음"
        )
    else:
        status = "match"
        reason = (
            f"PUSH를 {stamp(sent)}에 보내고 이벤트 시작은 {stamp(start)}이라, "
            "진행 중이라는 문구와 맞음"
        )
    return [Finding(CHECK, status, sides, reason, "code", "compare")]


def moment(text: str) -> datetime | None:
    """설정의 일시. 화면에서 고친 값처럼 읽을 수 없으면 None이라 대조하지 않는다."""
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def clock(at: datetime) -> str:
    return at.strftime("%H:%M")


def stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%d %H:%M")
