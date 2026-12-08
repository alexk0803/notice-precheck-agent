# 과제 03 레퍼런스: AI를 활용한 새로운 서비스 기획

2026-12-04 조사. ✔는 원문을 직접 열어 확인한 항목이고, `미검증`은 검색 스니펫으로만 본 항목이다. 회사가 밝힌 수치는 그대로 옮겼다.

## ENSAPIA 심사위원이 보는 것

- ✔ 한국 사내 해커톤(2026-02, 8팀, https://blog.ensapia.engineering/2026/04/23/second-korea-ai-hackathon/):
  - 심사 기준: AI 활용도, 실용성, 기술성, 창의성.
  - 1위: 일상의 불편에서 출발했고 「AIの判断を盲信せず自ら検証を重ね」라는 평을 받았다.
  - 3위: 「類似製品が既に存在する」가 아쉬운 점으로 지적됐다.
- 발표에 꼭 넣을 것: AI 결과를 어떻게 검증했는지(정확도 표 등), 비슷한 서비스와 무엇이 다른지. 후자는 대회 필수 항목이기도 하다.

## 주최 측 예시 5개의 포화도

| 예시 | 판단 | 근거 |
| --- | --- | --- |
| 수업 녹음 → 시험 예상 문제 | 레드오션 | ✔ 다글로 'AI 퀴즈', 클로바노트, NotebookLM 퀴즈(2025-11), Turbo AI 500만 명. 전 NotebookLM 팀이 만든 Huxe도 2026-05에 종료됐다 |
| 동아리 회의록 → 할 일 | 회의록 요약은 레드오션, 동아리 운영은 일부 공백 | ✔ 클로바노트 "다음 할 일" 추출, 카카오톡 '대화 요약'(2026-07). 총무 전용 제품은 찾지 못했다 (`미검증`) |
| 캐릭터 일기 | 아이디어 수준에서 레드오션 | ✔ 컬로그, RPG Diary, Rosebud(투자 600만 달러). 일본에도 비슷한 앱이 여럿이다 (`미검증`) |
| 사진 → 고장 원인 | 일부 공백 | ✔ iFixit FixBot(2025-12)은 기기 수리 중심이다. "ChatGPT에 사진 올리면 되지 않나"라는 질문이 나올 것이다 |
| 연주 영상 → 연습 구간 | 일부 공백 | ✔ Yousician은 자사 커리큘럼 곡만, Moises는 구간을 사람이 고른다 |

출처: https://www.hankyung.com/article/2025112703431, https://9to5google.com/2025/11/06/notebooklm-app-flashcards-quizzes/, https://techcrunch.com/2026/05/22/audio-generation-app-huxe-founded-by-former-notebooklm-developers-shuts-down/, https://www.kakaocorp.com/page/detail/12082?lang=KOR, https://www.ifixit.com/News/114700/introducing-fixbot, https://moises.ai/features/

## 대학 해커톤 경향

- 전체 출품 주제 통계는 공개된 것이 없다.
- ✔ 수상작에는 접근성·사회적 약자 주제가 많았다: SKT FLY AI 9기 대상 '꿀노트'(https://news.sktelecom.com/230405), AI·SW중심대학 경진대회 수상 6개 중 3개가 시각장애인 대상(https://etnews.com/20261125000418).
- ✔ 승부를 가른 요인: 실제 사용자로 검증했는지, 핵심 기능 1~2개를 완성했는지. 한 심사위원의 말로는 "Simple but complete can beat ambitious but unclear" (https://dev.to/amising6/what-i-learned-after-reviewing-many-ai-and-developer-projects-as-a-hackathon-judge-2g06).
- ✔ LLM API를 얇게 감싸 비슷한 채팅 화면으로 끝나는 출품이 많다 (https://ttj.kr/article/ai%EA%B0%80-%EB%8D%B0%EB%AA%A8%EB%A5%BC-%ED%8F%89%EC%A4%80%ED%99%94%ED%95%9C-%EC%8B%9C%EB%8C%80-%ED%95%B4%EC%BB%A4%ED%86%A4%EC%9D%80-%EB%AC%B4%EC%97%87%EC%9D%84-%ED%8F%89%EA%B0%80%ED%95%B4%EC%95%BC-%ED%95%A0%EA%B9%8C).

## "AI를 빼면 성립하지 않는" 서비스 패턴

- **카메라 입력 → 판단.** 7일 MVP에 가장 맞다. ✔ Cal AI(음식 사진 → 칼로리), FixBot(사진 → 고장 진단).
- **흩어진 입력 → 나에게 맞춘 결과물.** ✔ Turbo AI, Rosebud.
- **나를 기억하고 먼저 말 거는 캐릭터.** ✔ Tolan(이용자의 70%가 여성), Momo. 다만 기억과 재방문 효과는 7일 안에 검증하기 어렵다.
- ✔ 캐릭터만으로는 "AI가 핵심"이라는 근거가 되지 않는다. Finch는 생성 AI 없이도 평점 4.9, 평가 약 78.2만 건이다 (https://apps.apple.com/app/id1528595748).

## 사용자 인터뷰 (필수 3명 이상)

- ✔ Mom Test(https://mtlynch.io/book-reports/the-mom-test/): 아이디어가 아니라 상대의 지난 사례를 묻는다. 칭찬은 근거로 쓰지 않는다. 한 말을 그대로 적는다.
- ✔ YC 5문항(https://www.ycombinator.com/blog/startup-school-week-1-recap-kevin-hale-and-eric-migicovsky):
  1. 가장 어려운 점은?
  2. 마지막으로 겪은 때는?
  3. 왜 어려웠나?
  4. 무엇을 해 봤나?
  5. 그 해결책의 아쉬운 점은?
- 꼭 물을 것: 지금 ChatGPT를 쓰고 있는지.

## 조사 에이전트가 낸 세부 주제 후보

1. **자취방 SOS.** 하자 사진 한 장으로 원인 후보, 긴급도, 책임 소재 가능성, 집주인에게 보낼 메시지 초안을 만든다.
   - 근거: 2026년 1~4월 임대차분쟁조정 618건 중 147건이 유지·수선 분쟁이었다는 보도(조사 에이전트 ✔, 본인은 미확인, https://www.mt.co.kr/article/2026062414343360002).
   - 주의: 법률 자문처럼 보이면 안 된다.
2. **단톡방 총무 캐릭터.** 단톡방 내보내기 파일에서 회비·참석 응답 미완료자를 추적하고, 캐릭터 말투로 독촉 초안을 만든다.
   - 캐릭터가 사람이 하기 어색한 독촉을 대신 맡는다는 점이 ENSAPIA와 맞닿는다.
   - 위험: 주최 측 예시와 가까워 다른 팀과 겹칠 수 있다.
3. **내 커버곡 연습 처방.** 원곡 파트와 내 녹음을 비교해 어긋난 구간 3곳을 찾는다.
   - Spotify basic-pitch를 쓴다 (https://github.com/spotify/basic-pitch).
   - 기술적 차별화가 가장 크지만 위험도 가장 높다.
