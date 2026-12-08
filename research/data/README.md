# research/data

원문 저장본은 저장소에 올리지 않는다(계획서 R12). 필요하면 아래 출처에서 다시 받거나 팀원에게 받는다.

| 파일 | 출처 | 수집일 | 쓰는 곳 |
| --- | --- | --- | --- |
| `pokecolo-bug-log-2026-12-04.html` | 포케코로 공식 버그 기록 https://pokecoloinfo.com/bug/ | 2026-12-04 | `tools/bug_log_stats.py`, 실수 13건 표 |
| `appstore-reviews-2026-12-04/` | App Store 공식 RSS (형식은 아래) | 2026-12-04 | `research/challenge-01-avatar-ai-references.md` |

- App Store RSS 형식: `https://itunes.apple.com/<jp 또는 kr>/rss/customerreviews/page=N/id=<앱ID>/sortby=mostrecent/json`
- 앱 ID: 포케코로 451684733, 리블리 1553045339, 포케유니 6757843721. 리블리 파생작은 `lookup_jp.json`에 있다.
- 저장소 맨 위의 `event-config-*.json`도 올리지 않는다. 대회 홈페이지(https://ensapia.second-team.com/e/gachon)를 `tools/rsc_dump.py`로 덤프한 것이다(2026-11-26, 2026-12-04).
