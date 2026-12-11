"""LLM 붙여 넣기 비교(eval/paste.py). 실제 claude는 부르지 않고 가짜 실행 파일로 시험한다.

가린 묶음 대신 시험 폴더에 SECRET이 든 가짜 묶음을 만들어, 화면에 그 이름과 글이 나가지 않는지 본다.
"""

import csv
import json
import os
import re
import sys
from pathlib import Path

import pytest

from agent import load_bundle
from eval import final, paste
from eval.human.tally import card_places, place_key

ROOT = Path(__file__).resolve().parent.parent
REPRO = ROOT / "goldset" / "repro"
BUILD_PLAN = ROOT / "docs" / "build-plan.md"
FINAL_MD = ROOT / "eval" / "FINAL.md"
SECRET = "SECRET-HOLDOUT"


def plan_section_3_6() -> str:
    """구현 계획서 3.6(LLM 붙여 넣기 비교)만."""
    plan = BUILD_PLAN.read_text(encoding="utf-8")
    return plan.split("### 3.6 ", 1)[1].split("\n## ", 1)[0]


# 가짜 claude. 받은 것과 넘겨받은 ANTHROPIC·CLAUDE 환경 변수 이름을 FAKE_PASTE_LOG에 한 줄씩 적는다.
# 사전 확인(자료가 FAKE_PREFLIGHT_TEXT)에는 FAKE_PREFLIGHT_REPLY를, 그 밖에는 FAKE_PASTE_REPLY를 답으로 낸다.
# 문구에 FAIL-ME가 있거나 FAKE_PASTE_FAIL=all이면 실패로 끝난다
FAKE_CLI = r"""
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
question = Path(args[args.index("--system-prompt-file") + 1])
stdin = sys.stdin.buffer.read().decode("utf-8")
seen = {
    "args": args,
    "question": question.read_text(encoding="utf-8"),
    "stdin": stdin,
    "cwd_files": sorted(os.listdir(os.getcwd())),
    "cwd": str(Path(os.getcwd()).resolve()),
    "question_folder": str(question.parent.resolve()),
    "env_keys": sorted(k for k in os.environ if k.startswith(("ANTHROPIC", "CLAUDE"))),
}
with open(os.environ["FAKE_PASTE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(seen, ensure_ascii=False) + "\n")
failed = "FAIL-ME" in stdin or os.environ.get("FAKE_PASTE_FAIL") == "all"
model = args[args.index("--model") + 1]
if stdin == os.environ.get("FAKE_PREFLIGHT_TEXT"):
    answer = os.environ.get("FAKE_PREFLIGHT_REPLY", '{"status":"ok"}')
else:
    answer = os.environ.get("FAKE_PASTE_REPLY", "[]")
out = {
    "type": "result",
    "subtype": "error_during_execution" if failed else "success",
    "is_error": failed,
    "result": "" if failed else answer,
    "usage": {"input_tokens": 10, "output_tokens": 5},
    "total_cost_usd": 0.01,
    "modelUsage": {model: {}},
}
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
sys.exit(1 if failed else 0)
"""


@pytest.fixture
def fake_claude(monkeypatch, tmp_path):
    """CLAUDE_CLI를 가짜 실행 파일로 바꾼다. 부른 기록을 읽는 함수를 돌려준다."""
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    if os.name == "nt":
        cli = tmp_path / "fake_claude.cmd"
        cli.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        cli = tmp_path / "fake_claude"
        cli.write_text(f"#!{sys.executable}\n{FAKE_CLI}", encoding="utf-8")
        cli.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("CLAUDE_CLI", str(cli))
    monkeypatch.setenv("FAKE_PASTE_LOG", str(log))
    monkeypatch.setenv("FAKE_PREFLIGHT_TEXT", final.PREFLIGHT_TEXT)
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setattr(paste, "load_dotenv", lambda: None)

    def calls():
        if not log.exists():
            return []
        return [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]

    return calls


def finish_final_runs(results: Path, run_ids=paste.FINAL_RUNS):
    """마지막 평가 회차마다의 공개 결과 파일을 흉내 낸다."""
    results.mkdir(parents=True, exist_ok=True)
    for run_id in run_ids:
        (results / f"{run_id}.md").write_text(
            f"# 2026-12-12 마지막 평가 {run_id}\n\n- 모델: claude-sonnet-5-5\n\n"
            "## 성공 기준\n\n- 재현 사고를 기준대로 잡은 수: 12/13\n",
            encoding="utf-8",
        )


def repro_entry(bundle_id):
    path = REPRO / f"{bundle_id}.json"
    answer_path = REPRO / f"{bundle_id}.expected.json"
    answer = json.loads(answer_path.read_text(encoding="utf-8"))
    return ("repro", path, answer_path, load_bundle(path), answer)


def hidden_entry(tmp_path, name, notice, missing=()):
    """가린 묶음 자리에 넣는 가짜 묶음. 이름과 글에 SECRET이 들어 있다."""
    folder = tmp_path / "goldset" / "holdout"
    folder.mkdir(parents=True, exist_ok=True)
    bundle_id = f"secret-holdout-{name}"
    bundle = {
        "bundle_id": bundle_id,
        "event_name": SECRET,
        "wording": {"notice": {"ja": f"{SECRET} {notice}", "ko": "대역"}},
        "event_settings": {
            "sales": [{"target": SECRET, "sale_type": "x", "discount_pct": 5}]
        },
    }
    answer = {
        "bundle_id": bundle_id,
        "verdict": "blocked" if missing else "releasable",
        "mismatches": [],
        "missing": list(missing),
    }
    path = folder / f"{bundle_id}.json"
    answer_path = folder / f"{bundle_id}.expected.json"
    path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    answer_path.write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    return ("holdout", path, answer_path, bundle, answer)


def small_set(tmp_path):
    """재현 하나, 가린 정상 하나, 가린 확인 불가 하나."""
    return [
        repro_entry("repro-2026-11-21-black-friday"),
        hidden_entry(tmp_path, "normal", "30%OFF"),
        hidden_entry(
            tmp_path,
            "unverifiable",
            "セール",
            missing=[f"notice[{SECRET}/x].discount_pct"],
        ),
    ]


def reply(*rows):
    """answers.csv의 판단, 문구 쪽, 문구 값, 대조 쪽, 대조 값, 메모 줄을 모델 답(JSON 배열)으로 옮긴다."""
    keys = paste.ANSWER_FIELDS
    return json.dumps(
        [dict(zip(keys, (*row, *[""] * (len(keys) - len(row))))) for row in rows],
        ensure_ascii=False,
    )


# ---- 질문 문장과 붙여 넣는 자료


def test_two_questions_are_fixed_in_the_build_plan_word_for_word():
    """돌리기 전에 정한 질문 둘이 구현 계획서에 그대로 있다. 코드만 바꾸면 이 시험이 잡는다."""
    plan = BUILD_PLAN.read_text(encoding="utf-8")
    assert set(paste.QUESTIONS) == {"notice", "bundle"}
    for question in paste.QUESTIONS.values():
        assert f"```text\n{question}\n```" in plan
    # 답은 사람 카드의 answers.csv 칸과 같은 이름으로 받는다
    assert paste.ANSWER_FIELDS == (
        "판단",
        "문구 쪽",
        "문구 값",
        "대조 쪽",
        "대조 값",
        "메모",
    )
    for question in paste.QUESTIONS.values():
        assert all(f'"{field}"' in question for field in paste.ANSWER_FIELDS)
        assert all(j in question for j in ("어긋남", "확인 불가", "문제 없음"))


def test_models_are_the_agent_model_and_the_strongest_one_claude_p_can_pick():
    """더 센 모델은 CONTRIBUTING.md "평가"의 "claude -p로 고를 수 있는 가장 센 모델"이다.

    12/10 모델 비교(구현 계획서 2.1)가 이 계정의 claude -p로 부를 수 있다고 확인한 Fable 5.2다.
    12/12에는 v1.0 worktree에서 고치지 않고 돌리므로, 팀장이 붙여 넣는 명령과 문서가 코드와 같아야 한다.
    """
    assert paste.SAME_MODEL == "claude-sonnet-5-5"
    assert paste.STRONGER_MODEL == "claude-fable-5-2"
    assert paste.MODELS == (paste.SAME_MODEL, paste.STRONGER_MODEL)
    steps = FINAL_MD.read_text(encoding="utf-8")
    section = plan_section_3_6()
    for model in paste.MODELS:
        assert f"--model {model}" in steps
        assert f"`{model}`" in section
    assert "claude-opus-5-5" not in steps + section
    assert "이름이 없어" not in section


def test_time_cap_in_the_build_plan_is_the_one_the_code_uses():
    assert f"한 번의 시간 상한은 {paste.CALL_SECONDS}초다" in plan_section_3_6()


def material_places(text):
    """자료에 붙은 위치 번호를 사람 카드의 위치 키(tally.place_key)로 모은다."""
    places = set()
    for line in text.splitlines():
        doc = re.match(r"(공지|응모 폼|PUSH|이전 공지) (\d+)줄:", line)
        table = re.match(r"([SIA]\d+) ", line)
        if doc:
            places.add(place_key(f"{doc[1]} {doc[2]}줄"))
        elif table:
            places.add(place_key(table[1]))
    return places


@pytest.mark.parametrize(
    "path",
    sorted(p for p in REPRO.glob("*.json") if not p.name.endswith(".expected.json")),
    ids=lambda p: p.stem,
)
def test_bundle_material_uses_the_same_place_numbers_as_the_human_card(path):
    bundle = load_bundle(path)
    assert material_places(paste.material(bundle, "bundle")) == set(card_places(bundle))


def test_material_shows_original_lines_and_table_rows_like_the_card():
    bundle = load_bundle(REPRO / "repro-2026-11-21-black-friday.json")
    whole = paste.material(bundle, "bundle")
    assert (
        "공지 2줄: ガチャ「わんわんベーカリー」は「あなただけのセール」で30%OFF。"
        in whole.splitlines()
    )
    assert "S3 판매 1 › 할인율(%): 40" in whole.splitlines()
    # 사람 카드처럼 한국어 대역, 이벤트 이름, 출처는 넣지 않는다
    assert "멍멍" not in whole
    push = load_bundle(REPRO / "repro-2026-01-31-push-time.json")
    for mode in ("notice", "bundle"):
        text = paste.material(push, mode)
        assert push["event_name"] not in text
        assert push["source"]["title"] not in text
        assert "fabricated" not in text and "source" not in text


def test_notice_only_material_has_wording_but_no_tables_or_previous_notice():
    vip = load_bundle(REPRO / "repro-2026-02-02-vip-privilege.json")
    entry = load_bundle(REPRO / "repro-2026-09-01-entry-period.json")
    notice_only = paste.material(vip, "notice")
    assert "공지 2줄: 限定アイテムを受け取れます。" in notice_only.splitlines()
    assert "이전 공지" not in notice_only
    assert not re.search(r"^[SIA]\d", notice_only, re.MULTILINE)
    assert "이전 공지 2줄:" in paste.material(vip, "bundle")
    # 응모 폼과 PUSH도 고객에게 나가는 문구라 공지만 쪽에 넣는다
    assert "응모 폼 2줄: 応募期間：9/11～9/15" in paste.material(entry, "notice")
    assert "S1 " not in paste.material(entry, "notice")


def test_empty_table_is_shown_as_empty_like_the_card():
    rarity = load_bundle(REPRO / "repro-2025-12-01-rarity.json")
    assert "## 설정\n값이 없어요." in paste.material(rarity, "bundle")


def test_lines_are_numbered_up_to_the_longer_of_original_and_translation():
    """카드는 원문과 대역 가운데 긴 쪽까지 번호를 붙인다. 대역이 더 길어도 번호가 카드와 같다."""
    bundle = {
        "bundle_id": "dev-longer-translation",
        "event_name": "x",
        "wording": {
            "notice": {"ja": "一行目\n二行目", "ko": "첫 줄\n둘째 줄\n셋째 줄"}
        },
    }
    text = paste.material(bundle, "notice")
    assert "공지 3줄: " in text.splitlines()
    assert "셋째" not in text
    assert material_places(text) == set(card_places(bundle))


# ---- 실행: 실제 호출 막음


def test_run_needs_live_mode_and_calls_nothing_otherwise(
    fake_claude, tmp_path, monkeypatch
):
    monkeypatch.setenv("LLM_MODE", "fake")
    finish_final_runs(tmp_path / "results")
    with pytest.raises(paste.PasteError, match="LLM_MODE=live"):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert fake_claude() == []
    assert not (tmp_path / "private").exists()


def test_run_waits_for_the_three_final_runs(fake_claude, tmp_path):
    finish_final_runs(tmp_path / "results", paste.FINAL_RUNS[:2])
    with pytest.raises(paste.PasteError, match=paste.FINAL_RUNS[2]):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert fake_claude() == []


def test_run_refuses_an_unknown_model(fake_claude, tmp_path):
    finish_final_runs(tmp_path / "results")
    with pytest.raises(paste.PasteError, match="모델"):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            "claude-sonet-5-5",
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert fake_claude() == []


def test_same_run_name_is_never_run_again(fake_claude, tmp_path):
    finish_final_runs(tmp_path / "results")
    (tmp_path / "private" / "paste-a").mkdir(parents=True)
    with pytest.raises(paste.PasteError, match="다시 돌리지 않는다"):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert fake_claude() == []


def test_unsafe_run_name_calls_nothing(fake_claude, tmp_path):
    finish_final_runs(tmp_path / "results")
    with pytest.raises(paste.PasteError, match="실행 이름"):
        paste.run_paste(
            small_set(tmp_path),
            "../paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert fake_claude() == []
    assert not (tmp_path / "paste-a").exists()


def test_old_daily_results_or_a_stopped_run_do_not_open_the_gate(fake_claude, tmp_path):
    """마지막 평가가 아닌 결과 파일에도 '## 성공 기준'이 있다(eval/results/2026-12-09.md).

    eval.final이 쓴 마지막 평가 결과(첫 줄 '# <날짜> 마지막 평가 <회차>'와 성공 기준)만 문을 연다.
    """
    results = tmp_path / "results"
    results.mkdir()
    (results / "2026-12-09.md").write_text(
        "# 2026-12-09 평가 결과\n\n## 성공 기준\n\n- 재현 사고를 기준대로 잡은 수: 3/13\n",
        encoding="utf-8",
    )
    # 머리말만 쓰고 멈춘 회차
    (results / "2026-12-12-a1.md").write_text(
        "# 2026-12-12 마지막 평가 2026-12-12-a1\n\n- 모델: claude-sonnet-5-5\n",
        encoding="utf-8",
    )
    # 다른 회차의 결과를 이름만 바꿔 둔 파일
    (results / "2026-12-12-a2.md").write_text(
        "# 2026-12-12 마지막 평가 2026-12-12-a3\n\n## 성공 기준\n\n- 1분 이내 검수: 26/26\n",
        encoding="utf-8",
    )
    collected = small_set(tmp_path)
    for run_id in ("2026-12-09", "2026-12-12-a1", "2026-12-12-a2"):
        with pytest.raises(paste.PasteError, match=run_id):
            paste.run_paste(
                collected,
                "paste-a",
                paste.SAME_MODEL,
                private=tmp_path / "private",
                results=results,
                after=[run_id],
            )
        with pytest.raises(paste.PasteError, match=run_id):
            paste.score_run(
                collected,
                "paste-a",
                private=tmp_path / "private",
                results=results,
                after=[run_id],
                comparison=results / "comparison.json",
            )
    assert fake_claude() == []
    assert not (results / "comparison.json").exists()


def test_score_main_does_not_take_a_daily_result_as_a_final_run(monkeypatch):
    """저장소의 12/9 결과를 --after-runs로 줘도 가린 묶음을 읽지 않는다."""

    def must_not_read():
        raise AssertionError("가린 묶음을 읽었다")

    monkeypatch.setattr(paste, "collect", must_not_read)
    assert "\n## 성공 기준\n" in (paste.RESULTS / "2026-12-09.md").read_text(
        encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="2026-12-09"):
        paste.main(["--score", "paste-a", "--after-runs", "2026-12-09"])


def test_run_main_checks_live_mode_before_reading_any_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "fake")
    monkeypatch.setattr(paste, "load_dotenv", lambda: None)
    monkeypatch.setattr(paste, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(paste, "PRIVATE", tmp_path / "private")
    finish_final_runs(tmp_path / "results")

    def must_not_read():
        raise AssertionError("가린 묶음을 읽었다")

    monkeypatch.setattr(paste, "collect", must_not_read)
    with pytest.raises(SystemExit, match="LLM_MODE=live"):
        paste.main(["--run-id", "paste-a", "--model", paste.STRONGER_MODEL])


def test_unexpected_error_shows_only_its_kind(tmp_path, monkeypatch, capsys):
    """오류 글에 가린 묶음의 이름이나 글이 섞일 수 있어서 화면에는 오류 종류만 낸다."""
    monkeypatch.setattr(paste, "RESULTS", tmp_path / "results")
    finish_final_runs(tmp_path / "results")
    monkeypatch.setattr(paste, "collect", list)

    def boom(*args, **kwargs):
        raise RuntimeError(f"{SECRET} 묶음을 읽다 멈춤")

    monkeypatch.setattr(paste, "score_run", boom)
    with pytest.raises(SystemExit) as stop:
        paste.main(["--score", "paste-a"])
    assert str(stop.value.code) == "멈췄다: RuntimeError"
    shown = capsys.readouterr()
    assert SECRET not in shown.out + shown.err


def test_each_model_runs_once_even_under_another_run_name(
    fake_claude, tmp_path, monkeypatch
):
    """모델마다 실행 하나다. 다른 이름으로 같은 모델을 다시 돌려 앞 실행을 대체하지 않는다."""
    monkeypatch.setenv("FAKE_PASTE_REPLY", reply(("문제 없음",)))
    results, private = tmp_path / "results", tmp_path / "private"
    finish_final_runs(results)
    # 마지막 평가 회차의 manifest에도 같은 모델이 있지만 붙여 넣기 실행이 아니다
    (private / "2026-12-12-a1").mkdir(parents=True)
    (private / "2026-12-12-a1" / "manifest.json").write_text(
        json.dumps({"run_id": "2026-12-12-a1", "model": paste.SAME_MODEL}),
        encoding="utf-8",
    )
    collected = small_set(tmp_path)
    paste.run_paste(
        collected, "paste-a", paste.SAME_MODEL, private=private, results=results
    )
    calls = len(fake_claude())

    with pytest.raises(paste.PasteError, match="paste-a"):
        paste.run_paste(
            collected, "paste-b", paste.SAME_MODEL, private=private, results=results
        )
    assert len(fake_claude()) == calls
    assert not (private / "paste-b").exists()
    # 다른 모델은 돈다
    paste.run_paste(
        collected, "paste-c", paste.STRONGER_MODEL, private=private, results=results
    )
    assert len(fake_claude()) == calls * 2


def test_bundle_that_cannot_be_pasted_stops_before_any_call(
    fake_claude, tmp_path, monkeypatch
):
    """자료는 부르기 전에 모두 만든다. 중간에 멈춰 다시 돌릴 수 없는 반쪽 실행을 남기지 않는다."""
    finish_final_runs(tmp_path / "results")
    real = paste.material

    def material(bundle, mode):
        if bundle["event_name"] == SECRET:
            raise KeyError("ja")
        return real(bundle, mode)

    monkeypatch.setattr(paste, "material", material)
    with pytest.raises(KeyError):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert fake_claude() == []
    assert not (tmp_path / "private" / "paste-a").exists()


def test_preflight_must_answer_ok(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_PREFLIGHT_REPLY", "잠시 후 다시 시도해 주세요.")
    finish_final_runs(tmp_path / "results")
    with pytest.raises(paste.PasteError, match="사전 확인"):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert len(fake_claude()) == 1
    assert not (tmp_path / "private" / "paste-a").exists()


def test_failed_preflight_leaves_no_run(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_PASTE_FAIL", "all")
    finish_final_runs(tmp_path / "results")
    with pytest.raises(paste.PasteError, match="사전 확인"):
        paste.run_paste(
            small_set(tmp_path),
            "paste-a",
            paste.SAME_MODEL,
            private=tmp_path / "private",
            results=tmp_path / "results",
        )
    assert len(fake_claude()) == 1
    assert not (tmp_path / "private" / "paste-a").exists()


# ---- 실행: 묶음마다 한 번, 비공개 폴더에만


def test_run_calls_once_per_bundle_and_question_and_writes_only_private(
    fake_claude, tmp_path, capsys, monkeypatch
):
    monkeypatch.setenv("FAKE_PASTE_REPLY", reply(("문제 없음",)))
    # .env에서 읽은 API 키나 바깥 Claude Code 세션의 설정이 CLI로 넘어가면 API 키로 과금되거나 답이 바뀐다
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("CLAUDE_EFFORT", "max")
    results = tmp_path / "results"
    finish_final_runs(results)
    before = sorted(p.name for p in results.iterdir())
    collected = small_set(tmp_path)

    paste.run_paste(
        collected,
        "paste-a",
        paste.STRONGER_MODEL,
        private=tmp_path / "private",
        results=results,
    )

    calls = fake_claude()
    # 사전 확인 1번과 (질문 2개 × 묶음 3개)
    assert len(calls) == 1 + 6
    pasted = calls[1:]
    for call in calls:
        args = call["args"]
        assert args[args.index("--model") + 1] == paste.STRONGER_MODEL
        assert args[args.index("--tools") + 1] == ""
        assert "--strict-mcp-config" in args
        assert "--no-session-persistence" in args
        # 사용자·로컬 설정(~/.claude)을 읽지 않는다
        assert args[args.index("--setting-sources") + 1] == "project"
        assert "ANTHROPIC_API_KEY" not in call["env_keys"]
        assert "CLAUDE_EFFORT" not in call["env_keys"]
        # 빈 폴더에서 돌고, 그 폴더에는 질문 파일 하나만 있다
        assert call["cwd"] == call["question_folder"]
        assert len(call["cwd_files"]) == 1
    for mode in ("notice", "bundle"):
        sent = [c for c in pasted if c["question"] == paste.QUESTIONS[mode]]
        assert [c["stdin"] for c in sent] == [
            paste.material(bundle, mode) for _, _, _, bundle, _ in collected
        ]

    root = tmp_path / "private" / "paste-a"
    saved = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.json"))
    assert saved == sorted(
        ["manifest.json"]
        + [
            f"answers/{mode}/{folder}/{path.stem}.json"
            for mode in ("notice", "bundle")
            for folder, path, _, _, _ in collected
        ]
    )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["model"] == paste.STRONGER_MODEL
    assert manifest["call_seconds"] == paste.CALL_SECONDS
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", manifest["date"])
    assert set(manifest["questions"]) == {"notice", "bundle"}
    answer = json.loads(
        (
            root / "answers" / "bundle" / "repro" / f"{collected[0][1].stem}.json"
        ).read_text(encoding="utf-8")
    )
    assert answer["ok"] is True
    assert answer["model"] == paste.STRONGER_MODEL
    assert answer["models_used"] == [paste.STRONGER_MODEL]
    assert answer["reply"] == reply(("문제 없음",))

    # 화면에는 개수만 나오고, 결과 폴더에는 아무것도 더하지 않는다
    out = capsys.readouterr().out
    assert SECRET not in out and "secret-holdout" not in out
    assert "6" in out
    assert sorted(p.name for p in results.iterdir()) == before


def test_failed_call_is_kept_and_not_retried(fake_claude, tmp_path, capsys):
    finish_final_runs(tmp_path / "results")
    collected = [
        repro_entry("repro-2026-11-21-black-friday"),
        hidden_entry(tmp_path, "normal", "FAIL-ME"),
    ]
    paste.run_paste(
        collected,
        "paste-a",
        paste.SAME_MODEL,
        private=tmp_path / "private",
        results=tmp_path / "results",
    )
    calls = fake_claude()
    assert len(calls) == 1 + 4
    failed = json.loads(
        (
            tmp_path
            / "private"
            / "paste-a"
            / "answers"
            / "notice"
            / "holdout"
            / f"{collected[1][1].stem}.json"
        ).read_text(encoding="utf-8")
    )
    assert failed["ok"] is False and failed["error"]
    out = capsys.readouterr().out
    assert "호출 실패 2" in out
    assert SECRET not in out and "FAIL-ME" not in out


# ---- 답 읽기와 쌍·값 채점


def test_answer_is_read_from_a_json_array_even_inside_a_code_fence():
    text = "```json\n" + reply(("어긋남", "공지 2줄", "30%OFF", "S3", 40)) + "\n```"
    [line] = paste.parse_answer(text)
    assert line.judgment == "어긋남"
    assert (line.wording_ref, line.wording_value) == ("공지 2줄", "30%OFF")
    assert (line.other_ref, line.other_value) == ("S3", "40")
    assert paste.parse_answer("잘 모르겠어요") is None
    assert paste.parse_answer(reply(("글쎄요",))) is None
    assert paste.parse_answer("[]") is None
    assert paste.judgment_of(paste.parse_answer(reply(("문제없음",)))) == "문제 없음"


def test_answer_is_found_even_with_bracketed_notes_before_or_after_it():
    """질문은 배열 앞뒤에 글을 쓰지 말라고 하지만, 대괄호가 든 머리말이나 덧붙임이 와도 배열을 찾는다."""
    ok = reply(("문제 없음",))
    before = "[참고] 아래가 답이에요.\n" + ok
    after = ok + "\n\n참고: [1] 위 판단은 문구만 본 것이에요."
    for text in (before, after, f"[1] {ok} [2]"):
        assert paste.judgment_of(paste.parse_answer(text)) == "문제 없음"


# 모델이 바르게 답했을 때의 줄. 위치는 사람 카드 번호다
CORRECT = {
    "repro-2025-12-01-rarity": [("어긋남", "공지 2줄", "レア", "I3", "ノーマル")],
    "repro-2025-12-08-recipe-no": [("어긋남", "공지 2줄", "2951", "I3", "2591")],
    "repro-2026-01-01-weekday": [
        ("어긋남", "공지 3줄", "1/1(水)", "S1", "2026-01-01T00:00:00+09:00"),
        ("어긋남", "공지 3줄", "1/5(日)", "S2", "2026-01-05T23:59:00+09:00"),
    ],
    "repro-2026-01-15-condition": [
        ("어긋남", "공지 2줄", "シルバーランク", "S2", "プラチナランク")
    ],
    "repro-2026-01-31-push-time": [
        ("어긋남", "공지 1줄", "本日12:00から", "S2", "2026-01-31T18:00:00+09:00")
    ],
    "repro-2026-02-02-vip-privilege": [
        (
            "어긋남",
            "공지 2줄",
            "限定アイテムを受け取れます。",
            "이전 공지 2줄",
            "専用ショップを利用できます。イベント先行参加ができます。",
        )
    ],
    "repro-2026-08-31-mission-tag": [
        ("어긋남", "공지 1줄", "#ポケコロ15周年記念", "S2", "#ポケコロ15周年")
    ],
    "repro-2026-09-01-entry-period": [
        ("어긋남", "응모 폼 2줄", "9/11～9/15", "S1", "2026-09-01T00:00:00+09:00"),
        ("어긋남", "응모 폼 2줄", "9/11～9/15", "S2", "2026-09-05T23:59:00+09:00"),
    ],
    "repro-2026-09-10-replica": [("어긋남", "S2", "예", "I3", "아니요")],
    "repro-2026-11-19-price": [("어긋남", "S2", "200", "I3", "1000")],
    "repro-2026-11-21-black-friday": [
        ("어긋남", "공지 2줄", "30%OFF", "S3", "40"),
        ("어긋남", "공지 3줄", "20%OFF", "S6", "30"),
        ("어긋남", "공지 4줄", "30%OFF", "S9", "10"),
    ],
}
# 기준 답안의 값이 카드에 글자로 없어서 바르게 답해도 사람이 정해야 하는 쌍
NEEDS_REVIEW = {
    "repro-2026-03-04-gacha-schedule": (
        [
            (
                "어긋남",
                "공지 1줄",
                "3/4から常設ガチャになります",
                "S2",
                "2026-03-04T00:00:00+09:00",
                "常設への切替設定がない",
            )
        ],
        ["check"],
    ),
    "repro-2026-12-01-audience": (
        [
            (
                "어긋남",
                "공지 1줄",
                "公認モデルに任命された皆さまへ",
                "A1",
                "イベント応募者全員",
            ),
            ("어긋남", "A3", "30", "A2", "1200"),
        ],
        ["found", "check"],
    ),
}


def statuses(bundle_id, *rows):
    expected = repro_entry(bundle_id)[4]
    lines = [
        line for line in paste.parse_answer(reply(*rows)) if line.judgment == "어긋남"
    ]
    return paste.pair_statuses(expected["mismatches"], lines)


def test_every_repro_bundle_has_a_scoring_example():
    repro = {
        p.stem for p in REPRO.glob("*.json") if not p.name.endswith(".expected.json")
    }
    assert set(CORRECT) | set(NEEDS_REVIEW) == repro


@pytest.mark.parametrize("bundle_id", sorted(CORRECT))
def test_right_pairs_and_values_catch_every_pair(bundle_id):
    expected = repro_entry(bundle_id)[4]
    assert statuses(bundle_id, *CORRECT[bundle_id]) == ["found"] * len(
        expected["mismatches"]
    )


@pytest.mark.parametrize("bundle_id", sorted(NEEDS_REVIEW))
def test_values_not_written_on_the_card_go_to_review(bundle_id):
    rows, want = NEEDS_REVIEW[bundle_id]
    assert statuses(bundle_id, *rows) == want


def test_missing_pair_or_wrong_value_is_not_caught():
    bf = "repro-2026-11-21-black-friday"
    two = CORRECT[bf][:2]
    assert statuses(bf, *two) == ["found", "found", "missed"]
    assert statuses(bf, *two, ("어긋남", "공지 4줄", "30%OFF", "S9", "15")) == [
        "found",
        "found",
        "missed",
    ]
    # 위치와 값이 모두 맞아도 확인 불가로 적은 줄은 잡은 것이 아니다
    assert statuses(bf, *two, ("확인 불가", "공지 4줄", "30%OFF", "S9", "10")) == [
        "found",
        "found",
        "missed",
    ]
    # 값이 둘 다 맞고 위치를 카드 번호로 적지 않았으면 사람이 정한다
    assert statuses(bf, *two, ("어긋남", "공지", "30%OFF", "설정", "10")) == [
        "found",
        "found",
        "check",
    ]


def test_quoting_the_line_that_holds_both_sides_is_not_enough():
    """요일 쌍은 요일(水)과 날짜(2026-01-01)가 공지 한 줄에 같이 있어서, 그 줄만 옮겨도 두 쪽이 맞는다.

    그때는 답의 다른 쪽이 그 날짜를 가리켜야 잡은 것이다. 다른 값을 가리켰으면 무엇과 견줬는지 사람이 본다.
    """
    wd = "repro-2026-01-01-weekday"
    period = "開催期間：1/1(水)～1/5(日)"
    assert statuses(wd, ("어긋남", "공지 3줄", period, "공지 5줄", "1/6")) == [
        "check",
        "check",
    ]
    assert statuses(
        wd, ("어긋남", "공지 3줄", period, "S1", "2026-01-02T00:00:00+09:00")
    ) == ["check", "check"]
    # 다른 쪽이 그 날짜를 가리키면 잡은 것이다
    assert statuses(wd, ("어긋남", "공지 3줄", "1/1(水)", "S1", "2026-01-01")) == [
        "found",
        "missed",
    ]
    # 한 쌍을 잡은 줄은 다른 쌍의 확인 필요로 쓰지 않는다
    assert statuses(wd, ("어긋남", "공지 3줄", period, "S1", "2026-01-01")) == [
        "found",
        "missed",
    ]


# ---- 채점 명령


def run_with_answers(tmp_path, answers, model=paste.SAME_MODEL):
    """실행이 남겼을 파일을 그대로 만든다. answers는 (질문, 묶음 순번) → 답 글. 없으면 호출 실패다."""
    collected = small_set(tmp_path)
    root = tmp_path / "private" / "paste-a"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": "paste-a",
                "model": model,
                "date": "2026-12-12",
                "inputs": paste.input_digests(collected),
            }
        ),
        encoding="utf-8",
    )
    for mode in ("notice", "bundle"):
        for index, (folder, path, _, _, _) in enumerate(collected):
            text = answers.get((mode, index))
            record = {
                "ok": text is not None,
                "reply": text or "",
                "error": None if text is not None else "시간 초과",
                "elapsed_seconds": 10.0 + index,
            }
            target = root / "answers" / mode / folder / f"{path.stem}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return collected


FOUND_ALL = reply(*CORRECT["repro-2026-11-21-black-friday"])
OK = reply(("문제 없음",))


def test_score_waits_for_the_three_final_runs(tmp_path):
    collected = run_with_answers(tmp_path, {})
    finish_final_runs(tmp_path / "results", paste.FINAL_RUNS[1:])
    with pytest.raises(paste.PasteError, match=paste.FINAL_RUNS[0]):
        paste.score_run(
            collected,
            "paste-a",
            private=tmp_path / "private",
            results=tmp_path / "results",
            comparison=tmp_path / "results" / "comparison.json",
        )
    assert not (tmp_path / "results" / "comparison.json").exists()


def test_score_main_checks_final_runs_before_reading_any_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(paste, "PRIVATE", tmp_path / "private")
    monkeypatch.setattr(paste, "RESULTS", tmp_path / "results")

    def must_not_read():
        raise AssertionError("가린 묶음을 읽었다")

    monkeypatch.setattr(paste, "collect", must_not_read)
    with pytest.raises(SystemExit, match=paste.FINAL_RUNS[0]):
        paste.main(["--score", "paste-a"])


def test_score_counts_like_the_human_comparison_and_fills_the_table(tmp_path, capsys):
    collected = run_with_answers(
        tmp_path,
        {
            # 공지만: 재현을 놓치고, 정상을 막고, 확인 불가를 내보냈다
            ("notice", 0): OK,
            ("notice", 1): reply(("확인 불가", "공지 1줄", SECRET, "", "", SECRET)),
            ("notice", 2): OK,
            # 묶음 전체: 재현을 잡고, 정상은 통과, 확인 불가는 호출 실패로 답이 없다
            ("bundle", 0): FOUND_ALL,
            ("bundle", 1): OK,
        },
    )
    results = tmp_path / "results"
    finish_final_runs(results)
    comparison = results / "comparison.json"

    paste.score_run(
        collected,
        "paste-a",
        private=tmp_path / "private",
        results=results,
        comparison=comparison,
    )

    table = json.loads(comparison.read_text(encoding="utf-8"))
    rows = {row["method"]: row for row in table["rows"]}
    notice, bundle = rows["공지만 LLM에 붙여 넣기"], rows["묶음 전체를 LLM에 붙여 넣기"]
    assert notice["model"] == bundle["model"] == paste.SAME_MODEL
    assert notice["cells"] == {
        "재현 13 중 잡은 수": "0",
        "정상 10 중 잘못 막은 수": "1",
        "확인 불가 3 중 출고 가능으로 낸 수": "1",
        "묶음당 시간": "중앙값 11.0초, 가장 긴 12.0초",
    }
    assert bundle["cells"]["재현 13 중 잡은 수"] == "1"
    assert bundle["cells"]["정상 10 중 잘못 막은 수"] == "0"
    # 답이 없는 묶음은 0으로 세지 않은 것이 칸에 보인다
    assert bundle["cells"]["확인 불가 3 중 출고 가능으로 낸 수"] == "0 (답 못 읽음 1)"
    assert "답을 읽지 못한 묶음 1" in bundle["note"]
    assert "2026-12-12" in bundle["note"]
    out = capsys.readouterr().out
    assert SECRET not in out and "secret-holdout" not in out
    assert SECRET not in comparison.read_text(encoding="utf-8")
    assert (tmp_path / "private" / "paste-a" / "scores.json").exists()


def test_unreadable_answers_are_shown_in_the_cells_not_counted_as_zero(
    tmp_path, capsys
):
    """답을 하나도 읽지 못하면 칸이 '0'만으로 보여 잘 한 것처럼 읽힌다. 칸마다 읽지 못한 수를 붙인다."""
    prose = "자료를 봤어요. 특별히 틀린 곳은 없어 보여요."
    collected = run_with_answers(
        tmp_path,
        {("notice", i): prose for i in range(3)}
        | {("bundle", i): "[참고] 문구만 봤어요.\n" + OK for i in range(3)},
    )
    results = tmp_path / "results"
    finish_final_runs(results)
    comparison = results / "comparison.json"
    paste.score_run(
        collected,
        "paste-a",
        private=tmp_path / "private",
        results=results,
        comparison=comparison,
    )
    rows = {
        row["method"]: row["cells"]
        for row in json.loads(comparison.read_text(encoding="utf-8"))["rows"]
    }
    assert list(rows["공지만 LLM에 붙여 넣기"].values())[:3] == [
        "0 (답 못 읽음 1)",
        "0 (답 못 읽음 1)",
        "0 (답 못 읽음 1)",
    ]
    # 머리말이 붙어도 읽어서, 확인 불가 묶음에 문제 없음이라 한 것이 그대로 센다
    assert list(rows["묶음 전체를 LLM에 붙여 넣기"].values())[:3] == ["0", "0", "1"]
    assert SECRET not in capsys.readouterr().out


def test_reason_match_counts_only_lines_that_point_at_the_missing_place(
    tmp_path, capsys
):
    """확인 불가 묶음의 빠진 곳은 공지의 할인율이다. 공지를 가리키면 이유 일치, 설정을 가리키면 아니다."""
    collected = run_with_answers(
        tmp_path,
        {
            ("notice", 2): reply(
                ("확인 불가", "공지 1줄", "セール", "", "", "할인율 없음")
            ),
            ("bundle", 2): reply(("확인 불가", "S1", "5", "", "", "판매가 하나뿐")),
        },
    )
    results = tmp_path / "results"
    finish_final_runs(results)
    paste.score_run(
        collected,
        "paste-a",
        private=tmp_path / "private",
        results=results,
        comparison=results / "comparison.json",
    )
    out = capsys.readouterr().out
    [notice] = [line for line in out.splitlines() if line.startswith("- 공지만:")]
    [bundle] = [line for line in out.splitlines() if line.startswith("- 묶음 전체:")]
    assert "이유 일치 1/1" in notice
    assert "이유 일치 0/1" in bundle


def test_review_decisions_settle_pairs_the_script_cannot(tmp_path, capsys):
    rows, _ = NEEDS_REVIEW["repro-2026-03-04-gacha-schedule"]
    collected = run_with_answers(tmp_path, {("bundle", 0): FOUND_ALL})
    collected[0] = repro_entry("repro-2026-03-04-gacha-schedule")
    root = tmp_path / "private" / "paste-a"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["inputs"] = paste.input_digests(collected)
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    gacha = (
        root / "answers" / "bundle" / "repro" / "repro-2026-03-04-gacha-schedule.json"
    )
    gacha.write_text(
        json.dumps({"ok": True, "reply": reply(*rows), "elapsed_seconds": 9.0}),
        encoding="utf-8",
    )
    results = tmp_path / "results"
    finish_final_runs(results)
    comparison = results / "comparison.json"

    def score():
        paste.score_run(
            collected,
            "paste-a",
            private=tmp_path / "private",
            results=results,
            comparison=comparison,
        )
        table = json.loads(comparison.read_text(encoding="utf-8"))
        [row] = [
            r for r in table["rows"] if r["method"] == "묶음 전체를 LLM에 붙여 넣기"
        ]
        return row["cells"]["재현 13 중 잡은 수"]

    assert score() == "0 (확인 필요 1)"
    with (root / "review.csv").open(encoding="utf-8-sig", newline="") as stream:
        review = [r for r in csv.DictReader(stream) if r["방법"] == "묶음 전체"]
    assert [(r["묶음"], r["쌍"], r["자동 판정"]) for r in review] == [
        ("repro-2026-03-04-gacha-schedule", "1", "확인 필요")
    ]
    # 팀장이 review.csv를 decisions.csv로 옮겨 판단과 이유를 적으면 다시 채점한다
    review[0]["판단"], review[0]["이유"] = "잡음", "切替設定がない를 짚었다"
    with (root / "decisions.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(review[0]))
        writer.writeheader()
        writer.writerows(review)
    assert score() == "1"
    # 다시 채점해도 review.csv에 적어 둔 판단과 이유가 남는다
    with (root / "review.csv").open(encoding="utf-8-sig", newline="") as stream:
        again = [r for r in csv.DictReader(stream) if r["방법"] == "묶음 전체"]
    assert [(r["판단"], r["이유"]) for r in again] == [
        ("잡음", "切替設定がない를 짚었다")
    ]


def test_score_stops_when_bundles_changed_after_the_run(tmp_path):
    collected = run_with_answers(tmp_path, {})
    finish_final_runs(tmp_path / "results")
    path = collected[1][1]
    path.write_text(
        path.read_text(encoding="utf-8").replace("30%", "40%"), encoding="utf-8"
    )
    with pytest.raises(paste.PasteError, match="실행 때와"):
        paste.score_run(
            collected,
            "paste-a",
            private=tmp_path / "private",
            results=tmp_path / "results",
            comparison=tmp_path / "results" / "comparison.json",
        )
