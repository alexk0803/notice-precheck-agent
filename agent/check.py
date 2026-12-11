"""묶음 하나를 검사해 리포트를 만든다."""

import json
import time
from collections.abc import Callable
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from agent import (
    audience,
    discount,
    name,
    period,
    previous,
    price,
    push,
    rarity,
    recipe,
    replica,
    schedule,
    tag,
    unlock,
    weekday,
)
from agent.budget import Budget, bundle_limits, error_detail
from agent.discount import ANY
from agent.llm import DEFAULT_PROVIDER, LlmClient
from agent.report import Finding, LlmUsage, Report, Side, verdict_of

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "goldset" / "bundle.schema.json"
VALIDATOR = Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
# 검사 목록. 검사 이름 → (묶음, LLM) -> 판정 목록인 함수이고, 이 순서로 돈다.
# 새 검사는 여기와 COVERAGE에 같은 이름으로 더한다
CHECKS = {
    discount.CHECK: discount.check_discount,
    weekday.CHECK: weekday.check_weekday,
    price.CHECK: price.check_price,
    replica.CHECK: replica.check_replica,
    period.CHECK: period.check_period,
    recipe.CHECK: recipe.check_recipe_no,
    rarity.CHECK: rarity.check_rarity,
    unlock.CHECK: unlock.check_unlock,
    tag.CHECK: tag.check_tag,
    name.CHECK: name.check_names,
    previous.CHECK: previous.check_previous_notice,
    push.CHECK: push.check_push_time,
    schedule.CHECK: schedule.check_schedule,
    audience.CHECK: audience.check_audience_count,
}

# 검사마다 대조하는 쌍의 모양. 모양은 ref에서 대상을 뺀 {(문서, 항목), (문서, 항목)}이다.
# 평가 스크립트는 기준 답안의 쌍을 맡은 검사가 없으면 "검사 없음"으로 센다(구현 계획서 3.2).
# 판정 항목이 자기 검사의 모양 밖이면 tests/test_coverage.py가 잡는다
COVERAGE: dict[str, frozenset[frozenset[tuple[str, str]]]] = {
    discount.CHECK: frozenset(
        {frozenset({("notice", "discount_pct"), ("event_settings", "discount_pct")})}
    ),
    weekday.CHECK: frozenset(
        frozenset({(doc, f"{role}_weekday"), (doc, f"{role}_date")})
        for doc in weekday.DOCS
        for role in ("start", "end")
    ),
    price.CHECK: frozenset(
        {frozenset({("event_settings", "price"), ("item_info", "list_price")})}
    ),
    replica.CHECK: frozenset(
        {
            frozenset(
                {
                    ("event_settings", "replica_eligible"),
                    ("item_info", "replica_eligible"),
                }
            )
        }
    ),
    # 문구의 날짜 ↔ 설정 기간, 그리고 한 문구 안의 기간 시작 ↔ 끝(앞뒤가 바뀌었는지)
    period.CHECK: frozenset(
        frozenset({(doc, f"{role}_date"), ("event_settings", f"{role}_date")})
        for doc in weekday.DOCS
        for role in ("start", "end")
    )
    | frozenset(
        frozenset({(doc, "start_date"), (doc, "end_date")}) for doc in weekday.DOCS
    ),
    recipe.CHECK: frozenset(
        frozenset({(doc, "recipe_no"), ("item_info", "recipe_no")})
        for doc in weekday.DOCS
    ),
    rarity.CHECK: frozenset(
        frozenset({(doc, "rarity"), ("item_info", "rarity")}) for doc in weekday.DOCS
    ),
    unlock.CHECK: frozenset(
        {frozenset({("notice", unlock.CHECK), ("event_settings", unlock.CHECK)})}
    ),
    tag.CHECK: frozenset(
        frozenset({(doc, tag.CHECK), ("event_settings", tag.CHECK)})
        for doc in weekday.DOCS
    ),
    name.CHECK: frozenset(
        frozenset({(doc, name.FIELD), (source, name.FIELD)})
        for doc in weekday.DOCS
        for source in ("event_settings", "item_info")
    ),
    previous.CHECK: frozenset(
        {frozenset({("notice", previous.FIELD), ("previous_notice", previous.FIELD)})}
    ),
    # PUSH 문구의 진행 중 표현(PUSH 발송 시각) ↔ 설정 기간의 시작
    push.CHECK: frozenset(
        {frozenset({(push.DOC, push.FIELD), ("event_settings", push.FIELD)})}
    ),
    schedule.CHECK: frozenset(
        frozenset({(doc, schedule.FIELD), ("event_settings", schedule.FIELD)})
        for doc in weekday.DOCS
    ),
    # 발송 인원만 맞춘다. 발송 조건(audience_condition)이 같은 뜻인지는 LLM 글 뜻 대조의 몫이라 검사가 없다
    audience.CHECK: frozenset(
        frozenset({(doc, audience.FIELD), ("audience_summary", audience.FIELD)})
        for doc in weekday.DOCS
    ),
}


class InvalidBundle(ValueError):
    """묶음 파일이 JSON이 아니거나 bundle.schema.json에 맞지 않는다."""


def load_bundle(path) -> dict:
    """묶음 파일을 읽고 형식을 확인한다. 맞지 않으면 InvalidBundle."""
    try:
        bundle = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise InvalidBundle(f"JSON으로 읽을 수 없음: {error}") from error
    error = best_match(VALIDATOR.iter_errors(bundle))
    if error is not None:
        where = "/".join(str(p) for p in error.absolute_path) or "(맨 위)"
        raise InvalidBundle(f"묶음 형식에 맞지 않음: {where}: {error.message}")
    return bundle


def covering(*refs: str) -> set[str]:
    """이 ref들을 대조하는 검사의 이름. 비어 있으면 검사 없음이다.

    ref 둘은 한 쌍으로 본다. ref 하나(확인 불가 묶음의 빠진 곳)면 그 ref를 한쪽으로 쓰는 검사다.
    """
    want = {(ref.split("[", 1)[0], ref.rsplit(".", 1)[1]) for ref in refs}

    def fits(shape):
        return want == shape if len(refs) == 2 else want <= shape

    return {check for check, shapes in COVERAGE.items() if any(map(fits, shapes))}


def check_bundle(
    bundle: dict, llm: LlmClient, clock: Callable[[], float] = time.monotonic
) -> Report:
    """모든 검사를 돌리고 묶음 판정을 붙인다. LLM 말고는 밖과 주고받지 않는다.

    시작할 때 묶음 하나의 호출 상한(agent/budget.py)을 걸고, 검사에는 llm 대신 그 예산을 넘긴다.
    clock은 처리 시간과 시간 상한을 재는 시계이고, 시험이 가짜 시계를 넘긴다.
    """
    limits = bundle_limits(getattr(llm, "provider", DEFAULT_PROVIDER))
    calls, tokens, live_calls = llm.calls, llm.total_tokens, llm.live_calls
    budget = Budget(llm, limits, clock)
    findings = tuple(
        f
        for name, check in CHECKS.items()
        for f in run_check(name, check, bundle, budget)
    )
    return Report(
        bundle_id=bundle["bundle_id"],
        verdict=verdict_of(findings),
        findings=findings,
        elapsed_seconds=round(budget.elapsed(), 2),
        llm=LlmUsage(
            llm.mode,
            llm.model,
            llm.calls - calls,
            llm.total_tokens - tokens,
            llm.live_calls - live_calls,
        ),
    )


def run_check(name: str, check, bundle: dict, llm) -> list[Finding]:
    """검사 하나를 돌린다. 예상하지 못한 예외가 나면 묶음을 멈추지 않고 그 검사를 확인 불가 하나로 바꾼다(NFR-06).

    LLM 호출 실패(LlmError)는 검사가 스스로 확인 불가로 바꾸고, 호출 객체가 낸 다른 예외도 예산(Budget)이 LlmError로
    바꾸므로, 여기까지 오는 것은 검사 코드의 잘못이다. KeyboardInterrupt 같은 BaseException은 그대로 올린다.
    """
    try:
        return list(check(bundle, llm))
    # 어떤 예외든 묶음을 출고 가능으로 두지 않고 차단하려는 것이라 일부러 넓게 잡는다
    except Exception as error:  # noqa: BLE001
        return [crash_finding(name, error)]


def crash_finding(check: str, error: Exception) -> Finding:
    """예외로 끝나지 못한 검사 대신 남기는 확인 불가 항목. 단계는 internal이다.

    어느 대상에서 났는지 모르므로 대상은 *이고, 두 쪽은 그 검사가 대조하는 쌍(COVERAGE) 하나다.
    공지가 들어간 쌍을 고르고, 공지 쪽을 앞에 둔다. 평가 스크립트는 이 항목으로 맡은 검사를 찾는다.
    """
    shape = min(
        COVERAGE[check],
        key=lambda s: ("notice" not in {doc for doc, _ in s}, sorted(s)),
    )
    sides = sorted(shape, key=lambda side: (side[0] != "notice", side))
    detail = error_detail(error)
    return Finding(
        check=check,
        status="unverifiable",
        sides=tuple(Side(f"{doc}[{ANY}].{field}", None, None) for doc, field in sides),
        reason=f"검사 중 예상하지 못한 오류가 나서 이 검사를 끝내지 못함 ({detail})",
        method="code",
        stage="internal",
    )
