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

    assert "SECRET-REF-VALUE" not in str(error.value)
    assert "SECRET-REF-VALUE" in (private / "holdout-preflight-errors.log").read_text(
        encoding="utf-8"
    )


def test_card_does_not_include_answer_or_source_metadata():
    from eval.human.render import card

    rendered = card(
        {
            "event_name": "PRIVATE-EVENT-TITLE",
            "wording": {"notice": {"ko": "Public notice"}},
            "event_settings": {"sale": {"discount_pct": 20}},
            "source": "PRIVATE-SOURCE",
            "fabricated": True,
            "expected": "PRIVATE-ANSWER",
        },
        1,
    )
    assert "PRIVATE-EVENT-TITLE" not in rendered
    assert "PRIVATE-SOURCE" not in rendered
    assert "PRIVATE-ANSWER" not in rendered
    assert "fabricated" not in rendered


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
