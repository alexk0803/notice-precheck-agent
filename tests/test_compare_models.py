"""모델 비교(tools/compare_models.py)의 채점과 모으기. 네트워크 없이 저장된 응답과 가짜 실패로 돌린다."""

import json
from dataclasses import replace

import pytest

from agent.llm import LimitReached, LlmError
from tools import compare_models as cm

RESPONSES = cm.GOLDSET / "dev" / "responses"
GAPS = {"dev-mock-n02-wari", "dev-mock-n03-hangaku", "dev-mock-u03-max-rate"}


@pytest.fixture
def groq_replay(tmp_path):
    """저장된 Groq 응답으로 groq 쪽을 세 번 돌린 결과 폴더."""
    cm.run_side(cm.SIDES["groq"], tmp_path, mode="recorded", responses_dir=RESPONSES)
    return tmp_path


def rows_of(out, side):
    path = out / f"rows-{side}.jsonl"
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def write_rows(out, side, rows):
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    (out / f"rows-{side}.jsonl").write_text(text, encoding="utf-8")


def stats_of(out):
    rows = cm.load_rows(out)
    llm_bundles = {r["bundle_id"] for r in rows if r["llm_calls"]}
    names = {r["side"] for r in rows}
    return {
        n: cm.side_stats([r for r in rows if r["side"] == n], llm_bundles)
        for n in names
    }


def test_replay_scores_every_dev_bundle_like_dev_replay(groq_replay):
    rows = rows_of(groq_replay, "groq")
    assert len(rows) == 3 * len(cm.dev_paths())
    assert not any(r["bundle_id"].startswith("holdout") for r in rows)
    groq = stats_of(groq_replay)["groq"]
    assert groq["complete"] and groq["calls"] == 3 * 18
    assert len(groq["all_pass"]) == 15
    assert GAPS.isdisjoint(groq["all_pass"])
    assert sum(groq["failures"].values()) == 0
    assert 375 <= groq["tokens"]["median"] <= 590


def claude_copy(rows, side, fixes=(), breaks=()):
    """Groq 줄을 Claude 쪽 줄로 바꾼다. fixes는 통과로, breaks는 실패로 뒤집는다."""
    out = []
    for r in rows:
        ok = (r["ok"] or r["bundle_id"] in fixes) and r["bundle_id"] not in breaks
        out.append(r | {"side": side, "ok": ok})
    return out


def test_recommends_the_smallest_model_that_meets_every_criterion(groq_replay):
    groq = rows_of(groq_replay, "groq")
    write_rows(
        groq_replay, "haiku", claude_copy(groq, "haiku", breaks={"dev-sale-wari"})
    )
    write_rows(
        groq_replay, "sonnet", claude_copy(groq, "sonnet", fixes={"dev-mock-n02-wari"})
    )
    write_rows(
        groq_replay, "opus", claude_copy(groq, "opus", fixes={"dev-mock-u03-max-rate"})
    )
    verdicts = cm.judge(stats_of(groq_replay))
    assert not verdicts["haiku"]["no_regression"][0]
    assert not verdicts["haiku"]["fixes_gap"][0]
    assert verdicts["sonnet"]["no_worse"][1] == "16 ≥ Groq 15"
    assert cm.recommend(verdicts) == ("sonnet", ["sonnet", "opus"])


def test_a_fix_must_hold_in_every_repeat(groq_replay):
    groq = rows_of(groq_replay, "groq")
    flaky = claude_copy(groq, "haiku", fixes={"dev-mock-n02-wari"})
    for r in flaky:
        if r["bundle_id"] == "dev-mock-n02-wari" and r["repeat"] == 2:
            r["ok"] = False
    write_rows(groq_replay, "haiku", flaky)
    verdicts = cm.judge(stats_of(groq_replay))
    assert not verdicts["haiku"]["fixes_gap"][0]
    assert cm.recommend(verdicts) == ("groq", [])


def test_failed_calls_are_classed_and_keep_groq(groq_replay, monkeypatch):
    monkeypatch.setenv("LLM_FAKE", "timeout")
    cm.run_side(cm.SIDES["haiku"], groq_replay, mode="fake")
    rows = rows_of(groq_replay, "haiku")
    called = [r for r in rows if r["llm_calls"]]
    assert {r["error_class"] for r in called} == {"timeout"}
    # LLM을 부르지 않는 묶음은 쪽과 상관없이 같은 결과다
    groq = {(r["bundle_id"], r["repeat"]): r for r in rows_of(groq_replay, "groq")}
    for r in rows:
        if not r["llm_calls"]:
            assert r["verdict"] == groq[r["bundle_id"], r["repeat"]]["verdict"]
    verdicts = cm.judge(stats_of(groq_replay))
    assert verdicts["haiku"]["no_failed_calls"] == (False, "54건")
    assert cm.recommend(verdicts)[0] == "groq"


def test_claude_sides_stop_at_the_shared_call_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_FAKE", "error")
    spent = {"claude_calls": cm.CLAUDE_CALL_CAP, "limit_errors": 0, "state": "done"}
    cm.status_path(tmp_path, cm.SIDES["opus"]).write_text(json.dumps(spent))
    cm.run_side(cm.SIDES["haiku"], tmp_path, mode="fake")
    status = json.loads(cm.status_path(tmp_path, cm.SIDES["haiku"]).read_text())
    assert status["state"].startswith("stopped: Claude 호출 상한")
    assert status["claude_calls"] == 0


def test_a_side_stops_at_its_first_limit_error(tmp_path, monkeypatch):
    def limited():
        raise LimitReached("한도")

    monkeypatch.setattr(cm.llm_module, "fake_reply", limited)
    cm.run_side(replace(cm.SIDES["haiku"], repeats=2), tmp_path, mode="fake")
    rows = rows_of(tmp_path, "haiku")
    assert rows[-1]["error_class"] == "limit"
    assert sum(r["llm_calls"] for r in rows) == 1
    status = json.loads(cm.status_path(tmp_path, cm.SIDES["haiku"]).read_text())
    assert status["limit_errors"] == 1 and status["state"].startswith("stopped")


@pytest.mark.parametrize(
    ("error", "attempts", "expected"),
    [
        (None, [], "none"),
        (LimitReached("오늘 실제 호출 한도를 다 썼어요"), [], "limit"),
        (
            LlmError("claude 호출 실패 (x)"),
            [{"error_text": "usage limit reached"}],
            "limit",
        ),
        (
            LlmError("claude 호출 실패 (x)"),
            [{"rate_limits": [{"status": "rejected"}]}],
            "limit",
        ),
        (LlmError("모델 응답 시간 초과 (50초 안에 답이 없음)"), [], "timeout"),
        (LlmError("모델 호출 실패 (HTTP 503, 5회 시도)"), [], "http"),
        (LlmError("모델 응답이 JSON이 아님"), [], "parse"),
        (LlmError("claude 호출 실패 (종료 코드 1)"), [], "cli"),
    ],
)
def test_error_class(error, attempts, expected):
    assert cm.error_class(error, attempts) == expected


def test_summary_renders_from_rows_only(groq_replay):
    md = cm.summarize(groq_replay)
    assert "| groq | openai/gpt-oss-120b |" in md
    assert "LLM을 부르지 않는 묶음 24개: 모든 쪽과 반복에서 같음 = True" in md
