# 호출 실패

LLM 호출이 실패하면(연결 실패, 시간 초과, JSON이 아닌 응답) 할인율 검사는 출고 가능으로 넘어가지 않는다. 확인 불가 카드로 차단된다. LLM을 쓰지 않는 요일 검사는 그대로 돈다. recorded 앱에서 저장된 응답이 없는 글도 실제 호출로 넘어가지 않고 같은 확인 불가가 된다.

## Sub-features

- `failure-unverifiable`: 호출이 실패하면 판정 줄이 `차단 · 치명적 0 · 경고 0 · 확인 불가 1`이다. 카드 이유는 실패 내용이다(fake error는 `모델 호출 실패 (가짜 HTTP 503)`).
- `failure-isolated`: 같은 fake 앱에서도 요일만 보는 샘플은 `차단 · 치명적 1`로 정상 판정된다.
- `failure-recorded-miss`: recorded 앱에서 저장된 응답이 없는 공지를 검수하면 이유가 `저장된 응답이 없음`인 확인 불가가 된다.

## How to get to it (user POV)

- 호출 방식 표시가 `가짜 실패`인 앱에서 할인 샘플을 검수한다.
- recorded 앱에서 할인 공지의 글을 바꿔 검수한다.

## Driving it with app.py

Preconditions:

- fake 앱: `app.py launch --port 8611 --mode fake`가 `준비됨`을 냈다. 다른 실패는 `--fake timeout`, `--fake broken_json`이다.
- recorded 앱이 8610에 떠 있다.

- **호출 실패와 요일 분리.** `app.py drive --port 8611 llm-failure`. 다음이 차례로 나온다.
  - `가짜 실패` 표시
  - 일본어 할인 샘플: `차단 · 치명적 0 · 경고 0 · 확인 불가 1`, 판정 줄 아래 `LLM 호출 1회 · 토큰 0`(재생 표시 없음)
  - 요일 샘플: `차단 · 치명적 1 · 경고 0 · 확인 불가 0`
- **저장된 응답 없음.** `app.py drive --port 8610 recorded-miss`. 공지의 `30%OFF`를 `35%OFF`로 고쳐 검수하면 `확인 불가 1`과 `저장된 응답이 없음`이 나온다.
- **증거.** `scenes/llm-failure-1-discount-unverifiable.png`의 회색 `확인 불가` 카드와 `.txt`의 `이유:` 줄을 인용한다. 끝나면 `app.py stop --port 8611`.

## Gotchas

- `llm-failure`는 mode가 fake라 `drive`를 장면 이름 없이 돌리면 빠진다. 이름을 줘서 fake 앱에서 돌린다.
- fake 앱과 recorded 앱은 포트가 달라야 한다. 같은 포트로 launch하면 거부된다.
- `--fake timeout`과 `broken_json`은 카드 이유만 다르고 판정 줄은 같다.
