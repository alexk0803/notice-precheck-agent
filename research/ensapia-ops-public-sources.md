# ENSAPIA 서비스 운영 업무: 공개 자료 근거

2026-11-26 조사. 과제 02 필수 1번("현재 처리 순서를 공개 자료로 뒷받침")의 근거 모음이다. ✔는 원문을 직접 열어 확인한 항목이고, 나머지는 조사 에이전트가 보고한 내용이다.

약칭: PC = 포케코로 도움말 `https://pokecolo.cocone.co.jp/hc/ja/articles/<id>`, LV = 리블리 아일랜드 도움말 `https://livly.zendesk.com/hc/ja/articles/<id>`. 두 도움말 센터 모두 Zendesk 공개 API로 원문 JSON을 받을 수 있다(`/api/v2/help_center/ja/articles/<id>.json`).

## 신고와 제재

- PC는 앱 내 문의 폼의 「不正・迷惑行為」 분류로 신고를 받는다. Friend☆Room에서는 멤버 목록에서 신고한다 (PC/30754060976537). 신고에는 답장하지 않는다 (PC/202474670).
- PC 제재는 기능 제한이나 이용 정지다. 악의적인 집단 신고는 판단에서 제외한다고 밝히고, 대상 게시물은 공개하지 않는다 (PC/360033464051).
- ✔ LV는 신고 수가 기준을 넘은 전시 작품을 자동으로 공개 중지한다 (LV/46782597681945). 전시 작품은 일러스트와 사진이다.
- 두 서비스의 이용약관은 §4 금지행위 11개와 §6 제재가 같다. 2026-06-22에 개정됐다 (https://pokecoloinfo.com/rules, https://livlyinfo.com/rules/).
- PC 커뮤니티 규칙에서 RMT와 사기는 무기한 정지 대상이다 (https://www.pokecolo.jp/rules/).
- 미확인: LV가 2026-09-14 부정행위 단속 중 위반이 없는 계정을 잘못 정지했다고 인정하고 1,000GP를 보상했다. X 검색 스니펫으로만 확인했으며 원문은 열지 못했다 (https://x.com/newLivlyIsland/status/2100148313471471623).

## 계정 탈취와 복구

- ✔ PC는 남의 이메일과 비밀번호로 로그인해 아이템을 자기에게 선물하는 부정행위를 확인했다고 밝혔다. 악질이면 경찰에 신고한다고 한다 (PC/202464880, 2026-07-03 갱신).
- PC 계정 복구는 폼의 「アカウントの復旧・引継」 분류로 받는다. 등록 이메일 일치나 기기 정보 일치로 본인을 확인하고, 유저 코드·이름·이메일을 받는다 (PC/214280203).
- LV 계정 복구에는 프로필의 앱 ID가 필요하고, 증빙이 약하면 거절한다 (LV/46782185910169, LV/19788724826649).

## 거래와 재화

- PC 선물은 거래가 아니라서 사기 피해를 보상하지 않는다. 신고할 때 상대 이름과 코드, 날짜, 아이템, 장소를 적는다 (PC/900004368363). 중개 거래 서비스 とりポス는 아이템당 50도나다 (PC/360037438032).
- LV 거래는 레벨 10 이상, 최대 8개, 아이템당 30GP이고 24시간이 지나면 자동 취소된다 (LV/5080628022681).

## 장애

- PC 공식 버그 기록(https://pokecoloinfo.com/bug/)에는 2025-11-26~2026-11-25에 56건이 있다. 대부분 표시·UI 버그다. 가격 오류와 도나 환불, 구매 화면 충돌, 구글 연동 후 로그인 실패도 있다.
- 내부 장애 대응 절차에 대한 공개 자료는 찾지 못했다.

## 다국어

- PC는 일본어만 제공한다. LV는 일본어, 영어, 번체 중국어, 한국어로 운영하고 이벤트 페이지도 네 언어로 낸다 (https://www.livly.com/).

## 운영과 AI

- ✔ SENA는 포케코로 앱의 문의 기능으로 동작하는 AI 챗봇이다. 기존 폼 문의를 대체하려고 만들었다. 지원 분류는 계정 복구, 결제, 의견, 버그 신고, 부정·민폐 행위 신고, 일반 질문이다. 2명이 약 1.5개월에 만들었다 (https://blog.ensapia.engineering/2026/05/28/ai-driven-development-case-study-sena/). 출시 날짜는 글에 없다.
- LV 서버팀은 다른 팀의 조사 요청을 처리할 때 Claude Code를 쓴다 (https://blog.ensapia.engineering/2026/10/08/serverside-ai-utilization-livly-island/).
- CS나 모더레이션 채용 공고, 외주 여부는 찾지 못했다.

## 신고 처리 시간 비교 기준 (EU DSA 투명성 보고서)

| 플랫폼 | 기간 | 신고 수 | 처리 시간 중앙값 |
| --- | --- | --- | --- |
| Roblox | 2024-02-17~2024-12-31 | 371,934 | 10분 |
| Supercell | 2025 | 124 | 14.8시간 |
| Tumblr | 2025 상반기 | 105 | 8.45시간 |

출처: https://about.roblox.com/transparency, https://assets.ctfassets.net/l0vtemss68t8/vkyelFA2Sn2AnbMM5tJ3V/3e9a93806a6ab92f8eb875e5f826543d/Supercell_DSA_transparency_report_2025.xlsx, https://transparency.automattic.com/tumblr/digital-services-act/eu-notices-of-illegal-content-summary/2025-jan-1-jun-30
