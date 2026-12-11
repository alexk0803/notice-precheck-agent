"""기간 검사. 문구에 적힌 개최·응모 기간이 설정의 기간 안에 드는지, 그 기간의 시작이 끝보다 늦지 않은지
코드로 본다(FR-06). LLM은 쓰지 않는다."""

from datetime import date
from itertools import pairwise

from agent.discount import squash
from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.weekday import (
    DOCS,
    NOTATIONS,
    RANGE_GAP,
    Notation,
    heading_of,
    line_label,
    make_date,
    resolve_date,
)
from agent.wording import original_lang, original_text

CHECK = "period"
# 설정의 기간과 맞춰 보는 기간의 이름(공백을 뺀 것). 이벤트 자체의 기간만 넣는다.
# 교환·발표·배송 기간처럼 설정의 기간과 달라도 되는 기간은 넣지 않는다
PERIOD_LABELS = frozenset(
    {
        "期間",
        "開催期間",
        "イベント期間",
        "応募期間",
        "受付期間",
        "応募受付期間",
        "기간",
        "개최기간",
        "이벤트기간",
        "응모기간",
        "접수기간",
        "응모접수기간",
    }
)
ROLE_LABEL = {"start": "시작", "end": "끝"}


def check_period(bundle: dict, llm: LlmClient) -> list[Finding]:
    period = bundle["event_settings"].get("period")
    if period is None:
        return []
    notation = NOTATIONS[original_lang(bundle)]
    findings = []
    for doc in DOCS:
        if doc not in bundle["wording"]:
            continue
        # 요일 검사처럼 날짜 없는 머리말 줄은 그 아래 날짜의 이름이 된다
        heading = None
        for line in original_text(bundle, doc).splitlines():
            if notation.any_date.search(line):
                findings += check_line(notation, doc, line, period, heading)
            else:
                heading = heading_of(notation, line) or heading
    return findings


def check_line(
    notation: Notation, doc: str, line: str, period: dict, heading: str | None
) -> list[Finding]:
    """줄 안의 기간(날짜~날짜)마다 시작과 끝을 설정의 기간과 맞춘다. 이름이 기간이 아니면 건너뛴다."""
    findings = []
    dates = list(notation.any_date.finditer(line))
    for start, end in pairwise(dates):
        if not RANGE_GAP.fullmatch(line[start.end() : end.start()]):
            continue
        label = line_label(notation, line[: start.start()]) or heading
        if label is None or squash(label) not in PERIOD_LABELS:
            continue
        days = {"start": resolve_date(start, period), "end": resolve_date(end, period)}
        # 달력에 없는 날짜는 요일 검사가 맡고, 여기서는 지어내지 않고 건너뛴다
        if None in days.values():
            continue
        # 시작이 설정 기간 안이면 연도 없는 끝은 사람이 읽듯 시작에서 이어 읽는다(10/5～9/30의 끝은 다음 해 9/30).
        # 시작이 이미 설정 기간 밖이면 끝은 설정에 가까운 해로 둬서, 시작의 연도 하나 틀린 것을 두 번 막지 않는다
        if in_settings(days["start"], period) and (
            following := end_after(days["start"], end)
        ):
            days["end"] = following
        quotes = {"start": start[0], "end": end[0]}
        for role in ("start", "end"):
            findings.append(
                compare_day(doc, label, role, days[role], quotes[role], period)
            )
        if reversed_range := check_order(doc, label, start, end, period):
            findings.append(reversed_range)
    return findings


def check_order(doc: str, label: str, start, end, period: dict) -> Finding | None:
    """문구의 기간 시작이 끝보다 늦으면 치명적이다. 날짜가 둘 다 설정 기간 안이면 위의 대조로는 잡지 못한다.

    시작의 연도를 확실히 정할 수 있을 때만 맞춘다(certain_date). 연도 없는 끝은 시작에서 이어 읽어서(end_after),
    끝의 달이 시작의 달보다 앞이면(12/28～1/5) 해를 넘는 기간이 되고, 같은 달에서 날만 앞이면(9/5～9/1) 막는다.
    """
    first = certain_date(start, period)
    if first is None:
        return None
    if end["year"]:
        last = make_date(int(end["year"]), int(end["month"]), int(end["day"]))
    else:
        last = end_after(first, end)
    if last is None or first <= last:
        return None
    sides = (
        Side(f"{doc}[{label}].start_date", first.isoformat(), start[0]),
        Side(f"{doc}[{label}].end_date", last.isoformat(), end[0]),
    )
    reason = f"문구의 기간은 시작 {first.isoformat()}이 끝 {last.isoformat()}보다 늦음"
    return Finding(
        CHECK, mismatch_status(sides[0].ref), sides, reason, "code", "compare"
    )


def end_after(start_day: date, end) -> date | None:
    """연도 없는 끝을 시작에서 이어 읽은 날짜. 시작의 해로 읽고, 끝의 달이 시작의 달보다 앞이면 다음 해로 읽는다.

    끝에 연도가 적혔으면 None이다. 적힌 연도를 그대로 쓴다.
    """
    if end["year"]:
        return None
    month, day = int(end["month"]), int(end["day"])
    year = start_day.year + (1 if month < start_day.month else 0)
    return make_date(year, month, day)


def in_settings(day: date, period: dict) -> bool:
    return (
        date.fromisoformat(period["start"][:10])
        <= day
        <= date.fromisoformat(period["end"][:10])
    )


def certain_date(match, period: dict) -> date | None:
    """연도가 적혔거나, 설정 기간 안에 드는 해가 하나뿐인 날짜. 그 밖에는 연도를 확실히 정할 수 없어 None이다.

    resolve_date는 설정 기간에 가장 가까운 해를 고르지만, 설정 기간과 먼 날짜나 한 해보다 긴 설정
    기간에서는 그 해가 맞는지 알 수 없다. 그런 시작은 앞뒤를 맞추지 않고 위의 설정 기간 대조에 맡긴다.
    """
    month, day = int(match["month"]), int(match["day"])
    if match["year"]:
        return make_date(int(match["year"]), month, day)
    first = date.fromisoformat(period["start"][:10])
    last = date.fromisoformat(period["end"][:10])
    inside = [
        d
        for year in range(first.year, last.year + 1)
        if (d := make_date(year, month, day)) and first <= d <= last
    ]
    return inside[0] if len(inside) == 1 else None


def compare_day(
    doc: str, label: str, role: str, day: date, quote: str, period: dict
) -> Finding:
    first = date.fromisoformat(period["start"][:10])
    last = date.fromisoformat(period["end"][:10])
    setting = period[role][:10]
    sides = (
        Side(f"{doc}[{label}].{role}_date", day.isoformat(), quote),
        Side(
            f"event_settings[{label}].{role}_date",
            setting,
            f"event_settings.period.{role}",
        ),
    )
    span = f"{first.isoformat()}~{last.isoformat()}"
    # 문구의 기간은 설정 기간 안의 한 기간일 수 있다(개최 기간이 경품 교환 마감보다 먼저 끝나는 이벤트).
    # 그래서 같지 않아도 설정 기간 안이면 맞다고 본다
    if first <= day <= last:
        status = "match"
        reason = f"문구의 {ROLE_LABEL[role]} 날짜 {day.isoformat()}이 설정 기간 {span} 안에 있음"
    else:
        status = mismatch_status(sides[0].ref)
        reason = f"문구의 {ROLE_LABEL[role]} 날짜 {day.isoformat()}이 설정 기간 {span} 밖에 있음"
    return Finding(CHECK, status, sides, reason, "code", "compare")
