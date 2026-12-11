"""접수 → 검수 → 차단 → 고침 → 재검사 흐름을 화면에 보이는 것으로 확인한다. 키 없이 돈다."""

import json
import re
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agent import Finding, Side
from agent.check import CHECKS, COVERAGE, check_bundle, load_bundle
from agent.llm import LlmClient
from agent.report import SEVERITY
from app.limits import demo_llm
from app.view import (
    CHECK_LABEL,
    CHECK_SCOPE,
    FIELD_LABEL,
    PATH_LABEL,
    SCOPE_NOTE,
    SETTING_FIELDS,
    UNEDITED_SETTING_FIELDS,
    expected_line,
    load_expected,
    load_samples,
    quote_figure,
    scope_lines,
)
from eval import comparison
from tools.verify import bundle_paths

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app" / "streamlit_app.py"


@pytest.fixture
def recorded(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "recorded")


def open_sample(bundle_id: str) -> AppTest:
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    at.radio(key="sample").set_value(bundle_id).run()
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


def picked(at: AppTest) -> tuple[str, str]:
    """샘플 목록에서 고른 줄의 이름과 그 아래 줄."""
    sample = at.radio(key="sample")
    return sample.options[sample.index], sample.proto.captions[sample.index]


def test_bot_column_shows_check_scope_until_first_check(recorded):
    """검수 전 빈 검수 봇 칸에는 검사 범위가 있고, 검수하면 리포트로 바뀐다."""
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    shown = badges(at)
    assert all(line in shown for line in scope_lines())
    assert SCOPE_NOTE in shown

    check(at)
    assert at.error
    assert SCOPE_NOTE not in badges(at)


def test_check_scope_matches_each_check_method_and_severity(recorded):
    """검사 범위가 실제 검사와 같다. 검사를 더하거나 판정 방법이나 심각도가 바뀌면 여기서 잡는다.

    SCOPE_NOTE는 어긋나면 막는다고 말하고, 경고만 내는 검사는 이름으로 적는다. 경고만 내는 검사는
    검사가 대조하는 항목(COVERAGE)의 심각도(SEVERITY)로 정한다. 개발용 묶음의 경고도 그 검사에서만 난다.
    이름 대조는 경고 검사로 세지만 할인 판매의 이름은 치명적으로 낸다. 이 예외는 SCOPE_NOTE의 이름 문장으로 본다.
    """
    assert set(CHECK_SCOPE) == set(COVERAGE) == set(CHECK_LABEL)
    severities = {
        check: {SEVERITY[field] for shape in shapes for _, field in shape}
        for check, shapes in COVERAGE.items()
    }
    # 한 검사가 치명적과 경고를 섞어 내면 "어긋나도 막지 않는다"를 검사 이름으로 말할 수 없다.
    # 예외는 이름 대조다. SEVERITY는 경고지만 할인 판매의 이름은 agent/name.py가 치명적으로 올려서
    # 섞어 낸다. 그래서 SCOPE_NOTE는 이름을 경고로만 말하지 않고 할인 판매의 이름을 막는다고 따로 적는다
    assert all(len(levels) == 1 for levels in severities.values())
    assert "이름은 할인 판매의 이름이 한 글자 다르면 막고" in SCOPE_NOTE
    warning_only = {
        check for check, levels in severities.items() if levels == {"warning"}
    }
    named = {check for check, label in CHECK_LABEL.items() if label in SCOPE_NOTE}
    assert named == warning_only

    methods, warned = {}, set()
    samples = load_samples(ROOT / "goldset" / "dev")
    for bundle in samples.values():
        report = check_bundle(bundle, demo_llm(ROOT / "goldset" / "dev" / "responses"))
        for finding in report.findings:
            methods.setdefault(finding.check, set()).add(finding.method)
            if finding.status == "warning":
                warned.add(finding.check)
    assert methods == {name: {method} for name, (_, method) in CHECK_SCOPE.items()}
    assert warned <= warning_only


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
    # 할인율 1건과 이름 2건(「あなただけのセール」, 「わんわんポップアイ」)
    assert at.expander[-1].label == "일치 3건"


@pytest.mark.parametrize(
    ("bundle_id", "label", "values", "source", "place"),
    [
        (
            "dev-mock-r10-push-time",
            "PUSH 시각",
            {"12:00", "18:00"},
            "PUSH · ほたる夜市 · 시작 시각",
            "설정 › 기간 › 시작",
        ),
        (
            "dev-mock-r12-schedule",
            "일정",
            {"2027-03-15T15:00:00+09:00", "2027-04-15T15:00:00+09:00"},
            "공지 · 常設ガチャ · 일정",
            "설정 › 일정 1 › 시각",
        ),
        (
            "dev-mock-r13-audience",
            "발송 인원",
            {"20", "1200"},
            "발송 대상 · 任命メッセージ · 발송 인원",
            "발송 대상 › 인원",
        ),
    ],
)
def test_push_schedule_and_audience_rows_read_in_korean(
    recorded, bundle_id, label, values, source, place
):
    """PUSH 시각, 일정, 발송 인원의 근거 행. 설정과 발송 대상 쪽의 위치도 한국어로 보인다."""
    at = check(open_sample(bundle_id))
    assert not at.exception
    assert f"[치명적] **{label}**" in badges(at)
    assert values <= shown_values(at)
    assert source in captions(at)
    assert place in [t.value for t in at.text]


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


@pytest.mark.parametrize(
    ("bundle_id", "line"),
    [
        ("dev-ko-winter-sale", "기준: 차단 · 할인율 · 요일"),
        ("dev-ko-winter-sale-fixed", "기준: 출고 가능"),
        ("dev-sale-no-rate", "기준: 확인 불가"),
        ("dev-mock-r05-recipe", "기준: 출고 가능 · 경고 레시피 번호"),
        ("dev-mock-r11-tag", "기준: 차단 · 태그"),
    ],
)
def test_expected_line_names_verdict_and_checks(bundle_id, line):
    expected = load_expected(ROOT / "goldset" / "dev")
    assert expected_line(expected[bundle_id]) == line


def test_cost_line_marks_recorded_replay(recorded):
    at = check(open_sample("dev-sale-popeye"))
    [line] = [c for c in captions(at) if "검수 시간" in c]
    assert re.fullmatch(
        r"저장된 응답 재생 · 검수 시간 \d+\.\d\d초 · LLM 호출 1회 · 토큰 [1-9][\d,]*",
        line,
    )


def test_fake_failure_blocks_with_unverifiable_card(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "fake")
    at = open_sample("dev-sale-popeye")
    assert any("가짜 실패" in c for c in captions(at))
    check(at)
    [verdict] = at.error
    assert "확인 불가 1" in verdict.value
    # 재생이 아니면 재생 표시가 없다
    [line] = [c for c in captions(at) if "검수 시간" in c]
    assert line.startswith("검수 시간 ") and line.endswith("LLM 호출 1회 · 토큰 0")
    assert "[확인 불가]" in badges(at)
    # 어느 판매인지 정할 수 없는 쪽은 마크다운 기울임(*)이 되지 않게 ?로 쓴다
    assert "공지 · ?/? · 할인율" in captions(at)


@pytest.mark.parametrize(
    ("provider", "model", "quote"),
    [
        (None, "openai/gpt-oss-120b", "「わんわんポップアイ」が30%OFF！"),
        (
            "claude",
            "claude-sonnet-5-5",
            "「あなただけのセール」で「わんわんポップアイ」が30%OFF！",
        ),
    ],
)
def test_demo_replays_groq_by_default_and_claude_as_backup(
    monkeypatch, provider, model, quote
):
    """Secrets 없는 데모는 Groq 응답을, LLM_PROVIDER=claude면 Sonnet 응답을 실제 호출 없이 재생한다."""
    for name in ("LLM_MODE", "LLM_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    if provider:
        monkeypatch.setenv("LLM_PROVIDER", provider)
    at = check(open_sample("dev-sale-popeye"))
    assert f"샘플 데이터 · 저장된 응답 · {model}" in captions(at)
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 1 · 경고 0 · 확인 불가 0"
    assert quote in [t.value for t in at.text]
    [line] = [c for c in captions(at) if "검수 시간" in c]
    assert line.startswith("저장된 응답 재생 · ") and "LLM 호출 1회 · " in line


def test_changing_sample_clears_report(recorded):
    at = check(open_sample("dev-sale-popeye"))
    assert at.error
    at.radio(key="sample").set_value("dev-sale-two-rates").run()
    assert not at.error and not at.success
    assert any("저장된 응답" in c for c in captions(at))


def test_korean_weekday_fixed_in_notice_is_releasable(recorded):
    at = open_sample("dev-ko-weekday")
    assert picked(at) == (
        "겨울 사진 공모전 `dev-ko-weekday`",
        "한국어 · 기준: 차단 · 요일",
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


@pytest.mark.parametrize(
    ("bundle_id", "label", "values", "caption", "positions"),
    [
        (
            "dev-mock-r04-price",
            "**정가**",
            {"1500", "300"},
            "아이템 정보 · こもれびハンモック · 정가",
            {"설정 › 가격 1 › 가격", "아이템 정보 1 › 정가"},
        ),
        (
            "dev-mock-r07-replica",
            "**레플리카**",
            {"가능", "불가"},
            "아이템 정보 · しずくの和傘 · 레플리카",
            {"설정 › 아이템 1 › 레플리카 허용", "아이템 정보 1 › 레플리카"},
        ),
    ],
    ids=["price", "replica"],
)
def test_item_info_incident_shows_critical_card(
    recorded, bundle_id, label, values, caption, positions
):
    at = check(open_sample(bundle_id))
    [verdict] = at.error
    assert verdict.value.startswith("차단 · 치명적 1")
    assert label in badges(at)
    assert values <= shown_values(at)
    assert caption in captions(at)
    # 두 쪽 모두 묶음 안의 원본 자리를 적는다
    assert positions <= {t.value for t in at.text}


def test_price_setting_fixed_in_intake_is_releasable(recorded):
    at = check(open_sample("dev-mock-r04-price"))
    assert at.error
    assert "기준: 차단 · 정가" in captions(at)
    [price] = [n for n in at.number_input if n.label == "こもれびハンモック 판매가"]
    assert price.value == 1500
    price.set_value(300).run()
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"
    # 기준 답안은 고치기 전 샘플의 답이라고 밝힌다
    assert "기준: 차단 · 정가 (고치기 전 샘플의 답이에요)" in captions(at)


def test_replica_setting_fixed_in_intake_is_releasable(recorded):
    at = check(open_sample("dev-mock-r07-replica"))
    assert at.error
    [allowed] = [c for c in at.checkbox if c.label == "しずくの和傘 레플리카 허용"]
    assert allowed.value is True
    allowed.uncheck().run()
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"


def test_entry_form_period_fixed_in_settings_is_releasable(recorded):
    at = check(open_sample("dev-mock-r09-form-period"))
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 2 · 경고 0 · 확인 불가 0"
    assert "[치명적] **기간**" in badges(at)
    assert {"2027-07-02 (금)", "2027-07-12 (월)"} <= shown_values(at)
    assert "응모 폼 · 応募期間 · 시작 날짜" in captions(at)
    assert "설정 › 기간 › 시작" in [t.value for t in at.text]

    # 설정의 기간을 응모 폼에 맞춰 앞당기면 공지의 기간도 그 안이라 출고 가능이다
    [start] = [d for d in at.date_input if d.label == "기간 시작 날짜"]
    assert start.value == date(2027, 7, 12)
    start.set_value(date(2027, 7, 2)).run()
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"


def test_item_info_shown_read_only_in_intake(recorded):
    at = open_sample("dev-mock-r07-replica")
    [info] = [e for e in at.expander if e.label == "아이템 정보 1개"]
    assert [t.value for t in info.text] == ["しずくの和傘 (item-30988) · 레플리카 불가"]
    # 읽기 전용이라 칸 안에 입력 위젯이 없다
    assert not info.text_input and not info.number_input and not info.checkbox


def test_every_source_path_reads_in_korean():
    """검사가 적는 설정·아이템 정보·발송 대상 안의 경로는 칸마다 한국어 이름표가 있다.

    없으면 근거 행의 원본 위치에 영어 칸 이름(condition)이 그대로 보인다.
    """
    names = set()
    for _, path in bundle_paths():
        llm = LlmClient("recorded", path.parent / "responses")
        for finding in check_bundle(load_bundle(path), llm).findings:
            for side in finding.sides:
                if side.quote and side.ref.startswith(
                    ("event_settings[", "item_info[", "audience_summary[")
                ):
                    names |= {part.partition("[")[0] for part in side.quote.split(".")}
    assert names - set(PATH_LABEL) - set(FIELD_LABEL) == set()


def test_every_checked_setting_has_an_intake_control():
    """검사가 대조하는 설정 항목마다 접수에 고칠 칸이 있다.

    없으면 그 근거 행에서 "설정을 고친다"를 골라도 고칠 곳이 없다. 새 검사가 설정 항목을
    대조하면 SETTING_FIELDS에 칸을 더할 때까지 이 시험이 실패한다.
    """
    checked = {
        field
        for shapes in COVERAGE.values()
        for shape in shapes
        for doc, field in shape
        if doc == "event_settings"
    }
    assert checked - UNEDITED_SETTING_FIELDS == set(SETTING_FIELDS)


def test_japanese_sample_shows_translation_and_language(recorded):
    at = open_sample("dev-sale-popeye")
    assert picked(at) == (
        "あなただけのセール `dev-sale-popeye`",
        "일본어 · 기준: 차단 · 할인율",
    )
    assert any(c.startswith("번역: 「당신만을 위한 세일」") for c in captions(at))


def test_edited_notice_hides_stale_translation(recorded):
    at = open_sample("dev-sale-popeye")
    [notice] = [t for t in at.text_area if t.label == "공지"]
    original = notice.value
    notice.set_value(original.replace("30%OFF", "10%OFF")).run()
    assert not [c for c in captions(at) if c.startswith("번역:")]

    [notice] = [t for t in at.text_area if t.label == "공지"]
    notice.set_value(original).run()
    assert any(c.startswith("번역: 「당신만을 위한 세일」") for c in captions(at))


def test_samples_with_the_same_event_name_are_told_apart(recorded):
    """목록은 보이는 이름으로 고른 것을 가린다. 행사 이름이 같은 묶음(겨울맞이 감사 세일 넷)도 저마다 골라진다."""
    for bundle_id in (
        "dev-ko-winter-sale-fixed",
        "dev-ko-no-rate",
        "dev-ko-winter-sale",
    ):
        at = open_sample(bundle_id)
        assert at.radio(key="sample").value == bundle_id
        assert picked(at)[0] == f"겨울맞이 감사 세일 `{bundle_id}`"


def test_first_screen_opens_on_korean_winter_sale(recorded):
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert at.radio(key="sample").value == "dev-ko-winter-sale"
    # 목록 칸은 몇 줄만 보인다(폰 세 줄, 1280×720 네 줄 남짓). 처음 고른 샘플이 첫 화면에 보이게 맨 위에 둔다
    assert at.radio(key="sample").index == 0


def test_every_schema_field_has_a_screen_label():
    schema = json.loads(
        (ROOT / "goldset" / "bundle.schema.json").read_text(encoding="utf-8")
    )
    assert set(FIELD_LABEL) == set(schema["$defs"]["field"]["enum"])


def press(at: AppTest, label: str) -> AppTest:
    [button] = [b for b in at.button if b.label == label]
    return button.click().run()


def fill(at: AppTest, label: str, text: str) -> AppTest:
    [field] = [t for t in at.text_input if t.label == label]
    return field.input(text).run()


def record(at: AppTest) -> list[dict]:
    """처리 기록 표의 줄. 표가 없으면 빈 목록이다."""
    tables = [t.value for t in at.table if "처리" in t.value.columns]
    return tables[0].to_dict("records") if tables else []


def flow(at: AppTest) -> str:
    return next(m.value for m in at.markdown if "① 묶음 접수" in m.value)


def test_scene1_fix_settings_then_recheck_is_releasable(recorded):
    at = open_sample("dev-sale-popeye")
    assert ":blue-badge[① 묶음 접수]" in flow(at)
    check(at)
    assert ":orange-badge[③ 담당자가 고치거나 사유를 적고 해제]" in flow(at)
    [verdict] = at.error
    assert verdict.value.startswith("차단 · 치명적 1")

    assert not at.session_state["evidence"]
    press(at, "설정을 고친다")
    assert "위 근거 보기에서 설정을 고치고 검수를 다시 눌러 주세요." in badges(at)
    # 고칠 칸이 든 근거 보기가 펴진다
    assert at.session_state["evidence"]
    [verdict] = at.error
    assert verdict.value.startswith("차단")
    [row] = record(at)
    assert (row["묶음"], row["처리"], row["담당자"]) == (
        "dev-sale-popeye",
        "설정을 고친다",
        "데모 담당자",
    )

    [discount] = [n for n in at.number_input if "わんわんポップアイ" in n.label]
    discount.set_value(30).run()
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"
    assert ":green-badge[③" in flow(at)
    assert len(record(at)) == 1


def test_dismiss_needs_reason_then_unblocks(recorded):
    at = check(open_sample("dev-sale-popeye"))
    press(at, "오탐으로 기각한다")
    [refusal] = at.warning
    assert "사유" in refusal.value
    [verdict] = at.error
    assert verdict.value.startswith("차단")
    assert record(at) == []

    fill(at, "기각 사유", "공지의 30%가 맞고 설정은 다른 세일 값")
    press(at, "오탐으로 기각한다")
    assert not at.warning and not at.error
    assert "[오탐으로 기각함]" in badges(at)
    assert "기각 사유: 공지의 30%가 맞고 설정은 다른 세일 값" in [
        t.value for t in at.text
    ]
    [verdict] = at.info
    assert verdict.value.startswith("차단 → 해제됨 · 치명적 1")
    [row] = record(at)
    assert row["처리"] == "오탐으로 기각한다"
    assert row["사유"] == "공지의 30%가 맞고 설정은 다른 세일 값"
    assert "わんわんポップアイ" in row["대상"]


def place(at: AppTest, node) -> tuple[int, ...] | None:
    """화면 나무에서 node가 놓인 자리(칸마다 몇째인지). 자리가 바뀌면 브라우저는 그 칸을 새로 그린다."""

    def walk(block, path):
        for index, child in getattr(block, "children", {}).items():
            if child is node:
                return (*path, index)
            if (found := walk(child, (*path, index))) is not None:
                return found
        return None

    return walk(at.main, ())


@pytest.mark.parametrize(
    "label, reason",
    [
        ("문구를 고친다", ""),
        ("설정을 고친다", ""),
        ("오탐으로 기각한다", "공지의 30%가 맞음"),
    ],
)
def test_handling_stays_in_place_after_a_choice(recorded, label, reason):
    """처리를 고른 뒤에도 사유 칸과 버튼 셋이 같은 자리에 남는다. 자리가 밀리면 브라우저가 다시 그려서
    Enter로 누른 버튼의 키보드 초점이 사라진다(#121). 고른 처리는 그 위에 늘 있는 칸에 나온다."""
    at = check(open_sample("dev-sale-popeye"))
    fields = [*at.text_input, *at.button]
    before = {
        field.key: place(at, field) for field in fields if ":" in (field.key or "")
    }
    assert len(before) == 4
    if reason:
        fill(at, "기각 사유", reason)
    press(at, label)
    after = {field.key: place(at, field) for field in [*at.text_input, *at.button]}
    assert {key: after[key] for key in before} == before
    assert not at.warning


def test_scene2_unverifiable_released_with_reason(recorded):
    at = check(open_sample("dev-sale-no-rate"))
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 0 · 경고 0 · 확인 불가 1"
    # 확인 불가 행에는 처리 버튼 셋도 고칠 곳도 없다. 봇은 대조하지 못해 막았다고 말한다
    assert not [b for b in at.button if b.label == "오탐으로 기각한다"]
    assert "확인 불가는 아래 차단 해제에서 사유를 적고 풀어요." in captions(at)
    assert not [t for t in at.text if t.value.startswith("고칠 곳은")]
    assert (
        "대조하지 못한 곳이 1군데라 막았어요. 확인한 뒤 사유를 적고 풀어 주세요."
        in shown_values(at)
    )

    press(at, "사유를 적고 해제")
    [refusal] = at.warning
    assert "사유" in refusal.value
    assert at.error and record(at) == []

    fill(at, "담당자", "김검수")
    fill(at, "해제 사유", "운영팀에 할인율 10%를 확인함")
    press(at, "사유를 적고 해제")
    assert not at.error and not at.warning
    [verdict] = at.info
    assert verdict.value == "차단 → 해제됨 · 치명적 0 · 경고 0 · 확인 불가 1"
    assert "담당자가 사유를 적고 차단을 풀었어요." in shown_values(at)
    assert not [b for b in at.button if b.label == "사유를 적고 해제"]
    [row] = record(at)
    assert row["묶음"] == "dev-sale-no-rate"
    assert (row["처리"], row["사유"], row["담당자"]) == (
        "차단 해제",
        "운영팀에 할인율 10%를 확인함",
        "김검수",
    )
    assert re.fullmatch(r"\d\d-\d\d \d\d:\d\d:\d\d", row["시각(KST)"])


def test_recheck_clears_release_but_keeps_record(recorded):
    at = check(open_sample("dev-sale-no-rate"))
    fill(at, "해제 사유", "운영팀 확인")
    press(at, "사유를 적고 해제")
    assert at.info
    check(at)
    [verdict] = at.error
    assert verdict.value.startswith("차단")
    assert len(record(at)) == 1


@pytest.mark.parametrize(
    ("bundle_id", "line"),
    [
        (
            "dev-sale-popeye",
            (
                "고칠 곳은 공지 문구 “「わんわんポップアイ」が30%OFF！” 또는 설정 › 판매 1 › 할인율 "
                "가운데 틀린 쪽이에요. 어느 쪽이 맞는지는 담당자가 골라 주세요."
            ),
        ),
        (
            "dev-ko-weekday",
            (
                "고칠 곳은 공지 문구 “12월 24일(금)”이에요. 그 안의 끝 요일과 끝 날짜 가운데 "
                "어느 쪽이 맞는지는 담당자가 골라 주세요."
            ),
        ),
        (
            "dev-mock-r08-vip-perk",
            (
                "고칠 곳은 공지 문구 “■VIP特典 ・限定アバターフレーム ・専用ラウンジへの入室” 또는 "
                "이전 공지 “■VIP特典 ・限定アバターフレーム ・ログインボーナス2倍 ・専用ラウンジへの入室” "
                "가운데 틀린 쪽이에요. 어느 쪽이 맞는지는 담당자가 골라 주세요."
            ),
        ),
    ],
    ids=["two-places", "one-place", "previous-notice"],
)
def test_card_names_where_to_fix_without_picking_a_side(recorded, bundle_id, line):
    """고칠 곳은 두 쪽을 다 적고, 어느 쪽이 맞는지는 담당자에게 맡긴다(FR-15)."""
    at = check(open_sample(bundle_id))
    assert (
        "이대로 내보내면 안 되는 곳이 1군데예요. 번호마다 고칠 곳을 적었어요."
        in shown_values(at)
    )
    assert line in [t.value for t in at.text]


def test_recheck_folds_earlier_rounds_and_keeps_one_verdict(recorded):
    """다시 검수하면 지난 검수는 접히고, 판정 줄은 지금 것 하나만 대화 맨 위에 남는다."""
    at = check(open_sample("dev-sale-popeye"))
    assert not [e for e in at.expander if e.label.startswith("지난 검수")]
    press(at, "설정을 고친다")
    check(at)
    [discount] = [n for n in at.number_input if "わんわんポップアイ" in n.label]
    discount.set_value(30).run()
    check(at)

    assert not at.error
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"
    assert "앞서 막았던 곳이 이제 모두 맞아요. 내보내도 돼요." in shown_values(at)
    [fold] = [e for e in at.expander if e.label.startswith("지난 검수")]
    assert fold.label == "지난 검수 2회 보기"
    past_verdict = "**차단 · 치명적 1 · 경고 0 · 확인 불가 0**"
    past_card = ":red-badge[치명적] 할인율 · 30% ≠ 10%"
    # 차례마다 검수 봇 줄, 판정 줄, 근거 행 한 줄씩. 처리가 있었던 첫 차례에는 담당자 줄이 붙는다
    assert [m.value for m in fold.markdown] == [
        "**검수 봇**",
        past_verdict,
        past_card,
        "**담당자**",
        "**검수 봇**",
        past_verdict,
        past_card,
    ]
    # 접수 줄과 검수 봇 줄에는 그 차례를 검수한 시각이 붙는다
    assert [bool(re.fullmatch(r"`\d\d:\d\d`", c.value)) for c in fold.caption] == [
        True
    ] * 4
    assert [t.value for t in fold.text] == [
        "「あなただけのセール」 묶음을 접수했어요.",
        "할인율 · 공지 · わんわんポップアイ/あなただけのセール · 할인율 · 설정을 고친다",
        "「あなただけのセール」 묶음을 다시 접수했어요.",
    ]
    assert "「あなただけのセール」 묶음을 다시 접수했어요." in [
        t.value for t in at.text
    ]

    at.radio(key="sample").set_value("dev-sale-two-rates").run()
    assert not [e for e in at.expander if e.label.startswith("지난 검수")]


def test_thread_head_names_the_bundle_and_its_state(recorded):
    """대화 머리에는 고른 묶음의 행사 이름과 지금 상태가 있다. 검수 전 → 차단 → 해제됨으로 바뀐다."""
    at = open_sample("dev-sale-no-rate")
    assert "「春のセール」" in [h.value for h in at.header]
    assert "검수 전" in shown_values(at)

    check(at)
    assert "차단" in shown_values(at)
    assert "검수 봇" in shown_values(at)
    # 접수 줄과 검수 봇 줄에 같은 검수 시각이 고정폭 글자로 붙는다
    times = [c for c in captions(at) if re.fullmatch(r"`\d\d:\d\d`", c)]
    assert len(times) == 2 and times[0] == times[1]

    fill(at, "해제 사유", "운영팀에 할인율 10%를 확인함")
    press(at, "사유를 적고 해제")
    assert "해제됨" in shown_values(at)
    assert "차단" not in shown_values(at)


def quote(at: AppTest) -> str:
    """판정 아래의 문구 인용(HTML). 없으면 빈 글이다."""
    return next((m.value for m in at.markdown if m.value.startswith("<figure>")), "")


def test_quote_marks_card_values_in_the_checked_wording(recorded):
    """판정 아래 문구 인용: 근거 행이 가리키는 공지 줄을 원문 순서로 두고, 어긋난 값에 표시와 행 번호를 단다.
    번호는 근거 행 왼쪽 여백의 01, 02와 같고, 번호 바로 뒤에 그 행의 머리가 온다.
    인용은 검수한 원문이라 문구를 고쳐도 다시 검수하기 전까지 그대로다."""
    at = check(open_sample("dev-ko-winter-sale"))
    assert quote(at) == (
        "<figure><figcaption>공지 문구</figcaption><blockquote>"
        "<p>이벤트 기간: 2026년 12월 18일(금) 15:00 ~ 12월 25일"
        '<mark class="critical">(목)<sup aria-hidden="true">2</sup></mark> 23:59</p>'
        '<p>- 「반짝반짝 눈꽃 장갑」 <mark class="critical">30%<sup aria-hidden="true">1</sup>'
        "</mark> 할인</p></blockquote></figure>"
    )
    shown = [m.value for m in at.markdown]
    assert [(v, shown[i + 1]) for i, v in enumerate(shown) if v.startswith("`0")] == [
        ("`01`", ":red-badge[치명적] **할인율** · LLM이 뽑고 코드가 대조"),
        ("`02`", ":red-badge[치명적] **요일** · 코드로 판정"),
    ]

    [notice] = [t for t in at.text_area if t.label == "공지"]
    notice.set_value(notice.value.replace("23:59", "23:59까지")).run()
    assert "까지" not in quote(at)
    check(at)
    assert '(목)<sup aria-hidden="true">' in quote(at)
    assert "23:59까지</p>" in quote(at)


def test_quote_escapes_wording_and_keeps_excerpts_it_cannot_find():
    """원문은 이스케이프한다. 두 근거 행이 같은 곳을 가리키면 표시 하나에 번호를 함께 달고,
    값을 못 찾으면 조각 전체에, 원문에 없는 조각(이어 붙인 조각)은 원문 줄 뒤에 따로 둔다."""
    bundle = {
        "lang": "ko",
        "wording": {"notice": {"ko": "안내\n<b>30%</b> & 할인\n끝"}},
    }
    setting = Side(
        "event_settings[가].discount_pct", 10, "event_settings.sales[0].discount_pct"
    )
    numbered = [
        Finding(
            "discount",
            "critical",
            (Side("notice[가].discount_pct", 30, "<b>30%</b> & 할인"), setting),
            "",
            "llm",
            "compare",
        ),
        Finding(
            "discount",
            "unverifiable",
            (Side("notice[가].discount_pct", None, "<b>30%</b> & 할인"), setting),
            "",
            "llm",
            "extract",
        ),
        Finding(
            "discount",
            "unverifiable",
            (Side("notice[나].discount_pct", None, "안내 / 끝"), setting),
            "",
            "llm",
            "extract",
        ),
    ]
    assert quote_figure(numbered, bundle) == (
        "<figure><figcaption>공지 문구</figcaption><blockquote>"
        '<p>&lt;b&gt;<mark class="critical">30%<sup aria-hidden="true">1,2</sup></mark>'
        "&lt;/b&gt; &amp; 할인</p>"
        '<p><mark class="unverifiable">안내 / 끝<sup aria-hidden="true">3</sup></mark></p>'
        "</blockquote></figure>"
    )
    assert quote_figure(numbered[:0], bundle) is None


def test_comparison_tab_shows_unmeasured(recorded):
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert [t.label for t in at.tabs] == ["검수", "비교표"]
    [table] = [t.value for t in at.table if "방법" in t.value.columns]
    assert list(table["방법"]) == [
        "사람",
        "공지만 LLM에 붙여 넣기",
        "묶음 전체를 LLM에 붙여 넣기",
        "에이전트",
    ]
    cells = table.drop(columns="방법")
    assert list(cells.columns) == [
        "재현 13 중 잡은 수",
        "정상 10 중 잘못 막은 수",
        "확인 불가 3 중 출고 가능으로 낸 수",
        "묶음당 시간",
    ]
    assert (cells == "미측정").all().all()


def test_comparison_tab_fills_cells_from_the_numbers_file(
    recorded, tmp_path, monkeypatch
):
    """12/12에 채점 명령이 쓴 수치 파일을 읽어 칸을 채운다. 없는 방법은 미측정으로 남는다."""
    path = tmp_path / "comparison.json"
    comparison.set_row(
        path,
        "묶음 전체를 LLM에 붙여 넣기",
        ["4", "2", "0", "중앙값 12.0초, 가장 긴 30.0초"],
        model="claude-fable-5-2",
        note="2026-12-12, 실행 paste-fable",
    )
    comparison.set_row(
        path,
        "에이전트",
        ["12", "0", "0", "가장 긴 41.2초"],
        model="claude-sonnet-5-5",
        note="마지막 평가 2026-12-12-a1",
    )
    monkeypatch.setenv("COMPARISON_FILE", str(path))

    at = AppTest.from_file(str(APP), default_timeout=30).run()
    [table] = [t.value for t in at.table if "방법" in t.value.columns]
    assert list(table["방법"]) == [
        "사람",
        "공지만 LLM에 붙여 넣기",
        "묶음 전체를 LLM에 붙여 넣기 (claude-fable-5-2)",
        "에이전트 (claude-sonnet-5-5)",
    ]
    agent = table[table["방법"] == "에이전트 (claude-sonnet-5-5)"].iloc[0]
    assert list(agent.drop("방법")) == ["12", "0", "0", "가장 긴 41.2초"]
    assert (table[table["방법"] == "사람"].drop(columns="방법") == "미측정").all().all()
    assert any("마지막 평가 2026-12-12-a1" in c for c in captions(at))
    # 시연 장면 3에서 심사자가 표와 함께 읽는 조건 차이
    assert (
        "LLM 붙여 넣기와 사람은 심각도를 보지 않았고, "
        "에이전트는 심각도까지 맞아야 잡은 것으로 쳤어요."
    ) in captions(at)


def test_check_crash_shows_unverifiable_card_and_screen_keeps_going(
    recorded, monkeypatch
):
    """검사 하나가 예상하지 못한 예외를 내도 화면은 멈추지 않는다. 그 검사를 확인 불가로 보이고 차단한다(NFR-06)."""

    def boom(bundle, llm):
        raise KeyError("開催期間")

    monkeypatch.setitem(CHECKS, "weekday", boom)
    at = check(open_sample("dev-sale-popeye"))
    assert not at.exception
    [verdict] = at.error
    assert verdict.value == "차단 · 치명적 1 · 경고 0 · 확인 불가 1"
    reasons = [t.value for t in at.text if t.value.startswith("이유: ")]
    assert any("KeyError" in r and "開催期間" in r for r in reasons)
