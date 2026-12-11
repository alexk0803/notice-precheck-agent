# 호출 실패와 상한

LLM 호출이 실패하면(연결 실패, 시간 초과, JSON이 아닌 응답) 할인율 검사는 출고 가능으로 넘어가지 않는다. 확인 불가 근거 행으로 차단되고, 그 행의 `이유:` 줄이 무엇이 실패했거나 없는지 말한다. LLM을 쓰지 않는 요일 검사는 그대로 돈다. recorded 앱에서 저장된 응답이 없는 글도 실제 호출로 넘어가지 않고 같은 확인 불가가 된다. 실제로 부를 수 있는 앱(fake, `recorded_or_live`, live)은 접속마다 실제 호출이 5번이고, 다 쓰면 `오늘 실제 호출 한도를 다 썼어요`를 보이며 확인 불가로 차단한다. 2,000자를 넘는 문구는 어느 앱에서든 검수하지 않는다. 묶음 하나의 호출 상한 값(Secrets나 환경 변수의 `LLM_BUNDLE_CALLS`, `LLM_BUNDLE_TOKENS_GROQ`, `LLM_BUNDLE_TOKENS_CLAUDE`, `LLM_BUNDLE_SECONDS`)이 0보다 큰 수가 아니면 검수하지 않고 검수 버튼 아래 빨간 상자로 어느 값이 틀렸는지 알린다. 검사 코드가 예상하지 못한 예외를 내도 화면은 멈추지 않고 그 검사를 확인 불가로 보인다.

## Sub-features

- `failure-unverifiable`: 호출이 실패하면 판정 줄이 `차단 · 치명적 0 · 경고 0 · 확인 불가 1`이다. 근거 행의 이유는 실패 내용이다(fake error는 `모델 호출 실패 (가짜 HTTP 503)`, timeout은 `모델 응답 시간 초과 (50초 안에 답이 없음)`).
- `failure-isolated`: 같은 fake 앱에서도 요일만 보는 샘플은 `차단 · 치명적 1`로 정상 판정된다.
- `failure-recorded-miss`: recorded 앱에서 저장된 응답이 없는 공지를 검수하면 이유가 `이 문구의 저장된 응답이 없음. 저장된 응답만 재생하는 방식이라 실제로 부르지 않았음 (<파일>)`인 확인 불가가 된다.
- `limit-session`: 검수 버튼 아래에 `이 접속에서 남은 실제 호출: N/5번`이 보인다(recorded 앱에는 없다). 재생하지 않은 호출마다 1씩 준다. 0이 된 뒤 검수하면 리포트 위에 노란 `오늘 실제 호출 한도를 다 썼어요. …`가 뜨고, 근거 행의 이유는 `오늘 실제 호출 한도를 다 썼어요 (이 접속에서 쓸 수 있는 실제 호출을 다 씀)`이다.
- `limit-daily`: 데모 기본(Groq)에서 Groq가 429와 함께 50초보다 긴 `retry-after`를 주면 기다리지 않고 같은 노란 알림을 띄운다. 근거 행의 이유는 `오늘 실제 호출 한도를 다 썼어요 (Groq 하루 한도, HTTP 429, <초>초 뒤 다시 열림)`이다. 화면으로는 몰 수 없고 `tests/test_app_limits.py`가 가짜 Groq로 본다.
- `limit-bundle-value`: 묶음 호출 상한 값이 틀린 앱에서 검수를 누르면 검수 버튼 아래에 `묶음 하나의 호출 상한 값이 잘못돼서 검수하지 않았어요. 앱 설정의 Secrets나 환경 변수를 고쳐 주세요. (LLM_BUNDLE_CALLS는 0보다 큰 수다 (지금: 0))`가 빨간 상자(`st.error`)로 뜨고, 리포트는 빈 안내로 남는다. 검수 기록 파일에 줄을 남기지 않는다.
- `limit-bundle-calls`: 묶음 하나의 호출이 상한에 닿으면 남은 LLM 검사는 부르지 않고 확인 불가가 된다. 근거 행의 이유는 `묶음 호출 상한에 닿아 부르지 않음 (묶음 하나에 1번까지, 이 묶음에서 1번 부름)`이다. 노란 한도 알림은 뜨지 않는다. 기본 상한은 6번이라 샘플로는 닿지 않으니 상한을 낮춘 앱에서 본다.
- `check-crash`: 검사 하나가 예상하지 못한 예외를 내면 그 검사가 확인 불가 근거 행이 되고(이유에 예외 이름과 글), 다른 검사는 그대로 돈다. 화면 길로는 일으킬 수 없다. `tests/test_app.py`의 `test_check_crash_shows_unverifiable_card_and_screen_keeps_going`와 `tests/test_check.py`의 `test_check_crash_becomes_one_unverifiable_item_and_others_still_run`이 본다.
- `limit-length`: 공지, 응모 폼, PUSH 중 하나라도 2,000자를 넘으면 검수 버튼 아래에 `공지 문구가 2,001자예요. 2,000자를 넘는 문구는 검수하지 않아요. …`가 뜨고, 리포트는 비고, 남은 실제 호출은 그대로다.

## How to get to it (user POV)

- 호출 방식 표시가 `가짜 실패`인 앱에서 할인 샘플을 검수한다. 같은 샘플을 여섯 번 검수하면 상한에 닿는다.
- recorded 앱에서 할인 공지의 글을 바꿔 검수한다.
- 아무 앱에서나 공지 칸에 2,000자 넘게 넣고 검수한다.
- 사람은 Streamlit Secrets에 상한 값을 잘못 넣었을 때 검수를 눌러 본다. 이 스킬은 Secrets를 건드리지 않고 같은 값을 환경 변수로 준다(`launch --env`).
- 데모(`LLM_MODE=recorded_or_live`, 표시 `저장된 응답, 없으면 실제 호출`)에서는 샘플을 그대로 검수하면 재생되고 남은 횟수가 줄지 않는다. 공지를 고쳐야 실제로 부른다. 이 스킬은 이 방식으로 띄우지 않는다.

## Driving it with app.py

Preconditions:

- fake 앱: `app.py launch --port 8611 --mode fake`가 `준비됨`을 냈다. 다른 실패는 `--fake timeout`, `--fake broken_json`이다.
- recorded 앱이 8610에 떠 있다.
- 상한 값이 틀린 앱: `app.py launch --port 8612 --env LLM_BUNDLE_CALLS=0`이 `준비됨: … (LLM_MODE=recorded, LLM_BUNDLE_CALLS=0, …)`을 냈다.
- 상한을 낮춘 앱: `app.py launch --port 8612 --env LLM_BUNDLE_CALLS=1`. env 앱은 한 번에 하나이니 앞의 8612는 먼저 stop한다.

- **호출 실패와 요일 분리.** `app.py drive --port 8611 llm-failure`. 다음이 차례로 나온다.
  - `가짜 실패` 표시
  - 일본어 할인 샘플: `차단 · 치명적 0 · 경고 0 · 확인 불가 1`, 판정 줄 아래 `LLM 호출 1회 · 토큰 0`(재생 표시 없음)
  - 요일 샘플: `차단 · 치명적 1 · 경고 0 · 확인 불가 0`
- **접속 상한.** `app.py drive --port 8611 live-limit`. 할인 샘플을 다섯 번 검수하며 `남은 실제 호출: 4/5번`부터 `0/5번`까지 줄고, 여섯 번째에 `오늘 실제 호출 한도를 다 썼어요. LLM이 뽑아야 하는 값은`과 근거 행의 이유 `이유: 오늘 실제 호출 한도를 다 썼어요 (이 접속에서 쓸 수 있는 실제 호출을 다 씀)`이 나온다.
- **저장된 응답 없음.** `app.py drive --port 8610 recorded-miss`. 공지의 `30%OFF`를 `35%OFF`로 고쳐 검수하면 `확인 불가 1`과 `저장된 응답이 없음`이 나온다.
- **문구 길이.** `app.py drive --port 8610 length-guard`. 공지를 2,001자로 늘려 검수하면 `공지 문구가 2,001자예요. 2,000자를 넘는 문구는 검수하지 않아요.`가 나오고, 줄여서 다시 검수하면 `차단 · 치명적 1 · 경고 0 · 확인 불가 0`이다.
- **묶음 호출 상한 값 오류.** `app.py drive --port 8612 bad-bundle-limit`. 첫 샘플을 검수하면 `묶음 하나의 호출 상한 값이 잘못돼서 검수하지 않았어요.`와 `(LLM_BUNDLE_CALLS는 0보다 큰 수다 (지금: 0))`가 나오고, 리포트 칸에는 `샘플을 고르고 검수를 누르면 여기에 리포트가 나와요`가 남는다. 증거는 `scenes/bad-bundle-limit-1-refused.txt`다. 끝나면 `app.py stop --port 8612`.
- **묶음 호출 상한에 닿음.** 상한을 낮춘 앱에서 `app.py drive --port 8612 bundle-call-limit`. LLM을 두 번 부르는 `dev-mock-n06-condition-push`(기준 출고 가능)를 검수하면 `차단 · 치명적 0 · 경고 0 · 확인 불가 1`이고, 해금 조건 근거 행의 이유가 `이유: 묶음 호출 상한에 닿아 부르지 않음 (묶음 하나에 1번까지, 이 묶음에서 1번 부름)`이다. 증거는 `scenes/bundle-call-limit-1-limit-reached.png`다.
- **증거.** `scenes/llm-failure-1-discount-unverifiable.png`의 `확인 불가` 근거 행(회색 빈 네모)과 `.txt`의 `이유:` 줄, `scenes/live-limit-2-limit-reached.png`의 노란 알림을 인용한다. 끝나면 `app.py stop --port 8611`.

## Gotchas

- `llm-failure`와 `live-limit`은 mode가 fake라 recorded 앱에서 장면 이름 없이 `drive`하면 빠진다. fake 앱에서 장면 이름 없이 `drive`하면 이 둘만 돈다. env 앱도 같은 env의 장면만 돈다.
- 남은 실제 호출은 접속마다 센다. 장면은 매번 새로 접속하므로 `live-limit` 앞에 다른 장면을 돌려도 5번에서 시작한다.
- fake 앱과 recorded 앱은 포트가 달라야 한다. 같은 포트로 launch하면 거부된다.
- `--fake timeout`과 `broken_json`은 근거 행의 이유만 다르고 판정 줄은 같다.
- `length-guard-1-refused.png`는 공지 칸이 길어서 거절 문구가 화면 아래로 밀린다. 문구는 같은 이름의 `.txt`에서 인용한다.
- 장면에서는 하루 한도(`limit-daily`)를 몰 수 없다. 실제 Groq를 부르지 않는 한 429가 오지 않는다.
- 상한 값 오류 상자는 Streamlit의 알림 상자(`stAlert`)다. 하네스가 실패로 보는 예외 상자(`stException`)가 아니라서 장면이 끝까지 돈다. 화면이 예외로 멈췄다면 `<동작> 뒤 화면에 오류 상자:`로 장면이 실패한다.
- 상한 값 오류 상자와 길이 초과 안내는 검수 버튼 아래라 1280×1200 사진에서 잘린다. 글은 `.txt`에서 인용한다.
- 기본 상한(호출 6번, 토큰, 60초)에는 샘플로 닿지 않는다. 화면에서는 `--env`로 상한을 낮춰 본다. 토큰과 시간 상한은 `tests/test_budget.py`가 본다.
- 검사 코드의 예외(`check-crash`)는 화면 길로 일으킬 수 없다. 위 시험 이름을 보고에 적고, 화면으로 확인했다고 쓰지 않는다.
