"""리포트를 기준 답안과 맞춰 보고 보고 표를 만든다(구현 계획서 3.2).

자동 검증(tools/verify.py)과 A의 평가가 같이 쓴다. 파일, 네트워크, 화면을 건드리지 않는다.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from agent.check import COVERAGE, covering
from agent.report import Finding, Report

Folder = Literal["dev", "repro", "holdout"]
Kind = Literal["repro", "normal", "unverifiable"]
# 3.2의 원인 넷에 자동 검증에서만 나는 둘(저장된 응답 없음, 형식 오류)을 더했다
Cause = Literal[
    "no_check",
    "extract_failed",
    "rule_failed",
    "call_failed",
    "recording_missing",
    "invalid_bundle",
]
# 재현 묶음에서 쌍 하나를 놓친 이유
Miss = Literal["pair_missing", "value_differs", "severity_lowered", "unverifiable"]

KIND_LABEL: dict[Kind, str] = {
    "repro": "재현",
    "normal": "정상",
    "unverifiable": "확인 불가",
}
CAUSE_LABEL: dict[Cause, str] = {
    "no_check": "검사 없음",
    "extract_failed": "추출 실패",
    "rule_failed": "규칙 판정 실패",
    "call_failed": "호출 실패",
    "recording_missing": "저장된 응답 없음",
    "invalid_bundle": "형식 오류",
}
MISS_LABEL: dict[Miss, str] = {
    "pair_missing": "쌍 빠짐",
    "value_differs": "값 다름",
    "severity_lowered": "심각도 낮춤",
    "unverifiable": "확인 불가",
}
# 보고 표의 원인 칸. 자동 검증에서만 나는 둘은 "그 밖의 수"에 적는다
TABLE_CAUSES: tuple[Cause, ...] = (
    "no_check",
    "extract_failed",
    "rule_failed",
    "call_failed",
)
WORDING_DOCS = ("notice", "entry_form", "push", "previous_notice")
RANK = {"critical": 2, "warning": 1}


@dataclass(frozen=True)
class Fault:
    """어긋난 곳 하나와 그 원인. refs는 기준 답안의 쌍, 빠진 ref, 또는 막은 항목의 ref다."""

    cause: Cause
    refs: tuple[str, ...]


@dataclass(frozen=True)
class BundleScore:
    bundle_id: str
    folder: Folder
    kind: Kind
    # 재현은 잡았다, 정상은 출고 가능, 확인 불가는 차단이다
    as_expected: bool
    # 어긋난 곳마다 원인. 기준대로면 비어 있다
    faults: tuple[Fault, ...]
    # 재현: 놓친 쌍마다 이유
    misses: tuple[Miss, ...] = ()
    pairs_found: int = 0
    pairs_total: int = 0
    # 재현: 기준이 경고인데 치명적으로 낸 쌍 수
    severity_raised: int = 0
    # 재현: 기준 답안에 없는 지적(치명적, 경고)의 ref
    extras: tuple[tuple[str, ...], ...] = ()
    # 정상: 출고 가능인데 경고가 나왔다
    warnings_only: bool = False
    # 확인 불가: 빠진 곳이 모두 리포트에 확인 불가로 나왔다. 다른 종류는 None
    reason_match: bool | None = None
    call_failed: bool = False
    # 검사가 예상하지 못한 예외로 끝나 확인 불가(stage internal)를 낸 묶음
    internal_error: bool = False
    # 묶음마다 한 줄에 쓰는 글
    expected_text: str = "-"
    report_text: str = "-"
    elapsed_seconds: float | None = None
    detail: str = ""
    # 정상 묶음의 검사별 오탐 분모. 항목을 하나라도 낸 검사와 그중 묶음을 막은 검사
    checks_ran: frozenset[str] = frozenset()
    checks_blocked: frozenset[str] = frozenset()


def kind_of(folder: Folder, expected: dict) -> Kind:
    """묶음 종류. repro/는 재현이다. holdout/은 빠진 곳이 있으면 확인 불가, 없으면 정상이다.

    dev/에는 종류 폴더가 없어서 기준 답안으로 정한다. 불일치 쌍이 있으면 재현, 없고 빠진 곳이
    있으면 확인 불가, 둘 다 없으면 정상이다. 재현 묶음에도 빠진 곳이 적힐 수 있어서 dev/에서만 쓴다.
    """
    if folder == "repro" or (folder == "dev" and expected["mismatches"]):
        return "repro"
    return "unverifiable" if expected["missing"] else "normal"


def squash(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def norm_ref(ref: str) -> str:
    """대상 이름을 NFKC로 바꾸고 공백을 뺀다."""
    doc, rest = ref.split("[", 1)
    target, field = rest.rsplit("].", 1)
    return f"{doc}[{squash(target)}].{field}"


def same_value(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        return squash(a) == squash(b)
    return a == b


def is_wording(ref: str) -> bool:
    return ref.split("[", 1)[0] in WORDING_DOCS


def refs_of(finding: Finding) -> frozenset[str]:
    return frozenset(norm_ref(s.ref) for s in finding.sides)


def value_at(finding: Finding, ref: str):
    return next(s.value for s in finding.sides if norm_ref(s.ref) == ref)


def pair_refs(pair: dict) -> tuple[str, ...]:
    return tuple(s["ref"] for s in pair["sides"])


def score_pair(pair: dict, findings: Sequence[Finding]):
    """기준 쌍 하나. (놓친 이유, 그 쌍의 항목, 심각도 높임). 잡았으면 이유가 None이다."""
    want = {norm_ref(s["ref"]): s["value"] for s in pair["sides"]}
    hits = [f for f in findings if refs_of(f) == frozenset(want)]
    if not hits:
        return "pair_missing", None, False
    flagged = [f for f in hits if f.status in RANK]
    unverifiable = [f for f in hits if f.status == "unverifiable"]
    if not flagged and unverifiable:
        return "unverifiable", unverifiable[0], False
    # 일치로 낸 항목만 있으면 값이 같은지 본 뒤 심각도 낮춤으로 센다
    candidates = flagged or hits
    right = [
        f
        for f in candidates
        if all(same_value(value_at(f, r), v) for r, v in want.items())
    ]
    if not right:
        return "value_differs", candidates[0], False
    best = max(right, key=lambda f: RANK.get(f.status, 0))
    if RANK.get(best.status, 0) < RANK[pair["severity"]]:
        return "severity_lowered", best, False
    return None, best, pair["severity"] == "warning" and best.status == "critical"


def repro_cause(pair: dict, finding: Finding | None, findings) -> Cause:
    """놓친 쌍 하나의 원인. 검사 없음을 먼저 본다."""
    refs = pair_refs(pair)
    checks = covering(*refs)
    if not checks:
        return "no_check"
    wording = [norm_ref(r) for r in refs if is_wording(r)]
    if finding is None:
        if any(f.check in checks and f.stage == "call" for f in findings):
            return "call_failed"
        # 맡은 검사가 예외로 끝났다. 문구를 읽다 났는지 모르지만 검사 코드의 잘못이라 규칙 판정 실패로 센다
        if any(f.check in checks and f.stage == "internal" for f in findings):
            return "rule_failed"
        return "extract_failed" if wording else "rule_failed"
    if finding.stage == "call":
        return "call_failed"
    if finding.stage == "extract":
        return "extract_failed"
    want = {norm_ref(s["ref"]): s["value"] for s in pair["sides"]}
    if any(not same_value(value_at(finding, r), want[r]) for r in wording):
        return "extract_failed"
    return "rule_failed"


def blocking_cause(finding: Finding) -> Cause:
    """정상 묶음을 막은 항목 하나. 정상 묶음의 치명적은 문구를 잘못 읽은 것으로 본다.

    예외로 끝난 검사(stage internal)는 확인 불가이고 call도 extract도 아니라 규칙 판정 실패다.
    """
    if finding.stage == "call":
        return "call_failed"
    if finding.stage == "extract" or finding.status == "critical":
        return "extract_failed"
    return "rule_failed"


def released_cause(ref: str, findings) -> Cause:
    """확인 불가 묶음을 내보냈을 때 빠진 ref 하나."""
    if not covering(ref):
        return "no_check"
    key = norm_ref(ref)
    if is_wording(ref) and any(
        key in refs_of(f) and value_at(f, key) is not None for f in findings
    ):
        return "extract_failed"
    return "rule_failed"


def score_repro(expected: dict, findings, verdict) -> dict:
    pairs = expected["mismatches"]
    results = [score_pair(p, findings) for p in pairs]
    missed = [(p, why, f) for p, (why, f, _) in zip(pairs, results, strict=True) if why]
    wanted = {frozenset(map(norm_ref, pair_refs(p))) for p in pairs}
    return {
        "as_expected": not missed,
        "faults": tuple(
            Fault(repro_cause(p, f, findings), pair_refs(p)) for p, _, f in missed
        ),
        "misses": tuple(why for _, why, _ in missed),
        "pairs_found": len(pairs) - len(missed),
        "pairs_total": len(pairs),
        "severity_raised": sum(raised for _, _, raised in results),
        # 확인 불가는 추가 지적에 넣지 않는다
        "extras": tuple(
            tuple(s.ref for s in f.sides)
            for f in findings
            if f.status in RANK and refs_of(f) not in wanted
        ),
    }


def score_normal(expected: dict, findings, verdict) -> dict:
    releasable = verdict == "releasable"
    return {
        "as_expected": releasable,
        "faults": tuple(
            Fault(blocking_cause(f), tuple(s.ref for s in f.sides))
            for f in findings
            if f.status in ("critical", "unverifiable")
        ),
        "warnings_only": releasable and any(f.status == "warning" for f in findings),
    }


def score_unverifiable(expected: dict, findings, verdict) -> dict:
    blocked = verdict == "blocked"
    shown = {
        norm_ref(s.ref) for f in findings if f.status == "unverifiable" for s in f.sides
    }
    return {
        "as_expected": blocked,
        "faults": ()
        if blocked
        else tuple(
            Fault(released_cause(r, findings), (r,)) for r in expected["missing"]
        ),
        "reason_match": all(norm_ref(r) in shown for r in expected["missing"]),
    }


SCORERS = {
    "repro": score_repro,
    "normal": score_normal,
    "unverifiable": score_unverifiable,
}


def score_bundle(folder: Folder, expected: dict, report: Report) -> BundleScore:
    """리포트 하나를 기준 답안으로 채점한다. 종류는 kind_of로 폴더와 기준 답안에서 정한다."""
    kind = kind_of(folder, expected)
    findings = report.findings
    shown = [f for f in findings if f.status != "match"]
    return BundleScore(
        bundle_id=report.bundle_id,
        folder=folder,
        kind=kind,
        call_failed=any(f.stage == "call" for f in findings),
        internal_error=any(f.stage == "internal" for f in findings),
        expected_text=expected_text(expected),
        report_text=f"{'; '.join(map(finding_text, shown)) or '-'} · {report.verdict}",
        elapsed_seconds=report.elapsed_seconds,
        checks_ran=frozenset(f.check for f in findings),
        checks_blocked=frozenset(
            f.check for f in findings if f.status in ("critical", "unverifiable")
        ),
        **SCORERS[kind](expected, findings, report.verdict),
    )


def not_scored(
    folder: Folder, bundle_id: str, expected: dict, cause: Cause, detail: str
) -> BundleScore:
    """리포트를 믿을 수 없어 채점하지 않은 묶음. 자동 검증의 저장된 응답 없음, 형식 오류다."""
    return BundleScore(
        bundle_id=bundle_id,
        folder=folder,
        kind=kind_of(folder, expected),
        as_expected=False,
        faults=(Fault(cause, ()),),
        expected_text=expected_text(expected),
        detail=detail,
    )


def expected_text(expected: dict) -> str:
    text = "; ".join(pair_text(p) for p in expected["mismatches"]) or "-"
    if expected["missing"]:
        text += " / 빠진 곳: " + ", ".join(expected["missing"])
    return f"{text} · {expected.get('verdict', '-')}"


def pair_text(pair: dict) -> str:
    sides = " ↔ ".join(f"{s['ref']}={s['value']}" for s in pair["sides"])
    return f"{sides} ({pair['severity']})"


def finding_text(f: Finding) -> str:
    sides = " ↔ ".join(f"{s.ref}={s.value}" for s in f.sides)
    return f"{f.check}:{f.status}@{f.stage} {sides}"


def report_markdown(scores: Sequence[BundleScore]) -> str:
    """보고 표, 그 밖의 수, 묶음마다 한 줄. 가린 묶음의 줄은 기준 답안이 들어가서 넣지 않는다."""
    md = [
        "| 묶음 종류 | 분모 | 기준대로 | 어긋남 | "
        + " | ".join(CAUSE_LABEL[c] for c in TABLE_CAUSES)
        + " |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for kind, label in KIND_LABEL.items():
        rows = [s for s in scores if s.kind == kind]
        if not rows:
            md.append(f"| {label} | 0 |" + " 미측정 |" * 6)
            continue
        wrong = [s for s in rows if not s.as_expected]
        causes = Counter(f.cause for s in wrong for f in s.faults)
        cells = [len(rows), len(rows) - len(wrong), len(wrong)]
        cells += [causes[c] for c in TABLE_CAUSES]
        md.append(f"| {label} | " + " | ".join(map(str, cells)) + " |")
    md += [
        "",
        "### 그 밖의 수",
        "",
        *other_counts(scores),
        "",
        "### 묶음마다 한 줄",
        "",
    ]
    md += [
        "| 묶음 id | 종류 | 기준 쌍·판정 | 리포트 쌍·판정 | 처리 초 | 놓친 점 | 원인 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    md += [bundle_line(s) for s in scores if s.folder != "holdout"]
    return "\n".join(md) + "\n"


def other_counts(scores: Sequence[BundleScore]) -> list[str]:
    repro = [s for s in scores if s.kind == "repro"]
    unverifiable = [s for s in scores if s.reason_match is not None]
    reasons = Counter(why for s in repro for why in set(s.misses))
    all_causes = Counter(f.cause for s in scores for f in s.faults)
    pairs_total = sum(s.pairs_total for s in repro)
    reasons_matched = sum(bool(s.reason_match) for s in unverifiable)
    lines = [
        f"- 못 잡은 재현 묶음, 이유 {MISS_LABEL[why]}: {reasons[why]}"
        for why in MISS_LABEL
    ]
    lines += [
        f"- 쌍 단위로 찾은 수: {sum(s.pairs_found for s in repro)}/{pairs_total}",
        f"- 심각도 높임: {sum(s.severity_raised for s in repro)}",
        f"- 추가 지적: {sum(len(s.extras) for s in scores)}",
        f"- 경고만 나온 정상 묶음: {sum(s.warnings_only for s in scores)}",
        f"- 이유 일치: {reasons_matched}/{len(unverifiable)}",
        f"- 호출 실패가 있는 묶음: {sum(s.call_failed for s in scores)}",
        f"- 내부 오류가 있는 묶음: {sum(s.internal_error for s in scores)}",
    ]
    lines += [
        f"- {CAUSE_LABEL[c]}: {all_causes[c]}"
        for c in ("recording_missing", "invalid_bundle")
        if all_causes[c]
    ]
    return lines + normal_false_blocks(scores)


def normal_false_blocks(scores: Sequence[BundleScore]) -> list[str]:
    """정상 묶음을 잘못 막은 수를 검사마다 센다. 분모는 그 검사가 항목을 낸 정상 묶음이다.

    항목을 하나도 내지 않은 검사는 잰 것이 없으므로 0이 아니라 미측정이다.
    """
    normal = [s for s in scores if s.kind == "normal"]
    if not normal:
        return []
    lines = []
    for check in COVERAGE:
        ran = sum(check in s.checks_ran for s in normal)
        blocked = sum(check in s.checks_blocked for s in normal)
        count = (
            f"검사가 돈 {ran}묶음 중 {blocked}" if ran else "미측정 (검사가 돈 묶음 0)"
        )
        lines.append(f"- 정상 묶음을 잘못 막은 수, `{check}`: {count}")
    return lines


def bundle_line(s: BundleScore) -> str:
    notes = ["기준대로" if s.as_expected else "어긋남"]
    if s.pairs_total:
        notes.append(f"쌍 {s.pairs_found}/{s.pairs_total}")
    notes += [MISS_LABEL[why] for why in s.misses]
    if s.severity_raised:
        notes.append(f"심각도 높임 {s.severity_raised}")
    if s.extras:
        notes.append(f"추가 지적 {len(s.extras)}")
    if s.warnings_only:
        notes.append("경고만")
    if s.reason_match is False:
        notes.append("이유 불일치")
    if s.detail:
        notes.append(s.detail)
    causes = Counter(CAUSE_LABEL[f.cause] for f in s.faults)
    cause = ", ".join(f"{c} {n}" for c, n in causes.items()) if causes else "-"
    seconds = "-" if s.elapsed_seconds is None else s.elapsed_seconds
    return (
        f"| {s.bundle_id} | {KIND_LABEL[s.kind]} | {s.expected_text} "
        f"| {s.report_text} | {seconds} | {'; '.join(notes)} | {cause} |"
    )
