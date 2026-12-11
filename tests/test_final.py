"""마지막 평가 실행기의 안전장치와 비공개 데이터 경계를 확인한다."""

import json
from dataclasses import asdict

import pytest

from agent.report import LlmUsage, Report
from eval import final
from eval.score import BundleScore


class FakeLlm:
    model = "claude-test-model"

    def extract(self, instruction, text):
        return {"status": "ok"}


def live_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    monkeypatch.setattr(final, "REPO", tmp_path)
    monkeypatch.setattr(final, "PRIVATE", tmp_path / "eval" / "private")
    monkeypatch.setattr(final, "RESULTS", tmp_path / "eval" / "results")
    monkeypatch.setattr(final, "load_dotenv", lambda: None)
    monkeypatch.setattr(final, "claude_command", lambda: "claude")
    monkeypatch.setattr(
        final,
        "git",
        lambda *args: {
            ("rev-parse", "HEAD"): "test-commit",
            ("tag", "--points-at", "HEAD"): "v1.0",
        }.get(args, ""),
    )


def hidden_input(tmp_path):
    bundle_path = tmp_path / "sample.json"
    expected_path = tmp_path / "sample.expected.json"
    bundle_path.write_text("{}", encoding="utf-8")
    expected_path.write_text("{}", encoding="utf-8")
    return [("holdout", bundle_path, expected_path, {}, {})]


def test_live_writes_public_aggregate_before_private_scores_and_serializes_sets(
    monkeypatch, tmp_path, capsys
):
    live_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(final, "make_llm", lambda *args, **kwargs: FakeLlm())
    monkeypatch.setattr(
        final,
        "check_bundle",
        lambda bundle, llm: Report(
            "SECRET-HOLDOUT-ID", "releasable", (), 1.0, LlmUsage("live", "test", 1, 2)
        ),
    )
    score = BundleScore(
        bundle_id="SECRET-HOLDOUT-ID",
        folder="holdout",
        kind="normal",
        as_expected=True,
        faults=(),
        checks_ran=frozenset({"discount", "weekday"}),
        checks_blocked=frozenset(),
    )
    monkeypatch.setattr(final, "score_bundle", lambda *args: score)

    writes = []
    original_write_text = type(tmp_path).write_text

    def record_write(path, *args, **kwargs):
        if path.name in {"test-run.md", "scores.json"}:
            writes.append(path.name)
        return original_write_text(path, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "write_text", record_write)

    final.run_live(hidden_input(tmp_path), "test-run")

    public = tmp_path / "eval" / "results" / "test-run.md"
    scores = tmp_path / "eval" / "private" / "test-run" / "scores.json"
    assert writes == ["test-run.md", "scores.json"]
    assert "SECRET-HOLDOUT-ID" not in public.read_text(encoding="utf-8")
    assert "SECRET-HOLDOUT-ID" not in capsys.readouterr().out
    saved = json.loads(scores.read_text(encoding="utf-8"))
    assert saved[0]["checks_ran"] == ["discount", "weekday"]
    expected = json.loads(json.dumps(asdict(score), default=sorted))
    assert saved[0] == expected


def test_preflight_failure_does_not_create_run_or_publish_result(monkeypatch, tmp_path):
    live_environment(monkeypatch, tmp_path)

    def fail_preflight(*args, **kwargs):
        raise OSError("simulated unavailable CLI")

    monkeypatch.setattr(final, "make_llm", fail_preflight)
    with pytest.raises(ValueError, match="Claude 사전 확인 실패"):
        final.run_live(hidden_input(tmp_path), "failed-run")

    assert not (tmp_path / "eval" / "private" / "failed-run").exists()
    assert not (tmp_path / "eval" / "results" / "failed-run.md").exists()


def test_holdout_validation_error_hides_detail_from_exception(monkeypatch, tmp_path):
    class NoSchemaErrors:
        @staticmethod
        def iter_errors(answer):
            return []

    goldset = tmp_path / "goldset"
    private = tmp_path / "eval" / "private"
    for folder in ("repro", "holdout"):
        (goldset / folder).mkdir(parents=True)
        for index in range(13):
            bundle_id = f"{folder}-{index:02d}"
            (goldset / folder / f"{bundle_id}.json").write_text("{}", encoding="utf-8")
            expected = {
                "bundle_id": bundle_id,
                "mismatches": [],
                "missing": ["private-field"]
                if folder == "holdout" and index >= 10
                else [],
            }
            (goldset / folder / f"{bundle_id}.expected.json").write_text(
                json.dumps(expected), encoding="utf-8"
            )

    def load_bundle(path):
        if path.parent.name == "holdout":
            raise ValueError("SECRET-REF-VALUE")
        return {"bundle_id": path.stem}

    monkeypatch.setattr(final, "GOLDSET", goldset)
    monkeypatch.setattr(final, "PRIVATE", private)
    monkeypatch.setattr(final, "EXPECTED", NoSchemaErrors())
    monkeypatch.setattr(final, "load_bundle", load_bundle)

    with pytest.raises(ValueError, match="holdout 1번째 묶음 형식 오류") as error:
        final.collect()

    # 12/11 결정: 팀장은 번호만 작성 에이전트에게 넘긴다(CONTRIBUTING.md "가린 묶음")
    assert "작성 에이전트" in str(error.value)
    assert "A가 확인" not in str(error.value)
    assert "SECRET-REF-VALUE" not in str(error.value)
    assert "SECRET-REF-VALUE" in (private / "holdout-preflight-errors.log").read_text(
        encoding="utf-8"
    )


def test_non_live_preflight_never_starts_live_run(monkeypatch, capsys):
    monkeypatch.setattr(final, "collect", list)

    def unexpected_live(*args):
        raise AssertionError("non-live preflight must not call the model")

    monkeypatch.setattr(final, "run_live", unexpected_live)
    final.main([])
    assert "실제 API 호출 없음" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("mode", "provider"),
    [(None, "claude"), ("recorded", "claude"), ("live", "groq")],
)
def test_live_requires_explicit_claude_configuration(
    monkeypatch, tmp_path, mode, provider
):
    live_environment(monkeypatch, tmp_path)
    if mode is None:
        monkeypatch.delenv("LLM_MODE")
    else:
        monkeypatch.setenv("LLM_MODE", mode)
    monkeypatch.setenv("LLM_PROVIDER", provider)

    def unexpected_preflight(*args, **kwargs):
        raise AssertionError("invalid environment must be rejected before a model call")

    monkeypatch.setattr(final, "make_llm", unexpected_preflight)
    with pytest.raises(ValueError, match="LLM_MODE=live, LLM_PROVIDER=claude"):
        final.run_live(hidden_input(tmp_path), "env-check")


def test_live_rejects_a_reused_run_id_before_preflight(monkeypatch, tmp_path):
    live_environment(monkeypatch, tmp_path)
    (tmp_path / "eval" / "private" / "already-used").mkdir(parents=True)

    def unexpected_preflight(*args, **kwargs):
        raise AssertionError("a reused run id must be rejected before a model call")

    monkeypatch.setattr(final, "make_llm", unexpected_preflight)
    with pytest.raises(ValueError, match="이미 시작했거나 저장한 실행"):
        final.run_live(hidden_input(tmp_path), "already-used")


def run_scores(caught, blocked, released, seconds):
    """한 회차의 26묶음 점수. seconds는 묶음마다 걸린 초이고 26개다."""
    kinds = ["repro"] * 13 + ["normal"] * 10 + ["unverifiable"] * 3
    wrong = set(range(caught, 13)) | set(range(13, 13 + blocked))
    wrong |= set(range(23, 23 + released))
    return [
        BundleScore(
            bundle_id=f"SECRET-HOLDOUT-{index}"
            if kind != "repro"
            else f"repro-{index}",
            folder="repro" if kind == "repro" else "holdout",
            kind=kind,
            as_expected=index not in wrong,
            faults=(),
            elapsed_seconds=seconds[index],
        )
        for index, kind in enumerate(kinds)
    ]


def write_public_result(results, run_id, scores):
    """eval.final --live가 쓰는 것과 같은 공개 결과 파일을 만든다."""
    results.mkdir(parents=True, exist_ok=True)
    text = final.summary(scores, "fixed-commit", "claude-test-model", run_id)
    # 공개 파일의 다른 칸에 무엇이 있어도 요약은 성공 기준 줄만 읽는다
    text += "\n- SECRET-HOLDOUT-VALUE: 가린 묶음 값이 섞였다고 친다\n"
    (results / f"{run_id}.md").write_text(text, encoding="utf-8")


def test_live_result_shows_the_longest_review():
    """NFR-04는 세 회차에서 가장 오래 걸린 값을 본다(요구사항 정의서 7장)."""
    seconds = [5.0] * 25 + [61.25]
    text = final.summary(run_scores(13, 0, 0, seconds), "c", "m", "r")

    assert "- 1분 이내 검수: 25/26" in text
    assert "- 가장 오래 걸린 검수: 61.25초" in text
    assert "SECRET-HOLDOUT" not in text


def test_summary_judges_each_criterion_by_its_worst_run(monkeypatch, tmp_path, capsys):
    results = tmp_path / "eval" / "results"
    monkeypatch.setattr(final, "RESULTS", results)

    def no_holdout():
        raise AssertionError("요약은 가린 묶음을 읽지 않는다")

    monkeypatch.setattr(final, "collect", no_holdout)
    fast = [5.0] * 26
    write_public_result(results, "2026-12-12-a1", run_scores(12, 0, 0, fast))
    write_public_result(
        results, "2026-12-12-a2", run_scores(12, 0, 1, [*fast[:25], 45.5])
    )
    write_public_result(
        results, "2026-12-12-a3", run_scores(13, 1, 0, [*fast[:25], 61.2])
    )
    out = tmp_path / "summary.md"

    final.main(
        [
            "--summary",
            "2026-12-12-a1",
            "2026-12-12-a2",
            "2026-12-12-a3",
            "--out",
            str(out),
        ]
    )

    screen = capsys.readouterr().out
    assert out.read_text(encoding="utf-8") == screen
    lines = screen.splitlines()
    # 값이 같으면(a1, a2 모두 12) 앞 회차를 가장 나쁜 실행으로 적는다
    assert (
        "| NFR-01 재현 사고를 기준대로 잡은 수 (13건 중 12건 이상) "
        "| 12/13 | 12/13 | 13/13 | 2026-12-12-a1 12/13 | 채움 |"
    ) in lines
    assert (
        "| NFR-02 정상 묶음을 잘못 막은 수 (10건 중 0) "
        "| 0/10 | 0/10 | 1/10 | 2026-12-12-a3 1/10 | 못 미침 |"
    ) in lines
    assert (
        "| NFR-03 확인 불가 묶음을 출고한 수 (3건 중 0) "
        "| 0/3 | 1/3 | 0/3 | 2026-12-12-a2 1/3 | 못 미침 |"
    ) in lines
    assert (
        "| NFR-04 1분 이내 검수 (26건 모두) "
        "| 26/26 | 26/26 | 25/26 | 2026-12-12-a3 25/26 | 못 미침 |"
    ) in lines
    assert (
        "| 가장 오래 걸린 검수 | 5.0초 | 45.5초 | 61.2초 | 2026-12-12-a3 61.2초 | - |"
    ) in lines
    assert "- 성공 기준 4개 중 1개를 가장 나쁜 실행에서도 채웠다" in lines
    assert "- 고정 커밋: `fixed-commit` (모든 회차 같음)" in lines
    assert "SECRET-HOLDOUT" not in screen


def test_summary_stops_when_a_run_has_no_public_result(monkeypatch, tmp_path, capsys):
    results = tmp_path / "eval" / "results"
    monkeypatch.setattr(final, "RESULTS", results)
    write_public_result(results, "2026-12-12-a1", run_scores(13, 0, 0, [5.0] * 26))
    out = tmp_path / "summary.md"

    with pytest.raises(SystemExit, match="2026-12-12-a2") as stopped:
        final.main(["--summary", "2026-12-12-a1", "2026-12-12-a2", "--out", str(out)])

    assert "다시 돌리지 않" in str(stopped.value)
    assert not out.exists()
    assert capsys.readouterr().out == ""


RUN_IDS = ("2026-12-12-a1", "2026-12-12-a2", "2026-12-12-a3")


def results_with_three_runs(monkeypatch, tmp_path):
    """세 회차 공개 결과와 12/10 결과가 있는 eval/results를 만든다.

    거절 시험은 읽을 파일이 다 있는데도 막는지 본다. 파일이 없어서 멈추면
    가드를 지워도 시험이 통과하기 때문이다.
    """
    results = tmp_path / "eval" / "results"
    monkeypatch.setattr(final, "RESULTS", results)
    for run_id in RUN_IDS:
        write_public_result(results, run_id, run_scores(13, 0, 0, [5.0] * 26))
    (results / "2026-12-10.md").write_text("# 2026-12-10 평가 결과\n", encoding="utf-8")

    def no_holdout():
        raise AssertionError("요약 인자 오류는 가린 묶음을 읽기 전에 막는다")

    monkeypatch.setattr(final, "collect", no_holdout)
    return results


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        # eval/results 밖(여기서는 eval/private/x.md)을 회차 결과로 읽지 않는다
        (["--summary", "../private/x"], "서로 다른 안전한 실행 이름"),
        (["--summary", *RUN_IDS[:2], RUN_IDS[0]], "서로 다른 안전한 실행 이름"),
        (["--summary", *RUN_IDS, "--live"], "--live, --run-id와 같이 쓰지 않습니다"),
        (
            ["--summary", *RUN_IDS, "--run-id", "2026-12-12-a4"],
            "--live, --run-id와 같이 쓰지 않습니다",
        ),
        (["--out", "summary.md"], "--out은 --summary에서만 사용합니다"),
    ],
    ids=["unsafe-name", "same-name", "with-live", "with-run-id", "out-alone"],
)
def test_summary_rejects_unsafe_or_mixed_arguments(
    monkeypatch, tmp_path, capsys, argv, message
):
    results_with_three_runs(monkeypatch, tmp_path)
    write_public_result(
        tmp_path / "eval" / "private", "x", run_scores(13, 0, 0, [5.0] * 26)
    )

    with pytest.raises(SystemExit) as stopped:
        final.main(argv)

    assert stopped.value.code == 2
    screen = capsys.readouterr()
    assert message in screen.err
    assert screen.out == ""


@pytest.mark.parametrize(
    "target",
    [
        # --summary에 적은 회차, 적지 않은 회차, 12/10 결과 모두 지킨다
        "2026-12-12-a1.md",
        "2026-12-12-a3.md",
        "2026-12-10.md",
    ],
    ids=["listed-run", "unlisted-run", "earlier-result"],
)
def test_summary_never_overwrites_a_result_that_is_not_a_summary(
    monkeypatch, tmp_path, capsys, target
):
    results = results_with_three_runs(monkeypatch, tmp_path)
    path = results / target
    before = path.read_bytes()

    with pytest.raises(SystemExit) as stopped:
        final.main(["--summary", *RUN_IDS[:2], "--out", str(path)])

    assert stopped.value.code == 2
    screen = capsys.readouterr()
    assert "--out이 요약이 아닌 기존 파일을 덮어씁니다" in screen.err
    assert screen.out == ""
    assert path.read_bytes() == before


def test_summary_rewrites_its_own_previous_summary(monkeypatch, tmp_path, capsys):
    results = results_with_three_runs(monkeypatch, tmp_path)
    out = results / "2026-12-12-summary.md"

    final.main(["--summary", *RUN_IDS[:2], "--out", str(out)])
    assert "- 회차 수: 2. 계획은 세 번이다" in out.read_text(encoding="utf-8")
    capsys.readouterr()

    final.main(["--summary", *RUN_IDS, "--out", str(out)])

    again = out.read_text(encoding="utf-8")
    assert again == capsys.readouterr().out
    assert "회차 수" not in again
    assert f"| {RUN_IDS[2]} |" in again


def test_bad_bundle_limit_fails_preflight_before_the_run_starts(monkeypatch, tmp_path):
    """묶음 상한 환경 변수가 틀리면 첫 묶음에서 멈추지 않고 사전 확인에서 멈춘다. 멈춘 회차는 다시 돌리지 않기 때문이다."""
    live_environment(monkeypatch, tmp_path)
    monkeypatch.setenv("LLM_BUNDLE_CALLS", "six")
    monkeypatch.setattr(final, "make_llm", lambda *args, **kwargs: FakeLlm())

    def unexpected_check(*args, **kwargs):
        raise AssertionError("a bad bundle limit must be rejected before any bundle")

    monkeypatch.setattr(final, "check_bundle", unexpected_check)
    with pytest.raises(ValueError, match="LLM_BUNDLE_CALLS"):
        final.run_live(hidden_input(tmp_path), "bad-limit")
    assert not (tmp_path / "eval" / "private" / "bad-limit").exists()
