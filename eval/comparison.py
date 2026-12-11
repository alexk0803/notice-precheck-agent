"""비교표 수치 파일(eval/results/comparison.json)에 방법 한 줄을 쓴다. 화면의 비교표 탭이 이 파일을 읽는다.

    python -m eval.comparison --agent 2026-12-12-a1
    python -m eval.comparison --human 9 0 0 "중앙값 4분 10초" --note "참가자 3명, 26묶음"

LLM 붙여 넣기 두 줄은 python -m eval.paste --score가 쓴다. 파일에는 합계만 넣는다.
같은 방법·모델의 줄은 새 값으로 바꾸고, 다른 줄은 그대로 둔다.
"""

import argparse
import json
import statistics
from pathlib import Path

from app.view import COMPARISON_COLUMNS, COMPARISON_ROWS
from eval import final

REPO = Path(__file__).resolve().parent.parent
COMPARISON = REPO / "eval" / "results" / "comparison.json"
PRIVATE = REPO / "eval" / "private"
AGENT, HUMAN = COMPARISON_ROWS[3], COMPARISON_ROWS[0]


def time_cell(seconds) -> str:
    """묶음당 시간 칸. 중앙값과 가장 긴 값을 초로 적는다."""
    seconds = [float(s) for s in seconds if s is not None]
    if not seconds:
        return "미측정"
    return f"중앙값 {statistics.median(seconds):.1f}초, 가장 긴 {max(seconds):.1f}초"


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise TypeError(f"{path}에 rows 목록이 없다")
    return rows


def set_row(path, method: str, cells, *, model: str | None = None, note: str = ""):
    """방법 한 줄을 쓴다. cells는 COMPARISON_COLUMNS 순서의 글 넷이다."""
    path = Path(path)
    if method not in COMPARISON_ROWS:
        raise ValueError(f"방법은 {', '.join(COMPARISON_ROWS)} 가운데 하나다")
    cells = [str(cell) for cell in cells]
    if len(cells) != len(COMPARISON_COLUMNS):
        raise ValueError(f"칸은 {len(COMPARISON_COLUMNS)}개다")
    row = {
        "method": method,
        "model": model,
        "cells": dict(zip(COMPARISON_COLUMNS, cells, strict=True)),
        "note": note,
    }
    rows = [
        r
        for r in read_rows(path)
        if (r.get("method"), r.get("model")) != (method, model)
    ]
    rows.append(row)
    # 방법은 화면 순서로 놓고, 같은 방법 안에서는 먼저 쓴 줄이 앞이다
    rows.sort(key=lambda r: COMPARISON_ROWS.index(r["method"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"rows": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def agent_cells(run_id: str) -> tuple[list[str], str, str]:
    """마지막 평가 한 회차의 공개 결과에서 에이전트 줄을 만든다. 시간은 비공개 점수에서 초만 읽는다."""
    run = final.read_run(run_id)
    scores = PRIVATE / run_id / "scores.json"
    seconds = []
    if scores.exists():
        seconds = [
            s.get("elapsed_seconds")
            for s in json.loads(scores.read_text(encoding="utf-8"))
        ]
    time = time_cell(seconds)
    if time == "미측정" and run.longest is not None:
        time = f"가장 긴 {run.longest:.1f}초"
    cells = [str(value) for value in run.values[:3]] + [time]
    return cells, run.model, f"마지막 평가 {run_id}, 고정 커밋 {run.commit}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--agent",
        metavar="RUN_ID",
        help="마지막 평가 회차의 공개 결과로 에이전트 줄을 쓴다",
    )
    action.add_argument(
        "--human",
        nargs=len(COMPARISON_COLUMNS),
        metavar="칸",
        help="사람 줄. " + ", ".join(COMPARISON_COLUMNS) + " 순서",
    )
    parser.add_argument("--note", default="", help="표 아래에 적을 메모")
    parser.add_argument(
        "--file", type=Path, default=COMPARISON, help="비교표 수치 파일"
    )
    args = parser.parse_args(argv)
    if args.agent:
        if not final.RUN_ID.fullmatch(args.agent):
            parser.error("--agent에는 안전한 실행 이름을 준다")
        cells, model, note = agent_cells(args.agent)
        set_row(args.file, AGENT, cells, model=model, note=args.note or note)
        method = AGENT
    else:
        set_row(args.file, HUMAN, args.human, note=args.note)
        method = HUMAN
    print(f"비교표 파일에 '{method}' 줄을 썼다: {args.file}")


if __name__ == "__main__":
    main()
