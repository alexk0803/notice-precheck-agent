"""묶음 하나를 검사해 리포트를 만든다."""

import json
import time
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from agent.discount import check_discount
from agent.llm import LlmClient
from agent.report import LlmUsage, Report, verdict_of
from agent.weekday import check_weekday

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "goldset" / "bundle.schema.json"
VALIDATOR = Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))

# 검사 목록. 검사는 (묶음, LLM) -> 판정 목록인 함수이고, 새 검사는 여기에 더한다
CHECKS = (check_discount, check_weekday)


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


def check_bundle(bundle: dict, llm: LlmClient) -> Report:
    """모든 검사를 돌리고 묶음 판정을 붙인다. LLM 말고는 밖과 주고받지 않는다."""
    started = time.monotonic()
    calls, tokens = llm.calls, llm.total_tokens
    findings = tuple(f for check in CHECKS for f in check(bundle, llm))
    return Report(
        bundle_id=bundle["bundle_id"],
        verdict=verdict_of(findings),
        findings=findings,
        elapsed_seconds=round(time.monotonic() - started, 2),
        llm=LlmUsage(llm.mode, llm.model, llm.calls - calls, llm.total_tokens - tokens),
    )
