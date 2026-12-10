"""배포 앱이 main에 합친 코드와 샘플 묶음을 Reboot 없이 다시 읽게 한다.

Streamlit은 접속이 모두 끊기면 맨 위 스크립트를 새로 읽지만, 이미 불러온 agent·app 모듈은
그대로 쓴다. 그래서 스크립트와 모듈이 같이 바뀐 push 뒤에 새 스크립트가 옛 모듈에서 새 이름을
찾다가 ImportError가 났다(#88, #108). 샘플 목록도 st.cache_data에 남아 새 묶음이 안 보였다(#101).

이 모듈은 버리지 않는다. 마지막으로 본 파일 시각을 들고 있어야 해서다. 이 파일을 바꾼 push는
Reboot해야 반영된다.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE_DIRS = (ROOT / "agent", ROOT / "app")
SAMPLE_DIR = ROOT / "goldset" / "dev"

# 지난 실행에서 본 파일과 그 수정 시각. 처음 실행하면 비어 있다
_seen: dict[str, float] = {}


def watched_files(code_dirs=CODE_DIRS, sample_dir=SAMPLE_DIR) -> dict[str, float]:
    """agent·app의 .py와 샘플 묶음(.json)의 수정 시각. 저장된 응답은 검수할 때마다 파일에서 읽어서 뺀다."""
    paths = [p for d in code_dirs for p in d.rglob("*.py")]
    paths += sample_dir.glob("*.json")
    return {str(p): p.stat().st_mtime for p in paths}


def forget_changed(modules=sys.modules, files: dict[str, float] | None = None) -> bool:
    """지난 실행 뒤로 파일이 바뀌었거나 더해지거나 지워졌으면 agent·app 모듈을 모두 버린다.

    하나만 버리면 새 모듈과 옛 모듈이 섞이므로 모두 버린다. 바로 뒤의 import가 새로 읽는다.
    처음 실행이면 시각만 적고 아무것도 버리지 않는다. 버렸으면 참을 돌려준다.
    """
    now = watched_files() if files is None else files
    changed = bool(_seen) and now != _seen
    _seen.clear()
    _seen.update(now)
    if not changed:
        return False
    for name in [n for n, m in modules.items() if ours(m)]:
        del modules[name]
    return True


def ours(module) -> bool:
    """agent·app 아래 파일에서 불러온 모듈. 이 모듈과, 파일이 없는 이름 공간 패키지는 뺀다."""
    file = getattr(module, "__file__", None)
    if not file:
        return False
    path = Path(file).resolve()
    return path != Path(__file__).resolve() and any(
        path.is_relative_to(d) for d in CODE_DIRS
    )
