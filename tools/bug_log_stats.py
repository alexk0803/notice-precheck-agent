"""포케코로 공식 버그 기록(https://pokecoloinfo.com/bug/) 저장본에서 장애 공지 수치를 센다.

사용법: python -I tools/bug_log_stats.py research/data/pokecolo-bug-log-2026-12-04.html
"""

import collections
import datetime
import html
import pathlib
import re
import statistics
import sys

sys.stdout.reconfigure(encoding="utf-8")

raw = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
text = re.sub(
    r"<!--.*?-->", "", raw, flags=re.DOTALL
)  # 주석 처리된(비공개) 항목은 뺀다
text = re.sub(r"<script.*?</script>|<style.*?</style>", "", text, flags=re.DOTALL)
text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
text = re.sub(r"[ \t　]+", " ", text)
text = re.sub(r"\n\s*\n+", "\n", text)

STAMP = r"20\d\d/\d{1,2}/\d{1,2} \d{1,2}:\d\d ?掲載"
entries = [p for p in re.split(rf"\n(?={STAMP})", text) if re.match(STAMP, p)]


def posted_at(entry):
    return datetime.datetime(
        *map(int, re.match(r"(\d+)/(\d+)/(\d+) (\d+):(\d+)", entry).groups())
    )


last_posted = max(posted_at(e) for e in entries)
cutoff = last_posted - datetime.timedelta(days=365)
recent = [e for e in entries if posted_at(e) >= cutoff]
updated = lambda e: re.search(r"更新[)）]", e[:40])
compensation = re.compile(
    r"補填|補償|再配布|お詫びの品|返還|返却|お贈り|付与いたし|返金"
)

print(
    "공지 수",
    len(entries),
    "기간",
    min(map(posted_at, entries)).date(),
    "~",
    last_posted.date(),
)
print("연도별", sorted(collections.Counter(e[:4] for e in entries).items()))
print(
    "최근 365일", len(recent), "그중 게시 후 갱신", sum(1 for e in recent if updated(e))
)
print("전체 게시 후 갱신", sum(1 for e in entries if updated(e)))
print(
    "보상·재배포 언급 전체",
    sum(1 for e in entries if compensation.search(e)),
    "최근 365일",
    sum(1 for e in recent if compensation.search(e)),
)

# 【発生期間】의 시작 시각부터 게시 시각까지 걸린 시간
lags = []
for e in entries:
    pub = posted_at(e)
    m = re.search(
        r"【発生期間】\s*(?:(\d{4})/)?(\d{1,2})/(\d{1,2})(?:\([^)]*\))?\s*(\d{1,2}):(\d{2})",
        e,
    )
    if not m:
        continue
    year = int(m[1]) if m[1] else pub.year
    start = datetime.datetime(year, int(m[2]), int(m[3]), int(m[4]), int(m[5]))
    if start > pub:
        start = start.replace(year=year - 1)
    lags.append((pub - start).total_seconds() / 3600)
lags.sort()
q = lambda p: round(lags[int(len(lags) * p)], 1)
print(
    "발생→게시 시간(h) n",
    len(lags),
    "중앙값",
    round(statistics.median(lags), 1),
    "p25",
    q(0.25),
    "p75",
    q(0.75),
    "2시간 이내",
    sum(1 for h in lags if h <= 2),
    "24시간 초과",
    sum(1 for h in lags if h > 24),
)
