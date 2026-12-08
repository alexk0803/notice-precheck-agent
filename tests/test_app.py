"""접수 → 검수 → 차단 → 고침 → 재검사 흐름을 화면에 보이는 것으로 확인한다. 키 없이 돈다."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "app" / "streamlit_app.py"


@pytest.fixture
def recorded(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "recorded")


def open_sample(bundle_id: str) -> AppTest:
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    at.selectbox(key="sample").select(bundle_id).run()
    return at


def check(at: AppTest) -> AppTest:
    [button] = [b for b in at.button if b.label == "검수"]
    return button.click().run()


def shown_values(at: AppTest) -> set[str]:
    return {m.value.strip("*") for m in at.markdown}


def badges(at: AppTest) -> str:
    return " ".join(m.value for m in at.markdown)


def test_popeye_blocked_then_settings_fixed_is_releasable(recorded):
    at = check(open_sample("dev-sale-popeye"))
    assert not at.exception
    [verdict] = at.error
    assert verdict.value.startswith("차단")
    assert "치명적 1" in verdict.value
    assert "[치명적]" in badges(at)
    assert {"30", "10"} <= shown_values(at)
    assert "「わんわんポップアイ」が30%OFF！" in [t.value for t in at.text]

    [discount] = [n for n in at.number_input if "わんわんポップアイ" in n.label]
    discount.set_value(30).run()
    check(at)
    assert not at.error
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"
    assert at.expander[-1].label == "일치 1건"


def test_weekday_fixed_in_notice_is_releasable(recorded):
    at = check(open_sample("dev-weekday-model-boshu"))
    [verdict] = at.error
    assert verdict.value.startswith("차단")
    assert "치명적 1" in verdict.value
    assert "[치명적] **요일**" in badges(at)

    [notice] = [t for t in at.text_area if t.label == "공지"]
    assert "5/6(水)" in notice.value
    notice.set_value(notice.value.replace("5/6(水)", "5/6(火)")).run()
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"


def test_fake_failure_blocks_with_unverifiable_card(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "fake")
    at = open_sample("dev-sale-popeye")
    assert "가짜 실패" in badges(at)
    check(at)
    [verdict] = at.error
    assert "확인 불가 1" in verdict.value
    assert "[확인 불가]" in badges(at)


def test_changing_sample_clears_report(recorded):
    at = check(open_sample("dev-sale-popeye"))
    assert at.error
    at.selectbox(key="sample").select("dev-sale-two-rates").run()
    assert not at.error and not at.success
    assert "저장된 응답" in badges(at)
