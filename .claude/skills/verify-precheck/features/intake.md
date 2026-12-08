# 접수

담당자는 왼쪽 접수 칸에서 샘플 묶음을 고르고, 문구(공지, 응모 폼, PUSH)와 설정의 할인율과 기간을 본다. 원문이 일본어면 칸 아래에 한국어 번역이 나온다. 샘플을 바꾸면 오른쪽 리포트가 비워진다.

## Sub-features

- `intake-first`: 첫 화면에 제목, `샘플 데이터`와 호출 방식 표시, 첫 샘플 `[한국어] 겨울맞이 감사 세일 (dev-ko-winter-sale)`, 비어 있는 리포트 안내가 나온다.
- `intake-pick`: `샘플 묶음`에서 고른 묶음의 문구와 설정이 접수 칸에 나온다. 목록 이름 앞에 원문 언어(`[한국어]`, `[일본어]`)가 붙는다.
- `intake-translation`: 일본어 샘플의 문구 칸 아래에 `번역:`으로 시작하는 한국어 대역이 나온다.
- `intake-reset`: 검수한 뒤 샘플을 바꾸면 리포트가 비어 있는 안내로 돌아간다.

## How to get to it (user POV)

- 앱 주소를 연다.
- 접수 칸의 `샘플 묶음` 목록에서 묶음을 고른다.

## Driving it with app.py

Preconditions:

- recorded 앱이 8610에 떠 있고 `app.py doctor --port 8610`이 `ok`다.

- **첫 화면.** 앱을 연다. `app.py drive --port 8610 first-screen`. 화면 글자에 `이벤트 공지 출고 전 검수`, 입력 칸 값에 `(dev-ko-winter-sale)`, 리포트에 `샘플을 고르고 검수를 누르면 여기에 리포트가 나와요`가 나온다.
- **샘플 바꾸기와 번역.** 한국어 샘플을 검수한 뒤 일본어 샘플로 바꾼다. `app.py drive --port 8610 sample-switch`. 바꾸기 전 `차단 · 치명적 2`, 바꾼 뒤 리포트 안내 문장, `[일본어]`, `번역:`이 나온다.
- **증거.** `scenes/sample-switch-1-ko-blocked.png`와 `scenes/sample-switch-2-ja-picked.png`를 Read로 본다. 둘째 사진의 리포트 칸이 비어 있어야 한다.

## Gotchas

- 고른 샘플 이름은 목록 칸의 값이라 화면 글자(innerText)에는 없다. `.txt`의 `--- 입력 칸 ---` 아래와 `expect`는 값까지 본다.
- 묶음 id가 앞부분만 같은 샘플이 있다(`dev-ko-winter-sale`, `dev-ko-winter-sale-fixed`). `pick`은 괄호까지 쳐서 고른다.
- 호출 방식 표시는 launch가 확인한다. `first-screen`은 어느 방식의 앱에서도 돌도록 그 표시를 보지 않는다.
