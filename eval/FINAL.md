# 마지막 평가 준비

`python -m eval.final`은 재현 13개와 가린 묶음 13개의 형식·기준 답안만 확인합니다. 실제 모델 호출은 없습니다. A는 카드 생성 전에 문구와 설정을 고정하고, A와 C는 12/12에 가린 묶음과 기준 답안을 교차 검토해 확정합니다. 마지막 평가는 그 검토 뒤에만 시작합니다.

## 시작 전 확인

1. A와 C가 가린 묶음과 기준 답안을 확정합니다.
2. B가 코드를 `main`에 합치고 고정 커밋에 `v1.0` 태그를 붙입니다.
3. B는 자기 컴퓨터에서 전용 worktree를 만들어 그 태그의 코드만 사용합니다. A가 검토한 입력을 비공개로 전달합니다. B는 묶음별 답·점수를 보지 않고 화면 합계만 확인하며, 묶음별 응답·리포트·점수는 A가 검토합니다.
4. 9/1 응모 기간 재현 사례의 공식 원문은 아직 저장소에서 확인되지 않았습니다. 원문을 확인하거나 검증된 대체 사례를 넣기 전에는 그 사례를 최종 점수에 포함하지 않습니다.

```powershell
# B의 컴퓨터에서 기존 저장소 폴더에서 실행
git fetch --tags
git worktree add --detach ..\notice-precheck-agent-v1.0 v1.0

# 새 PowerShell 창에서 실행. B의 Python 3.12 환경 경로로 지정합니다.
$python = '<B의 Python 3.12 환경>\Scripts\python.exe'
Set-Location 'C:\Projects\notice-precheck-agent-v1.0'
# A가 검토한 가린 묶음과 기준 답안을 이 worktree의 goldset\holdout에 비공개 전달한 뒤 실행합니다.
& $python -m eval.final
```

마지막 명령에 `--live`가 없는 것을 확인합니다. 출력이 재현 13, 정상 10, 확인 불가 3으로 준비됐고 `실제 API 호출 없음`이라고 표시되는지 봅니다. 오류가 나면 멈추고 A가 `eval/private/`에서 상세 오류를 확인합니다. 화면에는 가린 묶음의 이름이나 값이 나오지 않습니다.

## 세 번의 실제 평가

사전 점검이 통과한 뒤에만 B가 새 PowerShell 창에서 실행합니다. 각 회차에 고유한 이름을 쓰며, 실패한 회차를 같은 이름이나 다른 이름으로 다시 실행해 대체하지 않습니다. 호출 실패도 해당 회차 결과에 포함합니다. 실행 뒤 창을 닫아 `LLM_MODE=live`가 다른 작업에 남지 않게 합니다.

```powershell
Set-Location 'C:\Projects\notice-precheck-agent-v1.0'
$python = '<B의 Python 3.12 환경>\Scripts\python.exe'
$env:LLM_MODE = 'live'
$env:LLM_PROVIDER = 'claude'
& $python -m eval.final --live --run-id 2026-12-12-a1
```

같은 `v1.0` worktree와 같은 묶음으로 `2026-12-13-a2`, `2026-12-13-a3`을 각각 새 실행 이름으로 실행합니다. 실제 평가에는 Sonnet 호출과 사용량이 발생합니다. 화면에는 합계 네 항목만 나옵니다. 묶음별 응답·리포트·점수는 `eval/private/<run-id>/`, 공개 합계는 `eval/results/<run-id>.md`에 저장됩니다. 비공개 파일은 공유하거나 커밋하지 않습니다.

세 회차가 끝난 뒤 B는 공개 합계만 A에게 전달합니다. A는 세 결과를 검토·기록합니다. 데모 재생 응답은 회차를 섞지 않고 첫 회차 `2026-12-12-a1`의 응답만 사용합니다. 첫 회차에 응답이 없는 묶음은 다른 회차 응답으로 채우지 않습니다. 평가와 검토가 끝난 뒤 A가 승인된 첫 회차 응답을 `goldset/holdout/responses/`에 반영합니다.

## 사람 비교 카드

카드 형식, 나눠 주는 순서, 채점은 구현 계획서 3.4에 있습니다. 아래 명령은 재현 13개와 가린 묶음(정상 6~10개, 확인 불가 0~3개)을 세 벌로 나눕니다. 13·10·3이면 9·9·8장이고, 최소안 13·6·0이면 7·6·6장입니다. 출력은 새 `eval/private/` 하위 폴더에만 만들고, 폴더가 이미 있으면 예전 파일과 섞이지 않도록 멈춥니다.

```powershell
.venv/Scripts/python.exe -m eval.human.render --out eval/private/human-1212
```

- `pack-1.zip`, `pack-2.zip`, `pack-3.zip`은 참가자에게 줄 파일입니다. 안내(`00-guide.html`), 카드(`1-01.html` 등), `answers.csv`, `questions.csv`가 들어 있습니다.
- `hashes.csv`에는 벌, 카드, 확인 번호만 있습니다. 카드를 만든 직후 내용을 #13에 댓글로 올립니다.
- `private-manifest.json`은 카드와 묶음 이름의 대응입니다. A만 봅니다.

A가 ZIP 세 개를 팀장에게 보내고, 팀장은 열지 않고 참가자에게 한 벌씩 보냅니다. 연락처와 시작 시각이 정해지기 전에는 보내지 않습니다. 한 참가자에게 두 벌을 주지 않습니다. 네 번째·다섯 번째 참가자는 미완료·누락이 있는 벌부터 받고, 모두 끝났으면 첫째·둘째 벌을 복사해 줍니다.

카드를 보여 준 뒤 문구나 설정을 고치면 그 사례의 사람 비교 결과를 제외합니다. 가린 묶음을 커밋한 뒤 #13 댓글의 `hashes.csv` 내용을 파일로 저장해 아래 명령을 돌리면, 바뀌었거나 없는 카드 번호만 나옵니다. 묶음 이름은 나오지 않습니다.

```powershell
.venv/Scripts/python.exe -m eval.human.render --check hashes.csv
```

## 답변 수집과 전달

참가자는 `answers.csv`와 `questions.csv`를 A에게 보냅니다. 12/12 오전에는 `private-manifest.json`으로 재현 카드 응답만 골라 팀장에게 전달하고, 시작 전·끝난 뒤 응답도 함께 전달합니다. 가린 카드 답과 manifest·기준 답안은 마지막 평가 세 회차가 끝난 뒤 12/13 오전에 전달합니다. 사후 응답에 가린 내용을 적었으면 해당 부분을 가립니다. 참가자를 팀원이 대신하거나 참가자에게 기준 답안·manifest를 보내지 않습니다.

가린 카드 답을 더 일찍 전달하려면 `CONTRIBUTING.md` 예외를 승인하는 별도 PR과 `v1.0` 고정이 먼저 필요합니다. 기본 절차는 세 회차가 끝난 뒤 전달입니다.
