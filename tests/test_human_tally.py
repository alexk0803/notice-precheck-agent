"""사람 비교 집계가 네 수를 맞게 내고, 가린 카드의 답을 어디에도 내지 않는지 확인한다.

가린 묶음 대신 tmp 폴더에 가짜 manifest와 답 파일을 만든다. 에이전트 판단은 주입한다.
"""

import csv
import io
import json
import sys
import unicodedata

import pytest

from agent.report import Finding, LlmUsage, Report, Side, verdict_of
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
# 참가자가 카드에서 본 자리와 글. 적은 줄은 값이 그 자리에 있을 때만 싣는다
PLACES_A = (
    ("공지2", "할인 30%"),
    ("s3", "할인율(%) 40"),
    ("공지5", "20%"),
    ("s7", "30"),
)
AGENT = {
    "repro-a": tally.AgentView(
        "어긋남", ("discount_pct:critical A",), ("A쌍",), PLACES_A
    ),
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
    """항목 이름 -> [합계, 재현, 정상, 확인 불가] 또는 [합계, 재현, 가린 묶음]."""
    cells = {}
    for line in markdown.splitlines():
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) in (4, 5) and parts[1].isdigit():
            cells[parts[0]] = [int(p) for p in parts[1:]]
    return cells


def test_four_numbers_and_split_when_packs_1_and_2_are_seen_twice(folder):
    result = table(tally.tally(folder, judge=judge))

    # 정상과 확인 불가는 가린 묶음 한 칸으로 합친다. 확인 불가는 벌마다 많아야 한 장이다
    assert result["완료(참가자·카드)"] == [10, 5, 5]
    assert result["중도 포기·누락(참가자·카드)"] == [2, 0, 2]
    # 1-01, 2-01(재현), 1-02(정상)를 두 사람이 완료했다
    assert result["둘 이상이 완료한 묶음"] == [3, 2, 1]
    # 1-01은 문제 없음·어긋남, 1-02는 문제 없음·확인 불가로 갈렸다. 2-01은 둘 다 어긋남이다
    assert result["사람끼리 판단이 갈린 묶음"] == [2, 1, 1]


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
    tally.main([str(folder)])
    assert_no_hidden(capsys.readouterr().out)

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
    # 적은 줄을 거를 카드의 자리. render.card와 같은 번호다
    places = dict(view.places)
    assert "30%" in places["공지2"] and places["s3"].endswith("40")


# ---- 검토에서 찾은 문제 ----


def make_folder(tmp_path, answers, name="case"):
    folder = tmp_path / name
    (folder / "answers").mkdir(parents=True)
    manifest = {
        label: {"bundle_id": bundle_id, "kind": kind, "digest": "ab" * 32}
        for label, (bundle_id, kind) in MANIFEST.items()
    }
    (folder / "private-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    for who, rows in answers.items():
        write_csv(folder / "answers" / f"{who}.csv", rows)
    return folder


def hidden_line(card):
    """가린 카드에 적으려다 재현 카드 번호를 잘못 적은 줄."""
    return row(card, "", "", "", (f"공지 4줄 {MARK}", f"{MARK}-v", "S2", f"{MARK}-o"))


def run_main(folder, tmp_path, capsys, monkeypatch, agents=None):
    agents = agents or AGENT
    monkeypatch.setattr(tally, "replay", lambda bundle_id: agents[bundle_id])
    out = tmp_path / f"{folder.name}.md"
    tally.main([str(folder), "--out", str(out)])
    printed = capsys.readouterr().out
    assert out.read_text(encoding="utf-8") == printed
    return printed


@pytest.mark.parametrize(
    "rows",
    [
        # 가린 카드 줄 사이에 재현 카드 번호를 잘못 적은 줄
        [
            row("1-01", "문제 없음"),
            hidden("1-02", "어긋남"),
            hidden_line("1-01"),
            hidden("1-02", "어긋남"),
            hidden("1-03", "확인 불가"),
        ],
        # 1-01 줄을 통째로 복사해 가린 카드 아래 붙이고 값만 고쳤다. 시각과 판단도 따라왔다.
        # 같은 번호가 떨어져 두 번 나오면 어느 쪽이 그 카드 줄인지 알 수 없어 둘 다 뺀다
        [
            row("1-01", "어긋남", lines=("공지 2줄", "30%", "S3", "40")),
            hidden("1-02", "어긋남"),
            row(
                "1-01",
                "어긋남",
                lines=(f"공지 2줄 {MARK}", f"{MARK}-v3", "I1", "x"),
            ),
            hidden("1-03", "확인 불가"),
        ],
    ],
    ids=["sandwiched", "copied-after"],
)
def test_hidden_line_under_a_repro_card_number_is_not_shown(
    rows, tmp_path, capsys, monkeypatch
):
    answers = {"p1": rows, "p4": [row("1-01", "문제 없음")]}
    agents = {**AGENT, "repro-a": tally.AgentView("확인 불가", (), ())}
    printed = run_main(
        make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch, agents
    )

    assert_no_hidden(printed)
    assert "- 카드: 1-01" in printed
    # 뺀 줄의 수는 가린 카드에서 찾은 어긋남 수일 수 있어 적지 않는다
    assert f"참가자 1: {rows[0][3]} (적은 줄 일부 뺌)" in printed
    # 끼였거나 떨어진 덩어리도 완료와 누락은 그 카드 번호의 줄로 센다
    result = table(printed)
    assert result["완료(참가자·카드)"] == [4, 2, 2]
    # p4는 1-01만 했다
    assert result["중도 포기·누락(참가자·카드)"] == [2, 0, 2]


def test_lines_of_a_card_judged_no_problem_are_not_shown(tmp_path, capsys, monkeypatch):
    answers = {"p1": [row("1-01", "문제 없음", lines=(f"공지 {MARK}", "a", "S1", "b"))]}
    printed = run_main(make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch)

    assert "참가자 1: 문제 없음 (적은 줄 일부 뺌)" in printed
    assert MARK not in printed


def finding(status, check="discount_pct"):
    sides = (Side("notice[A].discount_pct", 30, None),) * 2
    return Finding(check, status, sides, "이유", "code", "compare")


def report(*statuses):
    findings = tuple(finding(s) for s in statuses)
    usage = LlmUsage("recorded", "-", 0, 0)
    return Report("b", verdict_of(findings), findings, 0, usage)


@pytest.mark.parametrize(
    ("statuses", "judgment"),
    [
        ((), "문제 없음"),
        (("match",), "문제 없음"),
        # 경고만 있어도 출고 가능 판정이지만, 사람 안내의 어긋남에는 심각도가 없다
        (("warning",), "어긋남"),
        (("match", "warning"), "어긋남"),
        (("unverifiable",), "확인 불가"),
        (("unverifiable", "match"), "확인 불가"),
        (("unverifiable", "warning"), "어긋남"),
        (("critical", "unverifiable"), "어긋남"),
    ],
)
def test_agent_judgment_follows_findings_not_verdict(statuses, judgment):
    assert tally.agent_judgment(report(*statuses)) == judgment


def test_out_file_is_written_and_printed_on_a_cp949_stdout(
    folder, tmp_path, monkeypatch
):
    agents = {
        **AGENT,
        "repro-a": tally.AgentView("어긋남", ("ブラックフライデー",), ()),
    }
    monkeypatch.setattr(tally, "replay", lambda bundle_id: agents[bundle_id])
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp949"))
    out = tmp_path / "cp949.md"

    tally.main([str(folder), "--out", str(out)])
    sys.stdout.flush()

    assert "ブラックフライデー" in out.read_text(encoding="utf-8")
    assert "ブラックフライデー" in raw.getvalue().decode("utf-8")


def test_unwritable_out_path_gives_a_short_message(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(tally, "replay", judge)
    out = tmp_path / "is-a-folder"
    out.mkdir()
    with pytest.raises(SystemExit, match="--out 파일을 쓰지 못했다"):
        tally.main([str(folder), "--out", str(out)])


def test_representative_prefers_a_missed_case_on_a_later_card(
    tmp_path, capsys, monkeypatch
):
    answers = {
        "p1": [row("1-01", "어긋남")],
        "p3": [row("3-01", "문제 없음")],
    }
    agents = {**AGENT, "repro-a": tally.AgentView("문제 없음", (), ())}
    agents["repro-c"] = tally.AgentView("어긋남", ("price:critical C",), ())
    printed = run_main(
        make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch, agents
    )

    assert "- 카드: 3-01" in printed
    assert "에이전트가 잡은 경우 1건" in printed


def test_card_with_two_judgments_and_split_times(tmp_path, capsys, monkeypatch):
    # 시각은 줄마다 나뉘어 있어도 된다. 판단이 둘이면 처음 적은 것으로 세고,
    # 어느 쪽이 그 카드 것인지 알 수 없어 대표 1건에는 판단도 줄도 싣지 않는다
    answers = {
        "p1": [
            row("1-01", "어긋남", end=""),
            row("1-01", "문제 없음", start="", lines=("공지 2줄", "30%", "S3", "40")),
        ],
        "p4": [row("1-01", "어긋남")],
    }
    agents = {**AGENT, "repro-a": tally.AgentView("문제 없음", (), (), PLACES_A)}
    printed = run_main(
        make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch, agents
    )

    assert table(printed)["완료(참가자·카드)"] == [2, 2, 0]
    assert table(printed)["사람끼리 판단이 갈린 묶음"] == [0, 0, 0]
    assert "갈린 경우 2건(참가자·카드)" in printed
    assert "판단이 둘 이상 적힌 카드 1장" in printed
    assert "참가자 1: 판단이 둘 이상이라 싣지 않음" in printed
    assert "참가자 4: 어긋남" not in printed  # 파일 순번이다
    assert "참가자 2: 어긋남" in printed
    assert "참가자 1: 어긋남" not in printed and "`30%`" not in printed


def test_missing_recording_or_broken_repro_is_left_out_but_counts_remain(
    folder, capsys, monkeypatch
):
    def partial(bundle_id):
        if bundle_id == "repro-a":
            raise FileNotFoundError(f"{MARK} holdout-secret-normal-1")
        if bundle_id == "repro-b":
            return tally.AgentView(None, (), ())
        return AGENT[bundle_id]

    monkeypatch.setattr(tally, "replay", partial)
    tally.main([str(folder)])
    printed = capsys.readouterr().out

    assert table(printed)["완료(참가자·카드)"] == [10, 5, 5]
    assert "저장된 응답이 없어 에이전트 판단을 못 낸 재현 묶음 1개는 뺐다" in printed
    assert "`repro-a`" in printed and "FileNotFoundError" in printed
    # 남은 갈림은 3-01 하나다
    assert "- 카드: 3-01" in printed
    assert_no_hidden(printed)


@pytest.mark.parametrize(
    ("value", "judgment"),
    [
        (unicodedata.normalize("NFD", "어긋남"), "어긋남"),
        ("\u200b어긋남", "어긋남"),
        ("확인\u00a0불가", "확인 불가"),
        ("문제\u3000없음", "문제 없음"),
    ],
)
def test_judgment_in_nfd_or_with_format_characters_is_read(value, judgment):
    assert tally.normalize(value) == judgment


def test_unreadable_judgment_with_times_is_counted(tmp_path, capsys, monkeypatch):
    answers = {"p1": [row("1-01", "어긋남?"), row("1-02", "문제 없음")]}
    printed = run_main(make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch)

    assert "시각은 있는데 판단을 읽지 못한 카드 1장" in printed


def test_cp949_answer_file_is_read(tmp_path, capsys, monkeypatch):
    folder = make_folder(tmp_path, {})
    with (folder / "answers" / "p1.csv").open(
        "w", encoding="cp949", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(ANSWER_HEADER)
        writer.writerow(row("1-01", "어긋남"))
    printed = run_main(folder, tmp_path, capsys, monkeypatch)

    assert table(printed)["완료(참가자·카드)"] == [1, 1, 0]


def test_file_missing_a_needed_column_is_unreadable(tmp_path, capsys, monkeypatch):
    folder = make_folder(tmp_path, {"p1": [row("1-01", "어긋남")]})
    header = [name if name != "판단" else "판정" for name in ANSWER_HEADER]
    write_csv(folder / "answers" / "p2.csv", [row("2-01", "어긋남")], header=header)
    printed = run_main(folder, tmp_path, capsys, monkeypatch)

    assert "답 파일: 2개 (읽지 못함 1" in printed


def test_no_matching_answers_stops_with_a_hint(tmp_path, capsys, monkeypatch):
    folder = make_folder(tmp_path, {"p1": [row("9-99", "어긋남")]})
    (folder / "answers" / "kim").mkdir()
    monkeypatch.setattr(tally, "replay", judge)
    with pytest.raises(SystemExit, match="맞는 답을 하나도 찾지 못했다") as raised:
        tally.main([str(folder)])
    assert "세지 않은 파일·폴더 1개" in str(raised.value)
    # 팀장은 답 파일을 열 수 없으니 파일을 열어 보라고 하지 않는다
    assert "날짜" not in str(raised.value)


def test_question_files_are_counted_apart(folder, capsys, monkeypatch):
    write_csv(
        folder / "answers" / "p1-questions.csv", [["질문", MARK]], header=["질문", "답"]
    )
    monkeypatch.setattr(tally, "replay", judge)
    tally.main([str(folder)])
    printed = capsys.readouterr().out

    assert "답 파일: 7개 (읽지 못함 1, 벌을 가릴 수 없음 1)" in printed
    assert "질문 파일 1개는 세지 않았다" in printed
    assert_no_hidden(printed)


def test_pack_is_the_most_common_card_prefix(tmp_path, capsys, monkeypatch):
    # 3-02 대신 2-02를 적었다. 3벌 참가자로 보고 3-02는 누락이다
    answers = {"p3": [row("3-01", "어긋남"), row("3-01", ""), row("2-02", "문제 없음")]}
    printed = run_main(make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch)

    result = table(printed)
    assert result["완료(참가자·카드)"] == [1, 1, 0]
    assert result["중도 포기·누락(참가자·카드)"] == [1, 0, 1]
    assert "벌별 답 파일: 3벌 1" in printed


def test_line_breaks_and_backticks_in_values_do_not_break_markdown(
    tmp_path, capsys, monkeypatch
):
    answers = {
        "p4": [
            row("1-01", "어긋남", lines=("공지 1줄", "30%\n- 카드: 9-99", "S3", "4`0"))
        ]
    }
    places = (("공지1", "30%\n- 카드: 9-99"), ("s3", "4`0"))
    agents = {**AGENT, "repro-a": tally.AgentView("문제 없음", (), (), places)}
    printed = run_main(
        make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch, agents
    )

    assert not any(line.startswith("- 카드: 9-99") for line in printed.splitlines())
    assert "`30% / - 카드: 9-99`" in printed and "`4'0`" in printed
    assert "\n- 카드: 1-01" in printed


def test_count_rows_merge_hidden_kinds(tmp_path, capsys, monkeypatch):
    # 1-03(확인 불가)만 건너뛰었다. 확인 불가는 벌마다 많아야 한 장이라 종류 칸이 카드를 가리킨다
    answers = {"p1": [row("1-01", "어긋남"), hidden("1-02", "문제 없음"), row("1-03")]}
    printed = run_main(make_folder(tmp_path, answers), tmp_path, capsys, monkeypatch)

    assert "| 항목 | 합계 | 재현 | 가린 묶음(정상·확인 불가) |" in printed
    assert "| 확인 불가 |" not in printed and "| 정상 |" not in printed
    assert table(printed)["중도 포기·누락(참가자·카드)"] == [1, 0, 1]


# ---- 두 번째 검토에서 찾은 문제 ----

REAL = row("1-01", "어긋남", lines=("공지 2줄", "30%", "S3", "40"))


def glued(judgment="", times=False):
    """가린 카드에 적으려던 줄인데 카드 칸에 재현 카드 번호(1-01)가 들어갔다."""
    start, end = (HIDDEN_TIME, HIDDEN_TIME) if times else ("", "")
    lines = (f"공지 4줄 {MARK}", f"{MARK}-v2", "S2", f"{MARK}-o2")
    return row("1-01", judgment, start, end, lines)


@pytest.mark.parametrize(
    "rows",
    [
        # 재현 카드 줄을 통째로 복사해 바로 아래 붙이고 값만 고쳤다
        [
            REAL,
            glued("어긋남", times=True),
            hidden("1-02", "어긋남"),
            hidden("1-03", "확인 불가"),
        ],
        # 줄을 더했는데 카드 칸이 바로 위 번호로 채워졌다
        [REAL, glued(), hidden("1-02", "어긋남"), hidden("1-03", "확인 불가")],
        # 재현 카드 위에 줄을 끼워 넣고 카드 칸을 아래 줄에서 복사했다
        [glued(), REAL, hidden("1-02", "어긋남"), hidden("1-03", "확인 불가")],
    ],
    ids=["copied-glued", "fill-down", "inserted-above"],
)
def test_glued_hidden_line_is_not_shown(rows, tmp_path, capsys, monkeypatch):
    agents = {**AGENT, "repro-a": tally.AgentView("문제 없음", (), (), PLACES_A)}
    printed = run_main(
        make_folder(tmp_path, {"p1": rows}), tmp_path, capsys, monkeypatch, agents
    )

    assert_no_hidden(printed)
    assert "참가자 1: 어긋남 (적은 줄 일부 뺌)" in printed
    assert "문구 공지 2줄 `30%` ↔ 대조 S3 `40`" in printed


def test_glued_hidden_judgment_does_not_flip_the_person(tmp_path, capsys, monkeypatch):
    # 재현 카드를 문제 없음으로 넘겼는데 바로 아래 붙은 가린 줄에 어긋남이 있다
    rows = [row("1-01", "문제 없음"), glued("어긋남"), hidden("1-02", "어긋남")]
    agents = {**AGENT, "repro-a": tally.AgentView("어긋남", ("A",), (), PLACES_A)}
    printed = run_main(
        make_folder(tmp_path, {"p1": rows}), tmp_path, capsys, monkeypatch, agents
    )

    assert_no_hidden(printed)
    assert "참가자 1: 어긋남" not in printed


def test_later_run_is_not_used_when_the_first_is_tucked(tmp_path, capsys, monkeypatch):
    # 1-01의 첫 덩어리가 1-02 사이에 끼었고, 맨 아래에 1-01 번호로 가린 카드 줄을 붙였다
    rows = [
        hidden("1-02", "어긋남"),
        row("1-01", "문제 없음"),
        hidden("1-02", ""),
        hidden("1-03", "확인 불가"),
        glued("어긋남", times=True),
    ]
    agents = {**AGENT, "repro-a": tally.AgentView("어긋남", ("A",), (), PLACES_A)}
    printed = run_main(
        make_folder(tmp_path, {"p1": rows}), tmp_path, capsys, monkeypatch, agents
    )

    assert_no_hidden(printed)
    assert "참가자 1: 어긋남" not in printed


@pytest.mark.parametrize(
    "rows",
    [
        # 1-02 추가 줄이 한 줄 아래에 들어가 1-01이 1-02 사이에 끼었다
        [
            hidden("1-02", "어긋남"),
            REAL,
            hidden("1-02", ""),
            hidden("1-03", "확인 불가"),
        ],
        # 1-01 추가 줄을 맨 아래에 붙여 1-02·1-03이 1-01 사이에 끼었다
        [
            REAL,
            hidden("1-02", "어긋남"),
            row("1-01", "", "", ""),
            hidden("1-03", "확인 불가"),
        ],
        # Excel 행 삽입: 1-03 추가 줄을 1-02 위에 넣었다. 1-03의 첫 덩어리는 시각이 없다
        [
            REAL,
            hidden_line("1-03"),
            hidden("1-02", "어긋남"),
            hidden("1-03", "확인 불가"),
        ],
    ],
    ids=["tucked-repro", "tucked-last", "inserted-above"],
)
def test_tucked_cards_still_count_as_complete(rows, tmp_path, capsys, monkeypatch):
    printed = run_main(
        make_folder(tmp_path, {"p1": rows}), tmp_path, capsys, monkeypatch
    )

    result = table(printed)
    assert result["완료(참가자·카드)"] == [3, 1, 2]
    assert result["중도 포기·누락(참가자·카드)"] == [0, 0, 0]
    assert_no_hidden(printed)


def test_lines_not_on_the_card_are_not_shown(tmp_path, capsys, monkeypatch):
    # 값이 카드의 그 자리에 없거나, 위치가 카드 번호 형식이 아니면 싣지 않는다
    rows = [
        REAL,
        row("1-01", "", "", "", ("공지 9줄", "30%", "S3", "40")),
        row("1-01", "", "", "", ("공지 2줄", "1-02 카드와 같음", "S3", "40")),
        row("1-01", "", "", "", (f"{MARK} 2줄", "30%", "S3", "40")),
    ]
    agents = {**AGENT, "repro-a": tally.AgentView("문제 없음", (), (), PLACES_A)}
    printed = run_main(
        make_folder(tmp_path, {"p1": rows}), tmp_path, capsys, monkeypatch, agents
    )

    assert_no_hidden(printed)
    assert "공지 9줄" not in printed
    assert printed.count("    - 문구") == 1
    assert "참가자 1: 어긋남 (적은 줄 일부 뺌)" in printed


EXCEL_ROWS = [
    "카드,시작 시각,끝난 시각,판단,문구 쪽,문구 값,대조 쪽,대조 값,메모",
    "01월 01일,10:04:12,10:06:40,어긋남,,30%,,,",
    "01월 02일,10:06:55,10:08:30,문제 없음,,,,,",
    "01월 03일,,,,,,,,",
]


@pytest.mark.parametrize("encoding", ["cp949", "utf-8-sig"])
def test_excel_saved_card_numbers_are_read_back(
    encoding, tmp_path, capsys, monkeypatch
):
    # 한국어 Excel로 열고 저장하면 1-01이 01월 01일이 된다
    folder = make_folder(tmp_path, {"p4": [row("1-01", "어긋남")]})
    data = "\r\n".join(EXCEL_ROWS) + "\r\n"
    (folder / "answers" / "p1.csv").write_bytes(data.encode(encoding))
    agents = {**AGENT, "repro-a": tally.AgentView("문제 없음", (), (), PLACES_A)}
    printed = run_main(folder, tmp_path, capsys, monkeypatch, agents)

    result = table(printed)
    assert result["완료(참가자·카드)"] == [3, 2, 1]
    assert result["중도 포기·누락(참가자·카드)"] == [3, 0, 3]
    assert "벌을 가릴 수 없음 0" in printed
    assert "벌별 답 파일: 1벌 2" in printed
    # 위치를 비워 둔 줄은 값이 카드 어딘가에 있으면 싣는다
    assert "문구  `30%` ↔ 대조  ``" in printed


@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("1-03", "1-03"),
        (" 1-3 ", "1-03"),
        ("01월 03일", "1-03"),
        ("1월 3일", "1-03"),
        ("2026-01-03", "1-03"),
        ("2026/1/3", "1-03"),
        ("1/3/2026", "1-03"),
        ("3-Jan", "1-03"),
        ("Jan-03", "1-03"),
        ("02월 01일", "2-01"),
        ("13월 01일", None),
        ("01월 09일", None),
        ("1-03 카드", None),
    ],
)
def test_card_label_reads_excel_dates(raw, label):
    assert tally.card_label(raw, MANIFEST.keys()) == label


def test_files_that_are_not_counted_are_reported(tmp_path, capsys, monkeypatch):
    folder = make_folder(tmp_path, {"p1": [row("1-01", "어긋남")]})
    (folder / "answers" / "p2.xlsx").write_bytes(b"PK")
    (folder / "answers" / "p3").mkdir()
    (folder / "answers" / "p3" / "answers.csv").write_text("x", encoding="utf-8")
    printed = run_main(folder, tmp_path, capsys, monkeypatch)

    assert "세지 않은 파일·폴더 2개" in printed


@pytest.mark.parametrize(
    "prefix", ["\ufeff\ufeff", "\r\n", ",,,,,,,,\r\n"], ids=["bom2", "blank", "commas"]
)
def test_header_after_blank_lines_or_double_bom_is_read(
    prefix, tmp_path, capsys, monkeypatch
):
    folder = make_folder(tmp_path, {})
    text = prefix + ",".join(ANSWER_HEADER) + "\r\n" + ",".join(row("1-01", "어긋남"))
    (folder / "answers" / "p1.csv").write_text(text, encoding="utf-8")
    printed = run_main(folder, tmp_path, capsys, monkeypatch)

    assert table(printed)["완료(참가자·카드)"] == [1, 1, 0]
