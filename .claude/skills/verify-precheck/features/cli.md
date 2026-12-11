# CLI 묶음 검수

묶음 파일 하나를 터미널에서 검수한다. 리포트를 JSON으로 낸다. 리포트에는 묶음 판정(`verdict`), 호출 수와 토큰(`llm`), 판정 항목(`findings`)이 있다. 판정 항목마다 상태, 단계(`stage`: `call`, `extract`, `compare`), 두 쪽 값, 이유가 있다. 평가가 실패 원인을 가를 때 이 단계를 쓴다.

## Sub-features

- `cli-report`: 저장된 응답으로 묶음 하나를 검수해 리포트 JSON을 낸다. 종료 코드는 0이다.
- `cli-stage`: 판정 항목마다 `stage`가 있다. 일치와 불일치는 `compare`, 호출 실패는 `call`, 값을 못 읽음은 `extract`다.
- `cli-bad-input`: 형식에 맞지 않는 묶음이나 없는 파일이면 종료 코드 2와 이유를 낸다.

## How to get to it (user POV)

- `python -m agent <묶음 파일>`을 저장소 맨 위에서 돌린다. 이 스킬에서는 호출 방식을 직접 정하는 `app.py cli`로 돌린다.

## Driving it with app.py

Preconditions:

- 앱을 띄우지 않아도 된다.

- **리포트.** `app.py cli goldset/dev/dev-ko-winter-sale.json`. `종료 코드 0`, `판정 blocked, 호출 1번`이 나온다. 항목 줄은 아홉 줄이고 다음 넷이 들어 있다. 나머지는 기간과 이름의 `match@compare` 줄이다.
  - `match@compare discount`
  - `critical@compare discount: 공지는 30%, 설정은 10%`
  - `match@compare weekday`
  - `critical@compare weekday: 2026-12-25은 금요일인데 목요일로 적힘`
- **팝아이 세일.** `app.py cli goldset/dev/dev-sale-popeye.json`. `판정 blocked, 호출 1번`, `critical@compare discount: 공지는 30%, 설정은 10%`와 `match@compare name` 두 줄이 나온다. `--mode fake`로 돌리면 `unverifiable@call discount: 모델 호출 실패 (가짜 HTTP 503)`이다.
- **호출 실패 단계.** `app.py cli goldset/dev/dev-sale-popeye.json --mode fake --fake timeout`. `unverifiable@call discount: 모델 응답 시간 초과 (50초 안에 답이 없음)`가 나온다.
- **잘못된 입력.** `app.py cli goldset/dev/없는-묶음.json`. 종료 코드 2가 나오고, `.log`의 stderr에 이유가 있다. 리포트(`.json`)는 남기지 않는다.
- **증거.** `.verify/evidence/cli-<시각>/<묶음>.json`(리포트)과 `<묶음>.log`(명령, 종료 코드, stderr)를 남긴다. 판정은 JSON의 `verdict`와 `findings[].stage`로 인용한다.

## Gotchas

- `python -m agent`를 직접 돌리면 저장소의 `.env`를 읽는다. `.env`에 `LLM_MODE=live`가 있으면 실제 호출이 나간다. `app.py cli`는 호출 방식을 늘 직접 정해 이 길을 막는다.
- `app.py cli`는 `goldset/holdout/`(가린 묶음) 아래 파일을 종료 코드 2로 거부한다. 가린 묶음은 평가 스크립트만 읽는다.
- `--out`이 없으면 부를 때마다 새 `cli-<시각>` 폴더가 생긴다. 한 번의 검증에서 나온 CLI 증거를 한곳에 모으려면 같은 `--out`을 준다.
