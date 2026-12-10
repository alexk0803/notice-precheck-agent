---
name: verify-precheck
description: 출고 전 검수 화면(Streamlit 접수·리포트)과 에이전트 CLI를 실제로 띄워 사용자처럼 몰고 증거(캡처, 화면 글자, 리포트 JSON)를 남긴다. app/, agent/, goldset/dev/를 고친 뒤 실제로 되는지 확인할 때, 시연 장면을 캡처할 때, 화면을 검토할 때 쓴다.
---

# 출고 전 검수 화면 검증

화면을 사람이 쓰는 길 그대로 몰아서, 기능이 된다는 **증거**를 남긴다. 명령은 모두 저장소 맨 위에서 `requirements.txt`를 깐 Python으로 돌린다. 아래 `app.py`는 `python .claude/skills/verify-precheck/scripts/app.py`를 줄인 것이다. 화면을 모는 하네스는 `tools/shoot_flow.py`이고, `app.py drive`가 대신 부른다.

- 호출 방식은 `app.py`가 정하는 `recorded`(저장된 응답)나 `fake`(가짜 실패)로 둔다. 실제 호출(`live`)은 사람이 시킬 때만 쓴다. 화면의 기본 모델은 Groq(`openai/gpt-oss-120b`)라 호출마다 Groq 무료 한도가 들고, `LLM_PROVIDER=claude`(데모 백업)면 대회 계정의 Claude 사용 한도가 든다. CLI(`app.py cli`)의 기본은 평가 모델인 Sonnet이다.
- 이 스킬로 띄운 앱만 몬다. 사람이 띄워 둔 앱은 그대로 둔다.
- 샘플은 `goldset/dev/`의 개발용 묶음이다. 가린 묶음(`goldset/holdout/`)은 화면에도 넣지 않는다.

## 1. 띄우기

```
app.py launch --port 8610
```

빈 포트면 아무 번호나 된다. 끝은 `준비됨: <주소>` 줄이다. launch는 서버가 응답한 뒤 첫 화면 장면(`first-screen`)을 돌린다. 제목, 첫 샘플, 호출 방식 표시("저장된 응답")까지 보이면 그때 이 줄을 낸다. 실패하면 앱을 끄고 이유와 `server.log`가 든 증거 폴더를 알려 준다.

- 호출 실패 화면을 볼 때는 `--mode fake`로 띄운다. 실패 종류는 `--fake error|timeout|broken_json`이고, 기본은 `error`(가짜 HTTP 503)다.
- 포트를 다르게 주면 둘을 함께 띄울 수 있다. 예: recorded는 8610, fake는 8611. 화면 없는 Chrome은 앱 포트+1000을 쓴다.
- 주소에는 실행 id가 든 경로(`/verify-<실행 id>`)가 붙는다. 그 경로로 응답하는 앱은 이 실행이 띄운 것뿐이다.

## 2. 점검

```
app.py doctor --port 8610
```

읽기만 한다. 끝은 `ok: 몰아도 된다`다. 무엇이든 이상해 보이면 doctor부터 돌린다. `문제:` 줄이 나오면 `app.py stop` 후 다시 `launch`한다.

- **코드나 묶음이 바뀌었다**: 앱은 띄울 때의 `agent/`, `app/`, `goldset/dev/`를 들고 있다. 파일 감시를 꺼 두었다.
- **응답하지 않는다**: 앱이 꺼졌거나 다른 프로그램이 포트를 차지했다.

## 3. 몰기

```
app.py drive --port 8610 ko-winter-sale ja-discount
```

장면은 `tools/scenes/<이름>.json`이다. 이름이 없으면 recorded 장면을 모두 돌린다. 끝은 `장면 N개 중 실패 0개`와 종료 코드 0이다.

고친 기능을 [기능 지도](features/README.md)에서 찾고, 그 기능 파일에 적힌 장면을 **모두** 돌린다. 장면이 실패하면 남은 장면을 계속 돌리고, `<장면>-error.png`와 `.txt`에 멈춘 때의 화면을 남긴다.

동작 하나가 끝날 때마다 화면에 Streamlit 오류 상자(`stException`)가 있는지 본다. 있으면 기다리던 글자가 다 나왔어도 그 장면은 실패다(`<동작> 뒤 화면에 오류 상자: <첫 줄>`). Streamlit은 예외가 난 자리에 오류 상자를 그리고 그 앞까지 그린 화면을 남기므로, `expect`만으로는 이 실패를 못 잡는다(12/10).

**장면 파일.** `{"about": 설명, "mode": "recorded" 또는 "fake", "steps": [[동작, 인자...], ...]}`. mode는 그 장면이 도는 앱의 호출 방식이다. 동작은 아래 열 가지다.

| 동작 | 인자 | 하는 일 |
| --- | --- | --- |
| `pick` | 묶음 id | 샘플 고르기 |
| `check` | | 검수를 누르고 앱이 다시 그려질 때까지 기다리기 |
| `set_discount` | 아이템 이름, 할인율 | 설정의 할인율 칸 바꾸기 |
| `set_price` | 아이템 이름, 판매가 | 설정의 `<아이템> 판매가` 칸 바꾸기 |
| `set_replica` | 아이템 이름, `true`·`false` | 설정의 `<아이템> 레플리카 허용` 상자를 그 값이 되게 누르기 |
| `edit_notice` | 바꿀 글, 새 글 | 공지 칸의 글 바꾸기 |
| `fill` | 이름표, 글 | 한 줄 입력 칸(`기각 사유`, `해제 사유`, `담당자`)에 글을 넣고 Enter로 넘기기 |
| `click_text` | 글자 | 그 글자가 든 버튼, 접힌 칸, 탭 누르기 |
| `expect` | 글자 | 화면 글자나 입력 칸 값에 나올 때까지 기다리기. 30초 안에 안 나오면 장면 실패 |
| `shoot` | 이름 | 사진(`.png`)과 화면 글자(`.txt`) 남기기 |

동작마다 결과를 `expect`로 못 박는다. 판정 줄(`차단 · 치명적 1 · 경고 0 · 확인 불가 0`, `차단 → 출고 가능`)과 이유 문장(`공지는 30%, 설정은 10%`)을 그대로 쓴다. 새 장면은 `tools/scenes/`에 더하고, 기능 지도의 해당 기능 파일에 적는다. `tests/test_scenes.py`가 모르는 동작을 잡는다.

## 4. 증거

증거는 `.verify/evidence/<실행 id>/`에 모인다. git은 이 폴더를 무시한다.

- `server.log`
- `launch/first-screen-1-first.png`, `.txt`
- `scenes/<장면>-<이름>.png`, `.txt`. 화면 글자 뒤에 `--- 입력 칸 ---` 아래로 고른 샘플, 문구, 설정 값(체크 상자는 `true`·`false`)이 붙는다.

CLI 증거는 `app.py cli <묶음 파일> [--mode fake]`가 `.verify/evidence/cli-<시각>/`에 남긴다. `<묶음>.json`은 리포트이고, `<묶음>.log`는 명령, 종료 코드, stderr다. 화면에는 판정마다 `status@stage`와 이유가 찍힌다.

**증거 기준**

- 사람이 하는 길(샘플 고르기 → 고치기 → 검수 버튼)로 몬다. `tests/test_app.py`의 AppTest는 빠른 시험일 뿐 증거가 아니다.
- 동작 전과 후를 모두 찍는다. 예: 고치기 전 차단, 고친 뒤 `차단 → 출고 가능`.
- 사진은 Read로 직접 본다. 보고에는 `.txt`의 판정 줄과 이유를 인용한다.
- 저장된 응답이 없을 때 recorded 모드가 실제 호출로 넘어가지 않는다는 것은 이름만 믿지 않는다. `recorded-miss` 장면으로 관측한다. 결과는 확인 불가에 이유 `저장된 응답이 없음`이다.
- 보고에는 기능 id, 돌린 장면, 증거 경로, 실패와 못 돌린 장면을 적는다.

## 5. 정리

```
app.py stop --port 8610
```

띄운 포트마다 한다. 실패한 반복 뒤에도 한다. 끝은 `껐다. 증거는 남겼다: <폴더>`다. stop은 상태 파일(`.verify/run/<포트>.json`)에 적힌 프로세스와 그 자식만 끄고, 증거 폴더는 그대로 둔다. 화면 없는 Chrome은 `shoot_flow.py`가 장면을 마칠 때 스스로 끄고 임시 프로필도 지운다.
