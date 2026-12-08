"""접수 → 검수 → 차단 → 고침 → 재검사 흐름을 화면에 보이는 것으로 확인한다. 키 없이 돈다."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.view import FIELD_LABEL

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app" / "streamlit_app.py"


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


def captions(at: AppTest) -> list[str]:
    return [c.value for c in at.caption]


def test_popeye_blocked_then_settings_fixed_is_releasable(recorded):
    at = check(open_sample("dev-sale-popeye"))
    assert not at.exception
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 1 · 경고 0 · 확인 불가 0"
    assert "[치명적]" in badges(at)
    assert {"30%", "10%"} <= shown_values(at)
    texts = [t.value for t in at.text]
    assert "「わんわんポップアイ」が30%OFF！" in texts
    assert "설정 › 판매 1 › 할인율" in texts
    assert "공지 · わんわんポップアイ/あなただけのセール · 할인율" in captions(at)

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
    assert {"水", "2025-05-06 (화)"} <= shown_values(at)
    assert "공지 · 応募期間 · 끝 요일" in captions(at)
    assert "기간: 2025-04-27 15:00 ~ 2025-05-06 23:59" in [t.value for t in at.text]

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
    # 어느 판매인지 정할 수 없는 쪽은 마크다운 기울임(*)이 되지 않게 ?로 쓴다
    assert "공지 · ?/? · 할인율" in captions(at)


def test_changing_sample_clears_report(recorded):
    at = check(open_sample("dev-sale-popeye"))
    assert at.error
    at.selectbox(key="sample").select("dev-sale-two-rates").run()
    assert not at.error and not at.success
    assert "저장된 응답" in badges(at)


def test_korean_weekday_fixed_in_notice_is_releasable(recorded):
    at = open_sample("dev-ko-weekday")
    assert (
        "[한국어] 겨울 사진 공모전 (dev-ko-weekday)"
        in at.selectbox(key="sample").options
    )
    assert not [c for c in captions(at) if c.startswith("번역:")]
    check(at)
    [verdict] = at.error
    assert verdict.value.startswith("차단 · 치명적 1")
    assert {"금", "2026-12-24 (목)"} <= shown_values(at)
    assert "공지 · 응모 기간 · 끝 요일" in captions(at)

    [notice] = [t for t in at.text_area if t.label == "공지"]
    assert "12월 24일(금)" in notice.value
    notice.set_value(notice.value.replace("12월 24일(금)", "12월 24일(목)")).run()
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"


def test_japanese_sample_shows_translation_and_language(recorded):
    at = open_sample("dev-sale-popeye")
    assert (
        "[일본어] あなただけのセール (dev-sale-popeye)"
        in at.selectbox(key="sample").options
    )
    assert any(c.startswith("번역: 「당신만을 위한 세일」") for c in captions(at))


def test_first_screen_opens_on_korean_winter_sale(recorded):
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert at.selectbox(key="sample").value == "dev-ko-winter-sale"


def test_every_schema_field_has_a_screen_label():
    schema = json.loads(
        (ROOT / "goldset" / "bundle.schema.json").read_text(encoding="utf-8")
    )
    assert set(FIELD_LABEL) == set(schema["$defs"]["field"]["enum"])
