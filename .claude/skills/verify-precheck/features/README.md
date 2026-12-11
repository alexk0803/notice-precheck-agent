# 출고 전 검수 검증 지도

출고 전 검수 화면과 CLI의 사용자 기능을 확인하는 원본이다. 화면을 몰기 전에 이 색인을 읽고, 고친 기능의 파일을 방법으로 쓴다. 명령의 `app.py`는 `python .claude/skills/verify-precheck/scripts/app.py`다.

## 기본 전제

- recorded 앱은 `app.py launch --port 8610`으로 띄우고, `app.py doctor --port 8610`이 `ok`를 낸다.
- 호출 실패를 보는 기능은 fake 앱을 따로 띄운다: `app.py launch --port 8611 --mode fake`.
- 장면 파일에 `env`가 있는 장면(`bad-bundle-limit`, `bundle-call-limit`, `comparison-filled`, `comparison-broken`)은 그 값을 `--env`로 준 앱을 따로 띄운다: `app.py launch --port 8612 --env 이름=값`. 한 번에 한 env 앱만 띄운다.
- 샘플은 `goldset/dev/`의 개발용 묶음(12/11 main 기준 47개, 화면의 `샘플 묶음` 옆 수와 같다)이고, 저장된 응답은 `goldset/dev/responses/`에 있다.
- 첫 샘플은 `dev-ko-winter-sale`(한국어 겨울 세일)이다.
- 고친 문구와 설정 값, 화면의 `처리 기록` 표는 그 접속 안에서만 살고, 새로 접속하면 처음으로 돌아간다.
- 앱이 저장하는 것은 검수 기록 하나다. 검수, 처리, 차단 해제마다 `REVIEW_LOG_DIR/<KST 날짜>.jsonl`에 한 줄을 덧붙인다. `app.py launch`는 이 폴더를 그 실행의 증거 폴더 안 `review-log/`로 정한다. 그래서 장면의 부수 효과가 증거로 남고 저장소 맨 위 `review-log/`는 그대로다.

## 모는 법

- 장면은 매번 새로 접속한 첫 화면에서 시작한다.
- 화면 요소는 보이는 글자(위젯 이름표, 버튼 글자, 판정 줄)로 찾는다. 좌표나 순서로 찾지 않는다.
- 명령과 따옴표 안 글자는 그대로 쓴다. 아이템 이름은 묶음에 적힌 원문(일본어 포함)이다.

## 증거와 못 돌린 것 보고

- 동작 전과 후를 함께 남긴다. 마지막 화면만으로는 증거가 아니다.
- 화면 증거는 사진(`.png`)과 화면 글자(`.txt`)다. 둘 다 장면 이름과 단계 이름을 파일 이름에 갖는다.
- CLI 증거는 명령, 종료 코드, stdout(리포트 JSON), stderr다.
- 돌리지 못한 입구는 시도한 명령과 채우지 못한 전제를 적는다. 다른 입구로 대신 확인한 것을 그 입구를 확인했다고 쓰지 않는다.

## 기능 파일 형식

기능 파일은 H1 제목과, 사용자에게 보이는 동작을 한 문단으로 쓴 설명으로 시작한다. 이어서 H2 네 개가 이 순서로 온다.

1. `Sub-features`: 짧은 id마다 동작 한 줄.
2. `How to get to it (user POV)`: 사용자가 그 기능에 닿는 입구 전부.
3. `Driving it with app.py`: `Preconditions:`로 시작하고, 사용자 동작마다 명령과 보이는 결과를 짝지어 적는다.
4. `Gotchas`: 검증을 헛돌게 하거나 틀리게 만드는 함정.

구현 세부는 적지 않는다. 사용자 길, 화면 글자, 필요한 상태, 명령, 보이는 증거만 적는다.

## 기능

- [접수](./intake.md): 첫 화면, 검사 범위 줄(열네 검사), 샘플 목록과 기준 답안 표시, 근거 보기(문구와 설정 칸), 일본어 번역, 설정 칸(할인율, 판매가, 레플리카 허용, 기간, 해금 조건, 미션 태그), 접힌 아이템 정보, 샘플을 바꾸면 리포트 비우기. 장면 `first-screen`, `first-scope`, `sample-switch`, `intake-item-info`.
- [검수와 리포트](./report.md): 검수 봇 대화(대화 머리의 행사 이름과 상태, 접수 줄, 검수 봇 줄, 봇의 말, 접어 둔 지난 검수), 판정 줄, 검수 비용 줄, 기준 답안 줄, 문구 인용(어긋난 값의 표시와 행 번호), 근거 행의 번호와 두 쪽 값과 출처와 인용(원본 위치)과 이유와 고칠 곳, 접어 둔 일치, PUSH 시각·일정·발송 인원 근거 행, 경고 행(레시피 번호, 레어도, 이름, 이전 공지), 코드가 대조하지 못한 확인 불가 행. 장면 `chat-history`, `check-report`, `ja-weekday`, `ja-weekday-until`, `ja-price`, `ja-replica`, `ja-period`, `r08-vip`, `name-typo`, `r10-push-time`, `r12-schedule`, `r13-audience`, `push-schedule-audience-ok`, `recipe-rarity-warning`, `name-previous-warning`, `unverifiable-samples`.
- [고친 뒤 다시 검수](./fix-recheck.md): 설정(할인율, 판매가, 레플리카 허용, 기간, 해금 조건, 미션 태그)이나 문구를 고치고 다시 검수하면 판정이 바뀐다. 장면 `ko-winter-sale`, `ja-discount`, `ja-price`, `ja-replica`, `ja-unlock`, `ja-tag`.
- [호출 실패와 상한](./llm-failure.md): LLM 호출이 실패하거나, 저장된 응답이 없거나, 실제 호출 상한에 닿으면 할인율이 확인 불가로 차단된다. 2,000자를 넘는 문구와 묶음 호출 상한 값이 틀린 앱은 검수하지 않는다. 묶음 하나의 호출 상한에 닿으면 남은 LLM 검사가 확인 불가가 된다. 장면 `llm-failure`, `live-limit`(fake 앱), `recorded-miss`, `length-guard`, `bad-bundle-limit`, `bundle-call-limit`(env 앱).
- [처리와 차단 해제](./handling.md): 근거 행의 처리 버튼 셋, 사유를 적은 오탐 기각(치명적 행과 경고 행)과 차단 해제, 처리 기록 표와 검수 기록 파일, 흐름 띠, 비교표 탭(미측정, 수치 파일, 읽지 못하는 파일). 장면 `demo-1-black-friday`, `demo-2-unverifiable-release`, `demo-3-comparison`, `handling-dismiss`, `recipe-rarity-warning`, `comparison-filled`, `comparison-broken`(env 앱).
- [CLI 묶음 검수](./cli.md): 묶음 파일 하나를 검수하고 판정마다 단계를 담은 리포트 JSON을 낸다.
