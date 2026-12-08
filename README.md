# notice-precheck-agent

이벤트 공지 출고 전 검수 에이전트(가칭). ENSAPIA AI 해커톤 개발 트랙, 과제 02 "AI 에이전트로 서비스 운영 업무 개선하기" 참가작이다.

> 고객에게 나가는 공지, 응모 폼, PUSH를 이벤트 설정과 서로 대조해서, 어긋나면 게시 전에 멈추는 에이전트

## 상태

2026-12-08에 모델을 Groq 무료 플랜의 `openai/gpt-oss-120b`로 정했다. 지금은 할인 공지 한 건의 할인율을 설정과 대조하는 첫 검사(`agent/discount_check.py`)만 돈다.

## 팀

| 이름 | 역할 |
| --- | --- |
| 김진현 | 팀장, B. 에이전트 |
| 구보민 | A. 정답 세트와 평가 |
| 김경훈 | C. 화면과 제출물 |

맡는 일과 다 됐다고 보는 기준은 [CONTRIBUTING.md](CONTRIBUTING.md)의 "역할"에 있다.

## 문서

| 문서 | 내용 |
| --- | --- |
| [세부 주제 확정안](docs/topic-definition.md) | 왜 만드나 |
| [요구사항 정의서](docs/requirements-definition.md) | 무엇을 만드나, 끝났다고 보는 기준 |
| [프로젝트 계획서](docs/project-plan.md) | 누가 언제 하나, 위험 |
| [구현 계획서](docs/build-plan.md) | 검증, 데이터 만들기, 화면, 데모를 어떻게 하나 |
| [용어집](GLOSSARY.md) | 팀이 쓰는 말의 뜻 |

## 시작하기

1. OneDrive처럼 동기화되는 폴더 밖에 클론한다.
2. Python 3.12를 설치한다.
3. `.env.example`을 `.env`로 복사한다. 키를 만드는 방법은 [CONTRIBUTING.md](CONTRIBUTING.md)의 "모델과 키"에 있다.
4. 작업 전에 [CONTRIBUTING.md](CONTRIBUTING.md)를 읽는다. Claude, Codex 같은 AI 도구는 [AGENTS.md](AGENTS.md)를 읽는다.
5. 시험은 `python -m pytest`로 돌린다. 키가 없어도 돈다.

## 일정

날짜별 작업은 [프로젝트 계획서](docs/project-plan.md) 4장에, 중간 점검은 GitHub 마일스톤에 있다. 제출 마감은 2026-12-13(일) 23:59다.
