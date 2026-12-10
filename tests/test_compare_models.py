"""모델 비교(tools/compare_models.py)의 채점과 모으기. 네트워크 없이 저장된 응답과 가짜 실패로 돌린다."""

import json
from dataclasses import replace

import pytest

from agent.llm import MODEL, LimitReached, LlmError
from tools import compare_models as cm
from tools.verify import load_known_gaps

RESPONSES = cm.GOLDSET / "dev" / "responses"
# 12/10 비교에서 Groq가 모든 반복에서 놓친 묶음
GROQ_GAPS = {"dev-mock-n02-wari", "dev-mock-n03-hangaku", "dev-mock-u03-max-rate"}
# 저장된 응답은 기본 모델(Sonnet) 것만 있다. groq 쪽은 그 응답을 재생한다
REPLAY_SIDE = replace(cm.SIDES["groq"], model=MODEL)


def replay(out):
    cm.run_side(REPLAY_SIDE, out, mode="recorded", responses_dir=RESPONSES)


@pytest.fixture
def groq_replay(tmp_path):
    """저장된 응답을 groq 쪽으로 세 번 재생하고, GROQ_GAPS를 놓친 것으로 바꿔 12/10 Groq 결과의 모양을 만든 폴더."""
    replay(tmp_path)
    rows = rows_of(tmp_path, "groq")
    write_rows(
        tmp_path,
        "groq",
        [r | {"ok": r["ok"] and r["bundle_id"] not in GROQ_GAPS} for r in rows],
    )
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


def test_replay_scores_every_dev_bundle_like_dev_replay(tmp_path):
    replay(tmp_path)
    rows = rows_of(tmp_path, "groq")
    assert len(rows) == 3 * len(cm.dev_paths())
    assert not any(r["bundle_id"].startswith("holdout") for r in rows)
    stats = stats_of(tmp_path)["groq"]
    # LLM을 부르는 묶음은 반복마다 LLM 검사 수만큼 부른다
    calls = {r["bundle_id"]: r["llm_calls"] for r in rows if r["llm_calls"]}
    llm_bundles = set(calls)
    assert stats["complete"] and stats["calls"] == 3 * sum(calls.values())
    # 통과는 tests/test_dev_replay.py와 같다. 알려진 틈만 빼고 모두 통과한다
    assert set(stats["all_pass"]) == llm_bundles - set(load_known_gaps())
    assert sum(stats["failures"].values()) == 0
    # 12/10 Sonnet 실측의 호출당 토큰은 907~1,532다
    assert 900 <= stats["tokens"]["median"] <= 1600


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
    stats = stats_of(groq_replay)
    verdicts = cm.judge(stats)
    assert not verdicts["haiku"]["no_regression"][0]
    assert not verdicts["haiku"]["fixes_gap"][0]
    passed = len(stats["groq"]["all_pass"])
    assert verdicts["sonnet"]["no_worse"][1] == f"{passed + 1} ≥ Groq {passed}"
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
    failed = sum(r["llm_calls"] for r in called)
    assert verdicts["haiku"]["no_failed_calls"] == (False, f"{failed}건")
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
    rows = rows_of(groq_replay, "groq")
    no_llm = {r["bundle_id"] for r in rows} - {
        r["bundle_id"] for r in rows if r["llm_calls"]
    }
    assert (
        f"LLM을 부르지 않는 묶음 {len(no_llm)}개: 모든 쪽과 반복에서 같음 = True" in md
    )


# 나란히 비교(--interleaved). 저장된 응답이나 가짜 답으로 네트워크 없이 돈다
TWO_BUNDLES = ["dev-sale-popeye", "dev-sale-no-rate"]
SONNET = cm.SIDES["sonnet"]
GOOD_REPLY = json.dumps(
    {
        "claims": [
            {
                "target": "ポパイ",
                "sale_type": "セール",
                "discount_pct": 30,
                "evidence": "30%OFF",
            }
        ]
    },
    ensure_ascii=False,
)


@pytest.fixture
def fake_replies(monkeypatch):
    """fake 방식의 답을 차례로 정하고, 파서가 받은 답을 남기게 한다."""
    monkeypatch.setattr(cm.llm_module, "parse_reply", cm.recording_parse_reply)

    def use(*replies):
        queue = iter(replies)
        monkeypatch.setattr(cm.llm_module, "fake_reply", lambda: (next(queue), 10))

    return use


def test_interleaved_alternates_who_goes_first(tmp_path):
    sides = [REPLAY_SIDE, replace(SONNET, model=MODEL)]
    cm.run_interleaved(
        sides, tmp_path, 3, "recorded", TWO_BUNDLES, responses_dir=RESPONSES
    )
    for name, first_in_odd in (("groq", 0), ("sonnet", 1)):
        rows = rows_of(tmp_path, name)
        assert [(r["bundle_id"], r["repeat"]) for r in rows] == [
            (b, n) for n in (1, 2, 3) for b in sorted(TWO_BUNDLES)
        ]
        assert [r["position"] for r in rows] == [
            first_in_odd if r["repeat"] % 2 else 1 - first_in_odd for r in rows
        ]
        status = json.loads(cm.status_path(tmp_path, cm.SIDES[name]).read_text())
        assert status == status | {"state": "done", "repeats_done": 3}


def test_interleaved_stops_each_side_at_its_call_cap(tmp_path, fake_replies):
    fake_replies(*[GOOD_REPLY] * 6)
    cm.run_interleaved(
        [cm.SIDES["groq"], SONNET], tmp_path, 2, "fake", TWO_BUNDLES, call_cap=3
    )
    for name in ("groq", "sonnet"):
        assert len(rows_of(tmp_path, name)) == 3
        status = json.loads(cm.status_path(tmp_path, cm.SIDES[name]).read_text())
        assert status["state"] == "stopped: 이 쪽 호출 상한 3에 닿음"


def test_unknown_bundle_is_refused():
    with pytest.raises(SystemExit, match="dev-nope"):
        cm.dev_paths(["dev-sale-popeye", "dev-nope"])


def test_every_call_keeps_its_raw_reply_and_is_graded(tmp_path, fake_replies):
    fenced = f"```json\n{GOOD_REPLY}\n```"
    fake_replies(GOOD_REPLY, fenced, "not json", '{"claims": [{"target": "x"}]}')
    cm.run_interleaved([SONNET], tmp_path, 2, "fake", TWO_BUNDLES)
    rows = rows_of(tmp_path, "sonnet")
    assert [c["reply"] for r in rows for c in r["calls"]] == [
        GOOD_REPLY,
        fenced,
        "not json",
        '{"claims": [{"target": "x"}]}',
    ]
    _, data = cm.head_to_head(tmp_path, {})
    form = data["sonnet"]["format"]
    assert (form["strict"]["ok"], form["lenient"]["ok"], form["strict"]["of"]) == (
        1,
        3,
        4,
    )
    assert [b["problem"] for b in form["lenient"]["bad"]] == ["모델 응답이 JSON이 아님"]
    assert data["sonnet"]["errors"]["parse"] == 1


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        (GOOD_REPLY, None),
        ('{"claims": []}', None),
        (
            '{"claims": [{"target": null, "sale_type": null, "discount_pct": null, "evidence": null}]}',
            None,
        ),
        (None, "답 없음"),
        (f"```json\n{GOOD_REPLY}\n```", "답 전체가 JSON 하나가 아님"),
        (GOOD_REPLY + "\n{}", "답 전체가 JSON 하나가 아님"),
        ('{"claims": [], "note": 1}', "맨 위가 claims 하나만 가진 객체가 아님"),
        ('{"claims": {}}', "claims가 목록이 아님"),
        (
            '{"claims": [{"target": "x", "sale_type": "y", "discount_pct": 30}]}',
            "판매의 키가 target, sale_type, discount_pct, evidence가 아님",
        ),
        (GOOD_REPLY.replace("30,", '"30",'), "discount_pct가 str"),
        (GOOD_REPLY.replace("30,", "30.0,"), "discount_pct가 float"),
        (GOOD_REPLY.replace("30,", "true,"), "discount_pct가 bool"),
    ],
)
def test_strict_format(reply, problem):
    assert cm.strict_problem(reply) == problem


def test_live_result_is_compared_with_replay_of_saved_response(tmp_path):
    cm.run_interleaved(
        [SONNET], tmp_path, 2, "recorded", TWO_BUNDLES, responses_dir=RESPONSES
    )
    _, data = cm.head_to_head(tmp_path, {"sonnet": RESPONSES})
    assert data["sonnet"]["reproducibility"] == {"match": 4, "of": 4, "mismatches": []}

    rows = rows_of(tmp_path, "sonnet")
    rows[1]["verdict"] = "releasable"
    write_rows(tmp_path, "sonnet", rows)
    md, data = cm.head_to_head(tmp_path, {"sonnet": RESPONSES})
    [miss] = data["sonnet"]["reproducibility"]["mismatches"]
    assert (miss["bundle_id"], miss["repeat"]) == (rows[1]["bundle_id"], 1)
    assert miss["live"][0] == "releasable" and miss["saved"][0] == "blocked"
    assert "| sonnet | claude-sonnet-5-5 |" in md and "3/4 (75%)" in md


def test_main_interleaved_writes_comparison_without_spending(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_FAKE", "timeout")
    monkeypatch.setattr(
        cm,
        "install_recorders",
        lambda: monkeypatch.setattr(
            cm.llm_module, "parse_reply", cm.recording_parse_reply
        ),
    )
    cm.main(
        [
            "--out",
            str(tmp_path),
            "--interleaved",
            "--mode",
            "fake",
            "--sides",
            "groq",
            "sonnet",
            "--bundles",
            *TWO_BUNDLES,
            "--repeats",
            "2",
        ]
    )
    data = json.loads((tmp_path / "compare.json").read_text("utf-8"))
    assert {n: m["errors"]["timeout"] for n, m in data.items()} == {
        "groq": 4,
        "sonnet": 4,
    }
    assert "쪽을 번갈아 차례로 불러 잰 값" in (tmp_path / "summary.md").read_text(
        "utf-8"
    )
