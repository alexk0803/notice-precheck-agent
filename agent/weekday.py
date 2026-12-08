"""요일 검사. 문구에 요일과 함께 적힌 날짜마다 요일을 코드로 계산해 맞춰 본다(FR-06). LLM은 쓰지 않는다."""

import re
from datetime import date

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status

CHECK = "weekday"
DOCS = ("notice", "entry_form", "push")
WEEKDAYS = "月火水木金土日"  # date.weekday()의 0이 월요일이다
WEEKDAYS_KO = dict(zip(WEEKDAYS, "월화수목금토일"))
DEFAULT_LABEL = "日付"

# 1/1(水), 5/6（火）, 2026/1/1(木), 1月1日(水), 5/6(火・祝). \d는 전각 숫자도 받는다
DATE = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})\s*[/年]\s*)?(?P<month>\d{1,2})\s*[/月]\s*"
    r"(?P<day>\d{1,2})\s*日?\s*[(（](?P<weekday>[月火水木金土日])(?:曜日?)?"
    r"(?:[・･][^)）]*)?[)）]"
)
# 두 날짜 사이가 이것뿐이면 기간이다. 앞 날짜의 시각(15:00)은 건너뛴다
RANGE_GAP = re.compile(r"\s*(?:\d{1,2}[:：]\d{2})?\s*[～~〜\-－]\s*")
# 날짜 앞의 "開催期間：" 같은 이름. 숫자로 시작하는 것(15:00의 15)은 이름이 아니다
LABEL = re.compile(
    r"([^\s\d:：【】\[\]「」『』()（）、。※■□◆◇●○★☆]"
    r"[^\s:：【】\[\]「」『』()（）、。※■□◆◇●○★☆]*)\s*[:：]"
)


def check_weekday(bundle: dict, llm: LlmClient) -> list[Finding]:
    period = bundle["event_settings"].get("period")
    return [
        finding
        for doc in DOCS
        if doc in bundle["wording"]
        for line in bundle["wording"][doc]["ja"].splitlines()
        for finding in check_line(doc, line, period)
    ]


def check_line(doc: str, line: str, period: dict | None) -> list[Finding]:
    findings = []
    previous, label = None, DEFAULT_LABEL
    for match in DATE.finditer(line):
        is_end = previous is not None and RANGE_GAP.fullmatch(
            line[previous.end() : match.start()]
        )
        if not is_end:
            labels = LABEL.findall(line[: match.start()])
            label = labels[-1] if labels else DEFAULT_LABEL
        findings.append(
            compare_date(doc, label, "end" if is_end else "start", match, period)
        )
        previous = match
    return findings


def compare_date(doc, label, role, match, period) -> Finding:
    written = match["weekday"]
    day = resolve_date(match, period)
    weekday_side = Side(f"{doc}[{label}].{role}_weekday", written, match[0])
    date_side = Side(
        f"{doc}[{label}].{role}_date", day.isoformat() if day else None, match[0]
    )
    if day is None:
        status = "unverifiable"
        reason = "연도를 정할 수 없거나 달력에 없는 날짜라 요일을 계산할 수 없음"
    elif WEEKDAYS[day.weekday()] == written:
        status = "match"
        reason = f"{day.isoformat()}은 {WEEKDAYS_KO[written]}요일"
    else:
        status = mismatch_status(weekday_side.ref)
        actual = WEEKDAYS_KO[WEEKDAYS[day.weekday()]]
        reason = (
            f"{day.isoformat()}은 {actual}요일인데 {WEEKDAYS_KO[written]}요일로 적힘"
        )
    return Finding(CHECK, status, (weekday_side, date_side), reason, "code")


def resolve_date(match, period: dict | None) -> date | None:
    """적힌 연도를 쓰고, 없으면 설정의 기간에 가장 가까운 연도를 고른다."""
    month, day = int(match["month"]), int(match["day"])
    if match["year"]:
        return make_date(int(match["year"]), month, day)
    if period is None:
        return None
    start = date.fromisoformat(period["start"][:10])
    end = date.fromisoformat(period["end"][:10])
    candidates = [
        d
        for year in range(start.year - 1, end.year + 2)
        if (d := make_date(year, month, day))
    ]
    return min(candidates, key=lambda d: distance(d, start, end), default=None)


def make_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def distance(day: date, start: date, end: date) -> int:
    if start <= day <= end:
        return 0
    return min(abs((day - start).days), abs((day - end).days))
