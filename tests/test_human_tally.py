"""사람 비교 집계가 네 수를 맞게 내고, 가린 카드의 답을 어디에도 내지 않는지 확인한다.

가린 묶음 대신 tmp 폴더에 가짜 manifest와 답 파일을 만든다. 에이전트 판단은 주입한다.
"""

import csv
import json

import pytest

from eval.human import tally
from eval.human.render import ANSWER_HEADER

MARK = "HIDDEN-MARK"
HIDDEN_TIME = "09:13:57"
MANIFEST = {
    "1-01": ("repro-a", "repro"),
    "1-02": ("holdout-secret-normal-1", "normal"),
    "1-03": ("holdout-secret-unverifiable-1", "unverifiable"),
    "2-01": ("repro-b", "repro"),
    "2-02": ("holdout-secret-normal-2", "normal"),
    "3-01": ("repro-c", "repro"),
    "3-02": ("holdout-secret-normal-3", "normal"),
}
HIDDEN_LABELS = [label for label, (_, kind) in MANIFEST.items() if kind != "repro"]
AGENT = {
    "repro-a": tally.AgentView("어긋남", ("discount_pct:critical A",), ("A쌍",)),
    "repro-b": tally.AgentView("어긋남", ("price:critical B",), ("B쌍",)),
    "repro-c": tally.AgentView("문제 없음", (), ()),
}


def row(card, judgment="", start="10:00:00", end="10:02:00", lines=("",) * 4, memo=""):
    return [card, start, end, judgment, *lines, memo]


def hidden(card, judgment, end=HIDDEN_TIME):
    """가린 카드 줄. 값, 메모, 시각에 표식을 넣는다."""
    lines = (f"공지 9줄 {MARK}", f"{MARK}-value", "S9", f"{MARK}-other")
    return row(card, judgment, HIDDEN_TIME, end, lines, f"{MARK} memo")


# 4·5번째 참가자는 1·2벌을 한 번 더 받는다
ANSWERS = {
    "p1-kim": [
        row("1-01", "문제 없음"),
        hidden("1-02", "문제 없음"),
        hidden("1-03", "확인 불가", end=""),  # 끝난 시각이 없어 완료가 아니다
    ],
    "p2-lee": [
        row("2-01", "어긋남", lines=("공지 2줄", "30%", "S3", "10")),
        row("2-02"),  # 판단 없이 비워 둠
    ],
    "p3-park": [
        row("3-01", "어긋남", lines=("PUSH 1줄", "12:00", "S5", "13:00")),
        hidden("3-02", "문제 없음"),
    ],
    "p4-choi": [
        row("1-01", "어긋남", lines=("공지 2줄", "30%", "S3", "40")),
        row("1-01", "", "", "", ("공지 5줄", "20%", "S7", "30")),
        hidden("1-02", "확인불가"),  # 띄어쓰기가 달라도 같은 판단이다
        hidden("1-03", "확인 불가"),
    ],
    "p5-jung": [
        row("2-01", "어긋남"),
        hidden("2-02", "문제 없음"),
    ],
}


def write_csv(path, rows, header=ANSWER_HEADER):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "human-1212"
    answers = folder / "answers"
    answers.mkdir(parents=True)
    manifest = {
        label: {"bundle_id": bundle_id, "kind": kind, "digest": "ab" * 32}
        for label, (bundle_id, kind) in MANIFEST.items()
    }
    (folder / "private-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    for name, rows in ANSWERS.items():
        write_csv(answers / f"{name}.csv", rows)
    # 카드 번호가 manifest에 없어 벌을 가릴 수 없는 파일
    write_csv(answers / "p6-unknown.csv", [row("9-99", "어긋남")])
    # 머리줄이 달라 읽지 못하는 파일. 가린 카드 번호와 표식이 있다
    write_csv(answers / "p7-broken.csv", [["1-02", MARK]], header=["x", "y"])
    return folder


def judge(bundle_id):
    assert bundle_id in AGENT, "가린 묶음은 에이전트로 돌리지 않는다"
    return AGENT[bundle_id]


def table(markdown):
    """항목 이름 -> [합계, 재현, 정상, 확인 불가]."""
    cells = {}
    for line in markdown.splitlines():
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) == 5 and parts[1].isdigit():
            cells[parts[0]] = [int(p) for p in parts[1:]]
    return cells


def test_four_numbers_and_split_when_packs_1_and_2_are_seen_twice(folder):
    result = table(tally.tally(folder, judge=judge))

    assert result["완료(참가자·카드)"] == [10, 5, 4, 1]
    assert result["중도 포기·누락(참가자·카드)"] == [2, 0, 1, 1]
    # 1-01, 2-01(재현), 1-02(정상)를 두 사람이 완료했다
    assert result["둘 이상이 완료한 묶음"] == [3, 2, 1, 0]
    # 1-01은 문제 없음·어긋남, 1-02는 문제 없음·확인 불가로 갈렸다. 2-01은 둘 다 어긋남이다
    assert result["사람끼리 판단이 갈린 묶음"] == [2, 1, 1, 0]


def test_representative_prefers_a_repro_card_the_person_passed(folder):
    markdown = tally.tally(folder, judge=judge)

    assert "답 파일: 7개 (읽지 못함 1, 벌을 가릴 수 없음 1)" in markdown
    assert "갈린 경우 2건(참가자·카드)" in markdown
    assert "에이전트가 잡은 경우 1건" in markdown
    case = markdown.split("## 에이전트와 사람 판단이 갈린 대표 1건", 1)[1]
    assert "- 카드: 1-01" in case
    assert "`repro-a`" in case
    assert "- 에이전트 판단: 어긋남" in case
    assert "discount_pct:critical A" in case and "A쌍" in case
    assert "참가자 1: 문제 없음" in case
    assert "참가자 4: 어긋남" in case
    assert "문구 공지 5줄 `20%` ↔ 대조 S7 `30`" in case
    # 참가자 파일 이름은 내지 않는다
    assert "kim" not in markdown and "choi" not in markdown


def assert_no_hidden(text):
    assert MARK not in text
    assert HIDDEN_TIME not in text
    for label in HIDDEN_LABELS:
        assert label not in text
    assert "holdout-secret" not in text


def test_hidden_answers_never_reach_stdout_or_out_file(
    folder, tmp_path, capsys, monkeypatch
):
    monkeypatch.setattr(tally, "replay", judge)
    out = tmp_path / "results" / "human.md"

    tally.main([str(folder), "--out", str(out)])

    printed = capsys.readouterr().out
    assert "저장된 응답(recorded)" in printed
    assert out.read_text(encoding="utf-8") == printed
    assert_no_hidden(printed)


def test_errors_do_not_carry_hidden_content(folder, capsys, monkeypatch):
    def broken(bundle_id):
        raise RuntimeError(f"{MARK} 1-02 holdout-secret-normal-1")

    monkeypatch.setattr(tally, "replay", broken)
    with pytest.raises(SystemExit) as raised:
        tally.main([str(folder)])
    assert_no_hidden(str(raised.value) + capsys.readouterr().out)

    (folder / "private-manifest.json").write_text(
        f'{{"1-02": "{MARK}', encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="private-manifest.json") as raised:
        tally.main([str(folder)])
    assert_no_hidden(str(raised.value))


def test_replay_judges_a_repro_bundle_from_recordings(monkeypatch):
    # 실제 재현 묶음을 저장된 응답으로 한 번 돌린다. 새 호출은 없다
    monkeypatch.setenv("LLM_MODE", "recorded")
    view = tally.replay("repro-2026-11-21-black-friday")

    assert view.judgment == "어긋남"
    assert len(view.expected) == 3
    assert view.found
