# 에이전트 작업 지침

이 저장소는 ENSAPIA AI 해커톤 팀의 "이벤트 공지 출고 전 검수 에이전트"다. 사람용 협업 규칙의 원본은 `CONTRIBUTING.md`이고, 여기에는 AI 도구가 작업할 때마다 지킬 것만 적는다. 둘이 다르면 `CONTRIBUTING.md`를 따른다.

## 늘 지킬 것

- 변경은 `<역할>/<짧은-설명>` 브랜치에서 만들고 PR로 합친다. `main`에는 직접 커밋하거나 push하지 않는다.
- PR 제목은 `[작업번호] 한 일` 형식의 한국어로 쓰고, 본문에 `Closes #이슈번호`와 "왜 이렇게 했나" 한 줄을 넣는다. 커밋의 `Co-Authored-By` 줄은 남긴다.
- 비밀값은 `.env`에만 둔다. 커밋, 이슈, PR 본문에는 키를 쓰지 않는다.
- `goldset/holdout/`(가린 묶음)과 그 기준 답안, 저장된 응답, 작성 메모는 마지막 평가 세 회차가 끝날 때까지 평가 스크립트와 가린 묶음 작성·검토 에이전트만 읽는다. 검사기를 만들거나 고치는 세션은 열지 않고, 그 내용을 코드, 지시문, 테스트, 예시 묶음, 이슈로 옮기지 않는다. 검사기가 정답에 맞춰지는 것을 막기 위해서다. 만드는 방법은 `CONTRIBUTING.md`의 "가린 묶음"에 있다.
- 원문 저장본(`research/data/`, `event-config-*.json`)은 커밋하지 않는다.
- 테스트와 자동 검사는 `LLM_MODE=fake`나 `recorded`로 돌린다. 실제 호출(`live`)은 사람이 시킬 때만 한다. 호출마다 돈이나 무료 한도가 든다.
- 묶음 형식(`goldset/bundle.schema.json`)은 선택 항목을 더하기만 한다.
- 도메인 용어는 `GLOSSARY.md`를, 코드 이름은 `CONTRIBUTING.md`의 "코드에서 쓰는 이름" 표를 따른다. 코드 이름은 영어로, 주석·문서·화면·커밋은 한국어로 쓴다.

## 이슈

GitHub Issues를 `gh`로 다룬다. 방법은 `docs/agents/issue-tracker.md`에 있다. 라벨은 역할 라벨만 쓴다(`docs/agents/triage-labels.md`).

## 도메인 문서

`GLOSSARY.md`와 `docs/adr/`이다. 읽는 방법은 `docs/agents/domain.md`에 있다.

## 화면 검증

화면이나 CLI를 고친 뒤 실제로 되는지는 `.claude/skills/verify-precheck/SKILL.md`대로 앱을 띄우고 장면을 돌려 증거를 남긴다.
