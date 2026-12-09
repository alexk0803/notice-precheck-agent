# VS Code 작업공간과 노트북 커널 준비

이 문서는 **각자의 컴퓨터**에서 저장소를 클론해 개발하는 방법이다. 저장소의 `.code-workspace` 파일은 경로와 권장 확장만 공유한다. Python 가상환경 `.venv`, Jupyter 커널 등록, API 키는 각자 컴퓨터에서 준비하며 GitHub에 올리지 않는다.

## 1. 저장소와 VS Code

Python **3.12**, Git, VS Code를 설치하고 Python, Pylance, Jupyter 확장을 사용한다. OneDrive 등 동기화 폴더 밖에 저장소를 클론한다. 팀 저장소에 접근할 수 있는 GitHub 계정으로 인증해야 한다.

```bash
git clone https://github.com/alexk0803/notice-precheck-agent.git
cd notice-precheck-agent
```

VS Code에서 **파일 → 파일에서 작업 영역 열기**로 `notice-precheck-agent.code-workspace`를 연다. `code` 명령을 쓸 수 있다면 `code notice-precheck-agent.code-workspace`도 된다. 권장 확장을 설치한다.

## 2. 프로젝트 전용 Python 환경과 커널

운영체제에 맞는 **한 블록만** 저장소 루트의 터미널에서 실행한다. 모든 설치는 `.venv` 안에 이루어진다. `ipykernel`은 노트북 실행용이며 앱 배포의 `requirements.txt`는 수정하지 않는다.

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install ipykernel==6.30.1 pytest
.\.venv\Scripts\python.exe -m ipykernel install --user --name notice-precheck-agent --display-name "Python 3.12 (notice-precheck-agent)"
```

### macOS / Linux

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install ipykernel==6.30.1 pytest
.venv/bin/python -m ipykernel install --user --name notice-precheck-agent --display-name "Python 3.12 (notice-precheck-agent)"
```

Windows에서 `py -3.12`, macOS/Linux에서 `python3.12`를 찾을 수 없으면 Python 3.12를 먼저 설치한다. 가상환경을 새 폴더로 이동하거나 다시 클론했다면 커널 설치 명령을 다시 실행한다.

## 3. VS Code에서 선택하고 확인

1. 명령 팔레트에서 **Python: Select Interpreter**를 열어 이 저장소의 `.venv`를 선택한다.
2. `notebooks/00_start.ipynb`를 열고 오른쪽 위 **Select Kernel**에서 `Python 3.12 (notice-precheck-agent)`를 선택한다. 없으면 **Python Environments**에서 `.venv`를 고른다.
3. 셀을 순서대로 실행한다. 첫 셀이 보여 주는 `Python` 경로가 이 저장소의 `.venv` 안이어야 한다. 둘째 코드는 `LLM_MODE=recorded`로 샘플 검수를 실행하며 종료 코드가 `0`이어야 한다.
4. **터미널 → 작업 실행**에서 `테스트 실행 (recorded)` 또는 `앱 실행 (recorded)`을 선택할 수 있다. 앱 주소는 터미널에 표시된다.

이 저장소의 `.code-workspace`는 새 작업공간의 기본 Python 경로를 `.venv`로 제안한다. 이미 다른 인터프리터를 선택한 VS Code라면 1번에서 직접 바꾼다.

## 4. 팀 협업과 비밀값

- 작업은 `main`이 아닌 자신의 역할 브랜치에서 하고 PR로 합친다. 브랜치·이슈·리뷰 규칙은 `CONTRIBUTING.md`를 따른다.
- `.env`, `.venv`, `.streamlit/secrets.toml`은 GitHub에 올리지 않는다. 실제 모델 호출이 필요할 때만 `.env.example`을 복사해 자기 키를 채운다.
- `goldset/holdout/`은 담당자만 로컬에 보관한다. 노트북 예제나 스크린샷에 옮기지 않는다.
- 설치된 Jupyter 커널은 로컬 환경이다. `.ipynb`와 작업공간 설정은 커밋할 수 있지만 실행 출력에 키나 비공개 자료가 남았다면 **출력을 지운 뒤** 커밋한다.
- 대회 기록 훅은 별도다. 필요한 경우 대회가 제공한 본인 명령을 **저장소 루트**에서 실행한다. 이 VS Code 커널 설치에는 훅이 필요하지 않다.

### 문제가 생기면

- **커널이 안 보임:** `.venv`의 Python으로 `-m ipykernel install --user ...`을 다시 실행하고 VS Code를 다시 연다.
- **ModuleNotFoundError:** 노트북 첫 셀의 `Python` 경로와 선택한 인터프리터를 확인하고, 해당 `.venv`로 `-m pip install -r requirements.txt`를 실행한다.
- **GitHub push 거부:** 저장소 접근 권한과 현재 브랜치를 확인한다. `main`에 직접 push하지 말고 브랜치에서 PR을 연다.
