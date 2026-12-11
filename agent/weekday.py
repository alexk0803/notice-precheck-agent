"""요일 검사. 문구에 요일과 함께 적힌 날짜마다 요일을 코드로 계산해 맞춰 본다(FR-06). LLM은 쓰지 않는다."""

import re
from dataclasses import dataclass
from datetime import date

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.wording import original_lang, original_text

CHECK = "weekday"
DOCS = ("notice", "entry_form", "push")
# 이유는 한국어로 쓴다. date.weekday()의 0이 월요일이다
KO_WEEKDAYS = "월화수목금토일"
# 이름을 끊는 기호. 이름은 줄 첫머리나 이 기호 뒤부터 콜론 앞까지다
STOPS = r":：【】\[\]「」『』()（）、。※■□◆◇●○★☆"
# 한국어는 문장 부호와 목록 기호(- ·)도 이름을 끊는다
KO_STOPS = STOPS + r",.!?~\-·•"
# 머리말을 감싸는 괄호. 【開催期間】처럼 쓴다
BRACKETS = r"【〔［\[《≪〈＜"
CLOSERS = r"】〕］\]》≫〉＞"
# 날짜와 같은 줄에서 날짜 앞에 있는 괄호 머리말
BRACKET_LABEL = re.compile(rf"[{BRACKETS}]\s*([^{CLOSERS}]+?)\s*[{CLOSERS}]")
# 날짜가 없는 줄 전체가 머리말이면 그 아래 날짜의 이름이다. ■開催期間, 【開催期間】, 開催期間：
# 기호 뒤가 문장(쉼표, 마침표, 느낌표)이면 목록 한 줄이라 머리말로 보지 않는다
HEADING = re.compile(
    rf"\s*(?:[{BRACKETS}]\s*(?P<bracket>[^{CLOSERS}]+?)\s*[{CLOSERS}]"
    r"|[■□◆◇●○★☆▼▽◎]\s*(?P<bullet>[^:：、。,.!?！？]{1,20}?))\s*[:：]?\s*"
)


@dataclass(frozen=True)
class Notation:
    """원문 언어 하나의 날짜 표기. date의 이름 붙은 묶음은 year, month, day, weekday다."""

    weekdays: str
    date: re.Pattern
    # 요일이 없어도 되는 날짜. 기간 검사가 쓴다. 요일이 있으면 그 괄호까지 먹는다
    any_date: re.Pattern
    label: re.Pattern
    default_label: str


# 날짜와 그 뒤의 요일 괄호. 날의 숫자 바로 뒤에는 숫자가 오지 않는다
JA_DAY = (
    r"(?<!\d)(?:(?P<year>\d{4})\s*[/年]\s*)?(?P<month>\d{1,2})\s*[/月]\s*"
    r"(?P<day>\d{1,2})(?!\d)\s*日?"
)
JA_WEEKDAY = r"\s*[(（](?P<weekday>[月火水木金土日])(?:曜日?)?(?:[・･][^)）]*)?[)）]"
KO_DAY = (
    r"(?<!\d)(?:(?P<year>\d{4})\s*[년./]\s*)?(?P<month>\d{1,2})\s*[월./]\s*"
    r"(?P<day>\d{1,2})(?!\d)\s*일?"
)
KO_WEEKDAY = r"\s*[(（](?P<weekday>[월화수목금토일])(?:요일)?[)）]"

NOTATIONS = {
    # 1/1(水), 5/6（火）, 2026/1/1(木), 1月1日(水), 5/6(火・祝). \d는 전각 숫자도 받는다.
    # 일본어는 낱말을 띄어 쓰지 않으므로 공백도 이름을 끊는다
    "ja": Notation(
        weekdays="月火水木金土日",
        date=re.compile(JA_DAY + JA_WEEKDAY),
        any_date=re.compile(f"{JA_DAY}(?:{JA_WEEKDAY})?"),
        # 숫자로 시작하거나 끝나는 것(15:00의 15, お昼12:00의 お昼12)은 이름이 아니다
        label=re.compile(rf"([^\s\d{STOPS}](?:[^\s{STOPS}]*[^\s\d{STOPS}])?)\s*[:：]"),
        default_label="日付",
    ),
    # 12월 18일(금), 2026년 12월 18일(금요일), 2026.12.18(금), 12.18(금), 12/18(금).
    # 한국어 이름은 띄어 쓰므로(응모 기간:) 공백은 이름 안에 둔다
    "ko": Notation(
        weekdays=KO_WEEKDAYS,
        date=re.compile(KO_DAY + KO_WEEKDAY),
        any_date=re.compile(f"{KO_DAY}(?:{KO_WEEKDAY})?"),
        label=re.compile(
            rf"([^\s\d{KO_STOPS}](?:[^{KO_STOPS}]*[^\s\d{KO_STOPS}])?)\s*[:：]"
        ),
        default_label="날짜",
    ),
}
# 날짜 뒤에 붙는 시각. 15:00, お昼12:00, 15時, 오후 3시
TIME = r"(?:[^\d\s～~〜\-－]{0,3}\s*\d{1,2}(?:[:：]\d{2}|時(?:\d{1,2}分)?|시(?:\s*\d{1,2}분)?))"
# 두 날짜 사이가 이것뿐이면 기간이다. 앞 날짜의 시각은 건너뛴다
RANGE_GAP = re.compile(rf"\s*{TIME}?\s*[～~〜\-－]\s*")
# 날짜 바로 뒤(시각은 건너뜀)가 이것이면 끝나는 날이다. 5/6(火)23:59まで
END_CUE = re.compile(rf"\s*{TIME}?\s*(?:まで|까지)")


def check_weekday(bundle: dict, llm: LlmClient) -> list[Finding]:
    period = bundle["event_settings"].get("period")
    notation = NOTATIONS[original_lang(bundle)]
    findings = []
    for doc in DOCS:
        if doc not in bundle["wording"]:
            continue
        # 날짜 없는 머리말 줄은 다음 머리말까지 그 아래 날짜의 이름이 된다
        heading = None
        for line in original_text(bundle, doc).splitlines():
            if notation.date.search(line):
                findings += check_line(notation, doc, line, period, heading)
            else:
                heading = heading_of(notation, line) or heading
    return findings


def heading_of(notation: Notation, line: str) -> str | None:
    """날짜 없는 줄이 머리말이면 그 이름."""
    if match := HEADING.fullmatch(line):
        return match["bracket"] or match["bullet"]
    if line.rstrip().endswith((":", "：")) and (labels := notation.label.findall(line)):
        return labels[-1]
    return None


def check_line(
    notation: Notation, doc: str, line: str, period: dict | None, heading: str | None
) -> list[Finding]:
    findings = []
    previous, label = None, notation.default_label
    for match in notation.date.finditer(line):
        is_end = previous is not None and RANGE_GAP.fullmatch(
            line[previous.end() : match.start()]
        )
        if not is_end:
            label = (
                line_label(notation, line[: match.start()])
                or heading
                or notation.default_label
            )
        role = "end" if is_end or END_CUE.match(line, match.end()) else "start"
        findings.append(compare_date(notation, doc, label, role, match, period))
        previous = match
    return findings


def line_label(notation: Notation, before: str) -> str | None:
    """날짜 앞의 이름. 콜론 이름(開催期間：)과 괄호 머리말(【開催期間】) 중 날짜에 가까운 것이다."""
    found = [(m.end(), m[1]) for m in notation.label.finditer(before)]
    found += [(m.end(), m[1]) for m in BRACKET_LABEL.finditer(before)]
    return max(found)[1] if found else None


def compare_date(notation, doc, label, role, match, period) -> Finding:
    written = match["weekday"]
    written_ko = KO_WEEKDAYS[notation.weekdays.index(written)]
    day = resolve_date(match, period)
    weekday_side = Side(f"{doc}[{label}].{role}_weekday", written, match[0])
    date_side = Side(
        f"{doc}[{label}].{role}_date", day.isoformat() if day else None, match[0]
    )
    if day is None:
        status, stage = "unverifiable", "extract"
        reason = "연도를 정할 수 없거나 달력에 없는 날짜라 요일을 계산할 수 없음"
    elif notation.weekdays[day.weekday()] == written:
        status, stage = "match", "compare"
        reason = f"{day.isoformat()}은 {written_ko}요일"
    else:
        status, stage = mismatch_status(weekday_side.ref), "compare"
        actual = KO_WEEKDAYS[day.weekday()]
        reason = f"{day.isoformat()}은 {actual}요일인데 {written_ko}요일로 적힘"
    return Finding(CHECK, status, (weekday_side, date_side), reason, "code", stage)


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
