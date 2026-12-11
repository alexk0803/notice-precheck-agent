"""비교표 수치 파일. eval/comparison.py가 쓰고 화면(app/view.py의 comparison_table)이 읽는다."""

import json

import pytest

from app.view import COMPARISON_COLUMNS, COMPARISON_ROWS, comparison_table
from eval import comparison, final

UNMEASURED_NOTE = (
    "수치는 12/12 마지막 평가 1회와 사람 비교에서 채워요. 그 전에는 미측정으로 둬요."
)
# 구현 계획서 3.4·3.6의 조건 차이. 수치가 있으면 심사자가 표와 함께 읽는다
CONDITION_NOTE = (
    "LLM 붙여 넣기와 사람은 심각도를 보지 않았고, "
    "에이전트는 심각도까지 맞아야 잡은 것으로 쳤어요."
)


def test_without_file_every_cell_stays_unmeasured(tmp_path):
    rows, notes = comparison_table(tmp_path / "comparison.json")
    assert [r["방법"] for r in rows] == list(COMPARISON_ROWS)
    assert all(r[c] == "미측정" for r in rows for c in COMPARISON_COLUMNS)
    assert notes == [UNMEASURED_NOTE]
    # 줄이 없는 파일도 수치가 없으니 조건 차이를 내지 않는다
    empty = tmp_path / "empty.json"
    empty.write_text('{"rows": []}', encoding="utf-8")
    assert CONDITION_NOTE not in comparison_table(empty)[1]


def test_rows_in_file_fill_cells_in_method_order(tmp_path):
    path = tmp_path / "comparison.json"
    comparison.set_row(
        path,
        "에이전트",
        ["11", "1", "0", "가장 긴 50.0초"],
        model="claude-sonnet-5-5",
        note="마지막 평가 2026-12-12-a1",
    )
    comparison.set_row(
        path,
        "공지만 LLM에 붙여 넣기",
        ["3", "4", "1", "중앙값 9.0초, 가장 긴 20.0초"],
        model="claude-sonnet-5-5",
        note="2026-12-12",
    )
    comparison.set_row(
        path,
        "공지만 LLM에 붙여 넣기",
        ["5", "2", "0", "중앙값 15.0초, 가장 긴 31.0초"],
        model="claude-fable-5-2",
        note="2026-12-12",
    )
    # 같은 방법·모델 줄은 새 값으로 바꾼다
    comparison.set_row(
        path,
        "에이전트",
        ["12", "0", "0", "가장 긴 41.2초"],
        model="claude-sonnet-5-5",
        note="마지막 평가 2026-12-12-a1",
    )

    rows, notes = comparison_table(path)
    assert [r["방법"] for r in rows] == [
        "사람",
        "공지만 LLM에 붙여 넣기 (claude-sonnet-5-5)",
        "공지만 LLM에 붙여 넣기 (claude-fable-5-2)",
        "묶음 전체를 LLM에 붙여 넣기",
        "에이전트 (claude-sonnet-5-5)",
    ]
    assert [rows[-1][c] for c in COMPARISON_COLUMNS] == [
        "12",
        "0",
        "0",
        "가장 긴 41.2초",
    ]
    assert rows[1]["재현 13 중 잡은 수"] == "3"
    assert all(rows[0][c] == "미측정" for c in COMPARISON_COLUMNS)
    assert "에이전트 (claude-sonnet-5-5): 마지막 평가 2026-12-12-a1" in notes
    assert UNMEASURED_NOTE not in notes
    assert notes[0] == CONDITION_NOTE


def test_unreadable_file_shows_unmeasured_and_says_so(tmp_path):
    path = tmp_path / "comparison.json"
    path.write_text("{깨진 파일", encoding="utf-8")
    rows, notes = comparison_table(path)
    assert all(r[c] == "미측정" for r in rows for c in COMPARISON_COLUMNS)
    assert any("읽지 못" in note for note in notes)


def test_set_row_refuses_unknown_method_or_wrong_cell_count(tmp_path):
    path = tmp_path / "comparison.json"
    with pytest.raises(ValueError):
        comparison.set_row(path, "로봇", ["1", "2", "3", "4"])
    with pytest.raises(ValueError):
        comparison.set_row(path, "사람", ["1", "2", "3"])
    assert not path.exists()


FINAL_RESULT = """# 2026-12-12 마지막 평가 2026-12-12-a1

- 고정 커밋: `abc123`
- 모델: claude-sonnet-5-5

## 성공 기준

- 재현 사고를 기준대로 잡은 수: 12/13
- 정상 묶음을 잘못 막은 수: 0/10
- 확인 불가 묶음을 출고한 수: 1/3
- 1분 이내 검수: 26/26
- 가장 오래 걸린 검수: 41.2초
"""


def test_agent_row_comes_from_the_final_run_totals(tmp_path, monkeypatch, capsys):
    results = tmp_path / "results"
    results.mkdir()
    (results / "2026-12-12-a1.md").write_text(FINAL_RESULT, encoding="utf-8")
    private = tmp_path / "private" / "2026-12-12-a1"
    private.mkdir(parents=True)
    # 묶음별 처리 초. 비공개 파일에서 시간만 읽는다
    (private / "scores.json").write_text(
        json.dumps(
            [{"bundle_id": "secret-x", "elapsed_seconds": s} for s in (2.0, 3.0, 41.2)]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(final, "RESULTS", results)
    monkeypatch.setattr(comparison, "PRIVATE", tmp_path / "private")
    path = results / "comparison.json"

    comparison.main(["--agent", "2026-12-12-a1", "--file", str(path)])

    [row] = json.loads(path.read_text(encoding="utf-8"))["rows"]
    assert row["method"] == "에이전트"
    assert row["model"] == "claude-sonnet-5-5"
    assert row["cells"] == {
        "재현 13 중 잡은 수": "12",
        "정상 10 중 잘못 막은 수": "0",
        "확인 불가 3 중 출고 가능으로 낸 수": "1",
        "묶음당 시간": "중앙값 3.0초, 가장 긴 41.2초",
    }
    assert "2026-12-12-a1" in row["note"]
    assert "secret-x" not in capsys.readouterr().out


def test_human_row_is_written_from_the_tally(tmp_path):
    path = tmp_path / "comparison.json"
    comparison.main(
        [
            "--human",
            "9",
            "1",
            "0",
            "중앙값 4분 10초",
            "--note",
            "참가자 3명, 26묶음",
            "--file",
            str(path),
        ]
    )
    [row] = json.loads(path.read_text(encoding="utf-8"))["rows"]
    assert row["method"] == "사람"
    assert row.get("model") is None
    assert row["cells"]["묶음당 시간"] == "중앙값 4분 10초"
    assert row["note"] == "참가자 3명, 26묶음"
