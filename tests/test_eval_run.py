"""평가 실행기가 재현 묶음과 가짜 리포트로 결과표를 만든다."""

from eval.run import evaluate


def test_fake_reports_produce_reproduction_result_table():
    scores, markdown = evaluate(folder="repro", fake=True)

    assert len(scores) == 13
    assert all(score.as_expected for score in scores)
    assert "재현 사고를 기준대로 잡은 수: 13/13" in markdown
    assert "정상 묶음을 잘못 막은 수: 미측정" in markdown
    assert "확인 불가 묶음을 출고한 수: 미측정" in markdown
    assert "가짜 리포트 (에이전트 성능 측정 아님)" in markdown


def test_bundle_discovery_rejects_holdout():
    import pytest

    from eval.run import bundle_paths

    with pytest.raises(ValueError, match="dev 또는 repro"):
        bundle_paths(None, "holdout")
