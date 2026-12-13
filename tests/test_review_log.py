"""검수 기록 파일(FR-22). 화면에서 검수하고, 처리를 고르고, 차단을 풀면 기록 폴더에 한 줄씩 JSONL로 남는다.

화면은 tests/test_app.py처럼 AppTest로 돌리고, 기록은 conftest의 review_log_dir 폴더에서 읽는다.
어느 시험도 실제로 호출하지 않는다.
"""

import json
import re
from pathlib import Path

import pytest
from stub_llm import groq_body, install_fake_groq
from test_app import ROOT, check, fill, open_sample, press, record
from test_app_limits import CLAIM_35, POPEYE_NOTICE, set_notice

# 줄마다 다른 값. 시각과 접속 표지, 검수 시간은 형식만 본다
VOLATILE = ("at", "session", "elapsed_seconds")
KST_SECONDS = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+09:00"
POPEYE_SIDES = [
    {
        "ref": "notice[わんわんポップアイ/あなただけのセール].discount_pct",
        "value": 30,
        "quote": "「わんわんポップアイ」が30%OFF！",
    },
    {
        "ref": "event_settings[わんわんポップアイ/あなただけのセール].discount_pct",
        "value": 10,
        "quote": "event_settings.sales[0].discount_pct",
    },
]


@pytest.fixture
def recorded(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "recorded")


def lines(folder: Path) -> list[dict]:
    """기록 폴더의 줄을 쓴 순서대로 읽는다. 파일은 KST 날짜마다 하나다."""
    return [
        json.loads(line)
        for path in sorted(folder.glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def steady(line: dict) -> dict:
    """줄에서 시각, 접속 표지, 검수 시간을 뺀 나머지. 빼기 전에 그 셋의 형식을 본다."""
    assert re.fullmatch(KST_SECONDS, line["at"])
    assert re.fullmatch(r"[0-9a-f]{8}", line["session"])
    if "elapsed_seconds" in line:
        assert line["elapsed_seconds"] >= 0
    return {k: v for k, v in line.items() if k not in VOLATILE}


def check_line(**changed) -> dict:
    """검수 줄의 기준 모양. 묶음은 dev-ko-weekday이고, 저장된 응답(Groq)을 재생한 첫 검수다."""
    return {
        "kind": "check",
        "bundle_id": "dev-ko-weekday",
        "event_name": "겨울 사진 공모전",
        "verdict": "blocked",
        "critical": 1,
        "warning": 0,
        "unverifiable": 0,
        "mode": "recorded",
        "model": "openai/gpt-oss-120b",
        "live_calls": 0,
        "recheck": False,
        "changed": [],
        "edited": [],
        "edited_values": {},
    } | changed


def notice_box(at):
    [notice] = [t for t in at.text_area if t.label == "공지"]
    return notice


def fix_weekday(at):
    """dev-ko-weekday 공지의 틀린 요일을 고친다. 고친 공지 글을 돌려준다."""
    fixed = notice_box(at).value.replace("12월 24일(금)", "12월 24일(목)")
    notice_box(at).set_value(fixed).run()
    return fixed


def test_each_check_appends_a_line_and_marks_recheck_with_edited_wording(
    recorded, review_log_dir
):
    """검수마다 한 줄. 판정, 판정별 수, 호출 방식과 모델, 고친 문구로 다시 검수했는지가 남는다."""
    at = check(open_sample("dev-ko-weekday"))
    [first] = lines(review_log_dir)
    assert steady(first) == check_line()
    # 파일 이름은 검수한 날(KST)이다
    assert [p.name for p in review_log_dir.iterdir()] == [f"{first['at'][:10]}.jsonl"]

    fixed = fix_weekday(at)
    check(at)
    [verdict] = at.success
    assert verdict.value == "차단 → 출고 가능"
    first, second = lines(review_log_dir)
    # 앞 검수에서 공지를 고쳐 다시 검수했고(changed), 샘플과 다른 공지 글이 남아 묶음을 다시 만들 수 있다
    assert steady(second) == check_line(
        verdict="releasable",
        critical=0,
        recheck=True,
        changed=["notice"],
        edited=["notice"],
        edited_values={"notice": {"ko": fixed}},
    )
    assert second["session"] == first["session"]


def test_checking_again_without_changes_is_not_a_fixed_wording_recheck(
    recorded, review_log_dir
):
    """고친 공지로 처음 검수한 뒤 아무것도 안 바꾸고 또 누르면, 다시 검수지만 앞 검수에서 바뀐 곳은 없다."""
    at = open_sample("dev-ko-weekday")
    fix_weekday(at)
    check(check(at))
    first, second = (steady(line) for line in lines(review_log_dir))
    brief = ("recheck", "changed", "edited")
    assert [{k: line[k] for k in brief} for line in (first, second)] == [
        {"recheck": False, "changed": [], "edited": ["notice"]},
        {"recheck": True, "changed": [], "edited": ["notice"]},
    ]


def test_recheck_counts_checks_before_a_refusal_or_a_sample_switch(
    recorded, review_log_dir
):
    """길이 초과로 리포트가 비거나 다른 샘플에 다녀와도, 이 접속에서 앞서 검수한 같은 묶음과 견준다."""
    at = check(open_sample("dev-ko-weekday"))
    original = notice_box(at).value
    notice_box(at).set_value(original + "가" * 2100).run()
    check(at)
    [refusal] = at.error
    assert "2,000자를 넘는 문구는 검수하지 않아요" in refusal.value
    notice_box(at).set_value(original).run()
    fix_weekday(at)
    check(at)

    at.radio(key="sample").set_value("dev-sale-popeye").run()
    at.radio(key="sample").set_value("dev-ko-weekday").run()
    check(at)

    brief = ("bundle_id", "verdict", "recheck", "changed", "edited")
    assert [{k: line[k] for k in brief} for line in lines(review_log_dir)] == [
        {
            "bundle_id": "dev-ko-weekday",
            "verdict": "blocked",
            "recheck": False,
            "changed": [],
            "edited": [],
        },
        # 길이 초과로 검수하지 않은 것은 남지 않는다. 고친 공지는 첫 검수와 견준다
        {
            "bundle_id": "dev-ko-weekday",
            "verdict": "releasable",
            "recheck": True,
            "changed": ["notice"],
            "edited": ["notice"],
        },
        # 샘플을 바꾸면 고친 문구가 처음으로 돌아가므로, 바로 앞 검수의 고친 공지에서 바뀐 셈이다
        {
            "bundle_id": "dev-ko-weekday",
            "verdict": "blocked",
            "recheck": True,
            "changed": ["notice"],
            "edited": [],
        },
    ]


def test_choices_append_lines_and_dismissal_is_a_goldset_candidate(
    recorded, review_log_dir
):
    """처리마다 한 줄. 오탐으로 기각한 줄만 정답 세트 후보다. 사유가 없어 거절된 처리는 남지 않는다."""
    at = check(open_sample("dev-sale-popeye"))
    press(at, "오탐으로 기각한다")
    assert at.warning
    assert len(lines(review_log_dir)) == 1

    fill(at, "기각 사유", "공지의 30%가 맞고 설정은 다른 세일 값")
    press(at, "오탐으로 기각한다")
    press(at, "설정을 고친다")
    checked, dismissed, fixing = lines(review_log_dir)
    assert steady(checked)["verdict"] == "blocked"
    [target] = {row["대상"] for row in record(at)}
    # 검사 방법(method)과 단계(stage), 검사가 댄 이유가 남아 LLM 추출이 틀린 오탐인지 가를 수 있다
    assert steady(dismissed) == {
        "kind": "decision",
        "bundle_id": "dev-sale-popeye",
        "choice": "dismiss",
        "check": "discount",
        "status": "critical",
        "method": "llm",
        "stage": "compare",
        "finding_reason": "공지는 30%, 설정은 10%",
        "target": target,
        "sides": POPEYE_SIDES,
        "reason": "공지의 30%가 맞고 설정은 다른 세일 값",
        "who": "데모 담당자",
        "goldset_candidate": True,
    }
    # 기각을 뒤집은 줄은 같은 근거 행(target)으로 남는다. 같은 접속, 묶음, 근거 행의 마지막 줄이 지금 고른 처리다
    assert steady(fixing) == steady(dismissed) | {
        "choice": "fix_settings",
        "reason": "",
        "goldset_candidate": False,
    }

    # 설정을 고쳐 다시 검수하면 고친 곳이 설정으로 남는다
    [discount] = [n for n in at.number_input if "わんわんポップアイ" in n.label]
    discount.set_value(30).run()
    check(at)
    recheck = steady(lines(review_log_dir)[-1])
    assert {k: recheck[k] for k in ("verdict", "recheck", "changed", "edited")} == {
        "verdict": "releasable",
        "recheck": True,
        "changed": ["event_settings"],
        "edited": ["event_settings"],
    }
    [sale] = recheck["edited_values"]["event_settings"]["sales"]
    assert sale["discount_pct"] == 30


def test_unblock_appends_a_line_with_reason_and_who(recorded, review_log_dir):
    """차단 해제는 kind가 unblock이다. 코드 이름 표에서 release는 출고라서 쓰지 않는다."""
    at = check(open_sample("dev-sale-no-rate"))
    press(at, "사유를 적고 해제")
    assert at.warning
    assert len(lines(review_log_dir)) == 1

    fill(at, "담당자", "김검수")
    fill(at, "해제 사유", "운영팀에 할인율 20%를 확인함")
    press(at, "사유를 적고 해제")
    assert at.info
    checked, released = lines(review_log_dir)
    assert (checked["verdict"], checked["unverifiable"]) == ("blocked", 1)
    assert steady(released) == {
        "kind": "unblock",
        "bundle_id": "dev-sale-no-rate",
        "reason": "운영팀에 할인율 20%를 확인함",
        "who": "김검수",
    }
    assert released["session"] == checked["session"]


def test_demo_line_tells_replay_from_live_call(monkeypatch, review_log_dir):
    """데모(recorded_or_live)는 재생한 검수를 recorded로, 실제로 부른 검수를 live로 남긴다."""
    monkeypatch.setenv("LLM_MODE", "recorded_or_live")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    install_fake_groq(monkeypatch, (200, {}, groq_body([CLAIM_35])))
    at = check(open_sample("dev-sale-popeye"))
    check(set_notice(at, POPEYE_NOTICE.replace("30", "35")))
    replayed, called = (steady(line) for line in lines(review_log_dir))
    assert {k: replayed[k] for k in ("mode", "model", "live_calls", "edited")} == {
        "mode": "recorded",
        "model": "openai/gpt-oss-120b",
        "live_calls": 0,
        "edited": [],
    }
    assert {k: called[k] for k in ("mode", "model", "live_calls", "edited")} == {
        "mode": "live",
        "model": "openai/gpt-oss-120b",
        "live_calls": 1,
        "edited": ["notice"],
    }


def test_fake_failure_line_says_fake(monkeypatch, review_log_dir):
    monkeypatch.setenv("LLM_MODE", "fake")
    check(open_sample("dev-sale-popeye"))
    [line] = lines(review_log_dir)
    assert (line["mode"], line["verdict"], line["unverifiable"]) == (
        "fake",
        "blocked",
        1,
    )


def test_screen_keeps_going_when_the_log_cannot_be_written(
    recorded, monkeypatch, tmp_path
):
    """기록 폴더를 만들 수 없어도 검수, 처리, 해제가 화면에서 그대로 된다. 화면의 처리 기록 표도 그대로다."""
    blocker = tmp_path / "a-file-not-a-folder"
    blocker.write_text("폴더 자리에 파일이 있다", encoding="utf-8")
    monkeypatch.setenv("REVIEW_LOG_DIR", str(blocker / "review-log"))

    at = check(open_sample("dev-sale-popeye"))
    assert not at.exception
    [verdict] = at.error
    assert verdict.value.startswith("차단 · 치명적 1")
    fill(at, "기각 사유", "공지의 30%가 맞음")
    press(at, "오탐으로 기각한다")
    assert not at.exception
    [verdict] = at.info
    assert verdict.value.startswith("차단 → 해제됨")

    at.radio(key="sample").set_value("dev-sale-no-rate").run()
    check(at)
    fill(at, "해제 사유", "운영팀 확인")
    press(at, "사유를 적고 해제")
    assert not at.exception
    assert at.info
    assert [row["처리"] for row in record(at)] == ["오탐으로 기각한다", "차단 해제"]
    assert blocker.is_file()


def test_default_log_folder_is_kept_out_of_git(monkeypatch):
    """환경 변수가 없으면 저장소 맨 위의 review-log/에 쓰고, 그 폴더는 커밋되지 않는다."""
    from app.review_log import log_dir

    monkeypatch.delenv("REVIEW_LOG_DIR", raising=False)
    assert log_dir() == ROOT / "review-log"
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "review-log/" in ignored
