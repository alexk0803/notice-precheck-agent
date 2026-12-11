"""일정 검사. 문구가 설정 일정의 이름과 함께 적은 날짜·시각을 그 일정의 일시와 코드로 맞춘다
(FR-08, 재현 2026-03-04). LLM은 쓰지 않는다.

12/11 사수 결정으로 최종 평가 범위에서 뺐다. 향후 확장. check_bundle은 부르지 않는다(agent/check.py의 CHECKS).
재현 점수를 더 올리지 못하고 가린 정상 묶음을 잘못 막을 위험만 있어서다. 단위 시험은 tests/test_schedule.py다.

한 문장에 설정 일정 이름(네 글자 이상)이 하나, 날짜가 하나 있을 때만 맞춘다. 시각은 날짜 바로 뒤에 하나 있을
때만 읽고(15:00, 15時, 午後3時), 없으면 날짜만 맞춘다. 그 날짜가 끝(まで)이거나, 날짜나 시각이 둘 이상이거나,
頃·前後처럼 어림이거나, 설정에 같은 이름의 일정이 둘이면 한 시점을 분명히 읽을 수 없어 아무것도 내지 않는다.
읽은 시점이 설정 기간의 시작이나 끝과 같고 일정과 다르면(「X」は3/1から開催) 그 일정이 아니라 개최 기간을 적은
문장일 수 있어 맞추지 않는다. 한국어 1.5배처럼 연도와 요일 없이 점으로 이은 숫자는 날짜로 읽지 않는다.
PUSH를 보내는 일정(이름에 PUSH가 든 줄)은 PUSH 시각 검사가 맡는다.
"""

import re
from datetime import date, datetime, timedelta

from agent.llm import LlmClient
from agent.push import PUSH_LABEL, moment, stamp
from agent.report import Finding, Side, mismatch_status
from agent.weekday import DOCS, END_CUE, NOTATIONS, resolve_date
from agent.wording import fold, nfkc, original_lang, original_text

CHECK = "schedule"
FIELD = "schedule"
# 문장. 줄바꿈과 문장 끝 부호에서 나눈다. 한국어 마침표는 날짜(2026.12.18)에도 쓰여서 나누지 않는다
SENTENCE = re.compile(r"[^\n。！？!?]+")
# 날짜 바로 뒤의 시각. 15:00, 15時30分, 午後3時, 오후 3시 30분
CLOCK = re.compile(
    r"\s*(?P<half>午前|午後|오전|오후)?\s*(?P<hour>\d{1,2})"
    r"(?:[:：](?P<minute>\d{2})|時(?:(?P<ja_minute>\d{1,2})分)?|\s*시(?:\s*(?P<ko_minute>\d{1,2})\s*분)?)"
)
# 문장 안의 시각을 센다. 둘 이상이면 어느 것이 일정의 시각인지 정할 수 없다
ANY_CLOCK = re.compile(r"\d{1,2}(?:[:：]\d{2}|時|\s*시)")
# 어림으로 적은 때. 이런 문장의 날짜는 일정의 일시와 같지 않아도 된다
APPROX = re.compile(r"頃|ごろ|前後|目安|順次|쯤|무렵|전후|순차")
# 이보다 짧은 일정 이름(ガチャ, 開始)은 다른 뜻으로도 문장에 흔히 나와서 맞추지 않는다. 이름 대조와 같은 길이다
MIN_LABEL = 4


def check_schedule(bundle: dict, llm: LlmClient) -> list[Finding]:
    settings = bundle["event_settings"]
    entries = [
        (index, entry)
        for index, entry in enumerate(settings.get("schedule", []))
        if len(fold(entry["label"])) >= MIN_LABEL
        and not PUSH_LABEL.search(nfkc(entry["label"]))
    ]
    if not entries:
        return []
    notation = NOTATIONS[original_lang(bundle)]
    findings = []
    for doc in DOCS:
        if doc not in bundle["wording"]:
            continue
        for sentence in SENTENCE.findall(original_text(bundle, doc)):
            sentence = sentence.strip()
            # 이름이 둘 이상 들면(같은 이름의 일정이 둘인 것도) 어느 일정의 일시인지 정할 수 없다
            named = [(i, e) for i, e in entries if fold(e["label"]) in fold(sentence)]
            if len(named) != 1:
                continue
            index, entry = named[0]
            written = read_moment(notation, sentence, settings.get("period"), entry)
            if written is not None:
                findings.append(compare(doc, sentence, index, entry, written))
    return findings


def read_moment(notation, sentence: str, period: dict | None, entry: dict):
    """문장이 적은 한 시점. 시각이 있으면 datetime, 날짜만 있으면 date다. 분명히 읽을 수 없으면 None."""
    dates = list(notation.any_date.finditer(sentence))
    if len(dates) != 1 or APPROX.search(sentence):
        return None
    found = dates[0]
    if END_CUE.match(sentence, found.end()) or decimal_like(found):
        return None
    at = moment(entry["at"])
    if at is None:
        return None
    # 연도 없는 날짜는 그 일정의 일시에 가장 가까운 해로 읽는다. 기간에서 반년 넘게 떨어진 일정도 그 해다
    day = resolve_date(found, {"start": entry["at"], "end": entry["at"]})
    if day is None:
        return None
    clocks = ANY_CLOCK.findall(sentence)
    clock = CLOCK.match(sentence, found.end())
    if len(clocks) > 1 or (clocks and clock is None):
        return None
    written = day if clock is None else at_clock(day, clock, at)
    if written is None or restates_period(written, period, at):
        return None
    return written


def decimal_like(found) -> bool:
    """1.5배처럼 점으로 이은 숫자. 연도와 요일이 없으면 날짜인지 소수인지 갈려서 읽지 않는다."""
    return "." in found[0] and not found["year"] and not found["weekday"]


def restates_period(written, period: dict | None, at: datetime) -> bool:
    """읽은 시점이 설정 기간의 시작이나 끝과 같고 일정과 다르면 개최 기간을 적은 것일 수 있다.

    날짜만 적었으면 날짜로 맞춘다. 그래서 6/15以降처럼 날짜만 적은 일정이 기간 끝 날짜와 같으면, 설정 일정이
    6/16이어도 짚지 않는다(맞는 묶음을 막지 않으려고 놓치는 쪽을 골랐다).
    """
    if not period:
        return False
    bounds = [b for b in (moment(period.get("start")), moment(period.get("end"))) if b]
    if isinstance(written, datetime):
        return written != at and written in bounds
    return written != at.date() and written in {b.date() for b in bounds}


def at_clock(day: date, written, at: datetime) -> datetime | None:
    """날짜와 시각을 일정의 시간대로 잇는다. 24:00처럼 24시 넘게 적은 시각은 다음 날로 넘긴다."""
    hour = int(written["hour"])
    minute = int(written["minute"] or written["ja_minute"] or written["ko_minute"] or 0)
    if written["half"]:
        # 午後12時·午前12時는 정오인지 자정인지 갈려서 읽지 않는다
        if hour >= 12:
            return None
        if written["half"] in ("午後", "오후"):
            hour += 12
    if minute >= 60 or hour > 30:
        return None
    midnight = datetime(day.year, day.month, day.day, tzinfo=at.tzinfo)
    return midnight + timedelta(hours=hour, minutes=minute)


def compare(doc: str, sentence: str, index: int, entry: dict, written) -> Finding:
    label, at = entry["label"], moment(entry["at"])
    if isinstance(written, datetime):
        value, same, shown = written.isoformat(), written == at, stamp(written)
    else:
        value, same, shown = written.isoformat(), written == at.date(), str(written)
    sides = (
        Side(f"{doc}[{label}].{FIELD}", value, sentence),
        Side(
            f"event_settings[{label}].{FIELD}",
            entry["at"],
            f"event_settings.schedule[{index}].at",
        ),
    )
    if same:
        status = "match"
        reason = f"「{label}」 일정이 문구와 설정 모두 {shown}"
    else:
        status = mismatch_status(sides[0].ref)
        reason = f"「{label}」 일정이 문구는 {shown}, 설정은 {stamp(at)}"
    return Finding(CHECK, status, sides, reason, "code", "compare")
