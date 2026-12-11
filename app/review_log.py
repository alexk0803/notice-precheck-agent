"""검수 기록 파일(FR-22). 검수, 처리(FR-18), 차단 해제(FR-21)를 한 번에 한 줄씩 JSONL로 덧붙인다.

Streamlit을 부르지 않는다. 화면의 처리 기록 표는 이 접속 안에서만 보이고, 이 파일은 접속이 끝나도 남는다.

- 폴더는 환경 변수 REVIEW_LOG_DIR로 바꾼다. 없으면 저장소 맨 위의 review-log/이고, .gitignore에 들어 있다.
  화면(streamlit run)은 .env를 읽지 않으므로 띄우는 셸의 환경 변수나 Streamlit Secrets 맨 위에 둔다.
- 파일은 KST 날짜마다 하나다. review-log/2026-12-11.jsonl
- 줄의 kind는 check(검수), decision(처리), unblock(차단 해제)이다. 같은 접속의 줄은 session이 같다.
- 오탐으로 기각한 처리 줄은 goldset_candidate가 참이다. 같은 근거 행에서 나중에 다른 처리를 고른 줄이 있으면
  그 기각은 뒤집힌 것이다. 정답 세트에 넣을 사례는 구현 계획서 5.5의 방법으로 고른다.
- 기록을 못 쓰면 서버 로그에 경고만 남기고 넘어간다. 검수와 화면은 멈추지 않는다.
- Streamlit Community Cloud는 앱이 재시작하면 이 파일이 사라질 수 있다(구현 계획서 6.4).
"""

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from agent import Finding, LlmUsage, Report
from app.handling import Decision, Release

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR_VAR = "REVIEW_LOG_DIR"
DEFAULT_LOG_DIR = ROOT / "review-log"

# 한 서버의 여러 접속이 같은 파일에 덧붙이므로 한 줄씩 차례로 쓴다
_write_lock = threading.Lock()
logger = logging.getLogger(__name__)


def log_dir() -> Path:
    return Path(os.environ.get(LOG_DIR_VAR) or DEFAULT_LOG_DIR)


def call_mode(usage: LlmUsage) -> str:
    """이 검수가 실제로 쓴 호출 방식(fake, recorded, live). recorded_or_live는 실제로 부른 호출이
    하나라도 있으면 live, 저장된 응답만 재생했으면 recorded다."""
    if usage.mode == "recorded_or_live":
        return "live" if usage.live_calls else "recorded"
    return usage.mode


def changed_parts(before: dict, after: dict) -> list[str]:
    """같은 묶음의 두 판에서 달라진 곳. 문구(notice, entry_form, push)와 설정(event_settings)이다."""
    parts = [
        doc
        for doc, by_lang in after["wording"].items()
        if by_lang != before["wording"].get(doc)
    ]
    if after["event_settings"] != before["event_settings"]:
        parts.append("event_settings")
    return parts


def part_value(bundle: dict, part: str):
    """changed_parts가 돌려준 곳의 값. 문구는 언어별 글, 설정은 event_settings 전체다."""
    if part == "event_settings":
        return bundle["event_settings"]
    return bundle["wording"][part]


def check_line(
    report: Report,
    at: datetime,
    session: str,
    sample: dict,
    checked: dict,
    before: dict | None,
) -> dict:
    """검수 한 번. sample은 고치기 전 샘플, checked는 검수한 묶음이다.

    before는 이 접속에서 같은 묶음을 바로 앞에 검수한 판이고, 처음이면 None이다. 샘플을 바꿨다 돌아오거나
    문구 길이 초과로 리포트가 비어도 앞 검수로 센다.
    - recheck: 이 접속에서 같은 묶음을 앞서 검수했는지
    - changed: 그 앞 검수에서 달라진 곳. 고친 문구로 다시 검수했으면 여기에 문구가 있다
    - edited, edited_values: 샘플에서 달라진 곳과 그 값. 샘플 파일에 덮으면 검수한 묶음이 된다
    """
    statuses = [f.status for f in report.findings]
    edited = changed_parts(sample, checked)
    return {
        "kind": "check",
        "at": at.isoformat(timespec="seconds"),
        "session": session,
        "bundle_id": report.bundle_id,
        "event_name": checked["event_name"],
        "verdict": report.verdict,
        "critical": statuses.count("critical"),
        "warning": statuses.count("warning"),
        "unverifiable": statuses.count("unverifiable"),
        "mode": call_mode(report.llm),
        "model": report.llm.model,
        "live_calls": report.llm.live_calls,
        "elapsed_seconds": round(report.elapsed_seconds, 2),
        "recheck": before is not None,
        "changed": [] if before is None else changed_parts(before, checked),
        "edited": edited,
        "edited_values": {part: part_value(checked, part) for part in edited},
    }


def decision_line(
    at: datetime,
    session: str,
    bundle_id: str,
    finding: Finding,
    decision: Decision,
    target: str,
    who: str,
) -> dict:
    """근거 행 하나에 고른 처리. target은 화면의 처리 기록 표 대상 칸과 같은 글이다.

    method, stage, finding_reason은 검사가 이 근거 행을 낸 방법, 단계, 이유다. 오탐이 LLM 추출에서
    났는지(method가 llm) 코드 대조에서 났는지 가른다.
    """
    return {
        "kind": "decision",
        "at": at.isoformat(timespec="seconds"),
        "session": session,
        "bundle_id": bundle_id,
        "choice": decision.choice,
        "check": finding.check,
        "status": finding.status,
        "method": finding.method,
        "stage": finding.stage,
        "finding_reason": finding.reason,
        "target": target,
        "sides": [
            {"ref": side.ref, "value": side.value, "quote": side.quote}
            for side in finding.sides
        ],
        "reason": decision.reason,
        "who": who,
        "goldset_candidate": decision.choice == "dismiss",
    }


def unblock_line(session: str, bundle_id: str, release: Release) -> dict:
    """사유를 적고 차단을 푼 것(FR-21). 코드 이름 표에서 release는 출고라서 kind는 unblock이다."""
    return {
        "kind": "unblock",
        "at": release.at.isoformat(timespec="seconds"),
        "session": session,
        "bundle_id": bundle_id,
        "reason": release.reason,
        "who": release.who,
    }


def append_line(line: dict) -> bool:
    """줄 하나를 그날(줄의 at) 파일 끝에 덧붙인다. 썼으면 참, 못 썼으면 서버 로그에 경고를 남기고 거짓이다.

    디스크가 차서 줄 반쪽만 써지면 다음 줄이 그 뒤에 붙어 두 줄이 깨진다. 읽는 쪽은 JSON으로
    읽히지 않는 줄을 건너뛴다.
    """
    folder = log_dir()
    path = folder / f"{line['at'][:10]}.jsonl"
    try:
        text = json.dumps(line, ensure_ascii=False) + "\n"
        with _write_lock:
            folder.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(text)
    except (OSError, TypeError, ValueError) as error:
        logger.warning("검수 기록을 쓰지 못함 (%s): %s", path, error)
        return False
    return True
