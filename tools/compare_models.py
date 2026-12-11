"""모델 비교(구현 계획서 2.1). 개발용 묶음을 모델마다 실제로 불러 채점하고, 미리 정한 기준으로 판정한다.

    python -m tools.compare_models --out 폴더 [--sides groq haiku ...] [--env-file .env]
    python -m tools.compare_models --out 폴더 --summarize-only
    python -m tools.compare_models --out 폴더 --interleaved --sides groq sonnet \
        --bundles dev-sale-popeye ... --repeats 5 --call-cap 60 --replay groq=폴더 sonnet=폴더

쪽(side)마다 프로세스 하나를 동시에 띄우고, 쪽 안에서는 반복을 차례로 돈다. 결과는 묶음과 반복마다
한 줄씩 rows-<쪽>.jsonl에, 판정은 summary.md에 쓴다. 저장소 안에는 쓰지 않는다.

--interleaved는 프로세스 하나에서 차례로 돈다. 반복마다, 묶음마다 모든 쪽을 부르고, 먼저 부르는 쪽을 반복의
홀짝으로 바꾼다. 지연을 다른 쪽과 겹치지 않게 재고, 시간에 따른 변화가 어느 쪽에도 쏠리지 않게 하려는 것이다.
이때는 형식, 지연, 실패, 저장된 응답과의 일치를 compare.md와 compare.json에도 쓴다(head_to_head).

- Groq: agent.llm.post_json을 감싸 응답 헤더의 x-ratelimit-*와 보고된 모델을 남긴다.
- Claude: claude -p의 출력을 stream-json으로 받아 rate_limit_event, 답한 모델, 생각 토큰을 남기고,
  claude_reply에는 json 출력과 같은 마지막 결과 줄만 넘긴다. agent/llm.py는 바꾸지 않는다. 바깥 Claude Code
  세션의 환경 변수는 claude_reply가 빼고 넘긴다(agent.llm.claude_env).

실제 호출은 돈이나 한도를 쓴다. Claude 호출은 모두 합쳐 CLAUDE_CALL_CAP까지다. 한도 오류가 나면 그 쪽을
멈추고, Claude 쪽 한도 오류가 모두 합쳐 CLAUDE_LIMIT_STOP번이면 Claude 쪽을 모두 멈춘다.
가린 묶음(goldset/holdout/)은 읽지 않는다.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from statistics import median
from types import SimpleNamespace

from agent import LlmClient, LlmError, check_bundle, load_bundle
from agent import llm as llm_module
from agent.discount import parse_claims
from agent.llm import LimitReached
from eval.score import score_bundle
from tools.verify import GOLDSET, bundle_paths

REPO = Path(__file__).resolve().parent.parent
ERROR_CLASSES = ("none", "limit", "timeout", "http", "parse", "cli")
CLAUDE_CALL_CAP = 200
# 동시에 도는 Claude 쪽은 상한을 확인한 뒤 한 번씩 더 부를 수 있다. 그만큼 일찍 멈춘다
CAP_MARGIN = 5
CLAUDE_LIMIT_STOP = 3
PROBE = ('Return {"ok": true} as one JSON object and nothing else.', "ping")
# 판정 기준(미리 정함). 호출 한 건의 p95가 이 초를 넘으면 상한 6번짜리 묶음이 NFR-04의 60초를 넘는다
P95_LIMIT_SECONDS = 10.0
KNOWN_GAPS = ("dev-mock-n02-wari", "dev-mock-u03-max-rate")
CODE_GAP = "dev-mock-n03-hangaku"


@dataclass(frozen=True)
class Side:
    name: str
    provider: str
    model: str
    repeats: int
    # 먼저 한 번 불러 계정에서 쓸 수 있는지 본다
    probe: bool = False


# 작은 모델부터 적는다. 기준을 넘은 모델 가운데 앞의 것을 고른다
SIDES = {
    s.name: s
    for s in (
        Side("groq", "groq", "openai/gpt-oss-120b", 3),
        Side("haiku", "claude", "claude-haiku-5-5", 3),
        Side("sonnet", "claude", "claude-sonnet-5-5", 3),
        Side("opus", "claude", "claude-opus-5-5", 3),
        Side("fable", "claude", "claude-fable-5-2", 1, probe=True),
    )
}


class StopSide(BaseException):
    """이 쪽을 더 부르지 않는다. check_bundle은 검사의 예외(Exception)를 확인 불가로 바꾸므로, 삼키지 않게
    Exception이 아닌 BaseException이다."""


# 지금 호출 한 건에서 일어난 HTTP 요청이나 CLI 실행. 프로세스 하나가 호출을 한 번에 하나씩 해서 하나로 충분하다
ATTEMPTS: list[dict] = []
# 지금 호출 한 건에서 에이전트의 파서가 받은 답 원문. 어느 공급자든, fake든 같은 자리에서 남긴다
REPLIES: list[str] = []
ORIGINAL_POST_JSON = llm_module.post_json
ORIGINAL_PARSE_REPLY = llm_module.parse_reply


def recording_parse_reply(reply: str) -> dict:
    REPLIES.append(reply)
    return ORIGINAL_PARSE_REPLY(reply)


def recording_post_json(url, headers, body, timeout):
    """Groq 요청 하나의 상태, 시간, 한도 헤더, 보고된 모델을 남긴다. 요청 헤더(키)는 남기지 않는다."""
    started = time.monotonic()
    status, response_headers, data = ORIGINAL_POST_JSON(url, headers, body, timeout)
    limits = {
        k.lower(): v
        for k, v in (response_headers or {}).items()
        if k.lower().startswith("x-ratelimit") or k.lower() == "retry-after"
    }
    ATTEMPTS.append(
        {
            "status": status,
            "elapsed_s": round(time.monotonic() - started, 3),
            "ratelimit": limits,
            "models": [data["model"]]
            if isinstance(data, dict) and "model" in data
            else [],
            "reply": str(
                ((data or {}).get("choices") or [{}])[0]
                .get("message", {})
                .get("content")
            )
            if isinstance(data, dict)
            else None,
        }
    )
    return status, response_headers, data


def read_events(stdout: bytes) -> list[dict]:
    events = []
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def recording_run(args, **kwargs):
    """claude -p를 stream-json으로 돌려 사건을 모두 남기고, 마지막 결과 줄만 json 출력처럼 돌려준다."""
    args = list(args)
    at = args.index("--output-format")
    args[at + 1 : at + 2] = ["stream-json", "--verbose"]
    attempt: dict = {}
    ATTEMPTS.append(attempt)
    started = time.monotonic()
    try:
        kwargs.pop("check", None)
        done = subprocess.run(args, check=False, **kwargs)
    except subprocess.TimeoutExpired:
        attempt.update(elapsed_s=round(time.monotonic() - started, 3), timeout=True)
        raise
    attempt["elapsed_s"] = round(time.monotonic() - started, 3)
    events = read_events(done.stdout)
    init = next((e for e in events if e.get("subtype") == "init"), {})
    results = [e for e in events if e.get("type") == "result"]
    result = results[-1] if results else None
    usage = (result or {}).get("modelUsage") or {}
    attempt.update(
        returncode=done.returncode,
        init_model=init.get("model"),
        api_key_source=init.get("apiKeySource"),
        models=sorted(
            {
                e["message"]["model"]
                for e in events
                if e.get("type") == "assistant" and "model" in (e.get("message") or {})
            }
        ),
        usage_models=sorted(usage),
        thinking_tokens=sum(u.get("thinkingTokens") or 0 for u in usage.values()),
        rate_limits=[
            e.get("rate_limit_info")
            for e in events
            if e.get("type") == "rate_limit_event"
        ],
        is_error=(result or {}).get("is_error"),
        subtype=(result or {}).get("subtype"),
        api_error_status=(result or {}).get("api_error_status"),
        duration_api_ms=(result or {}).get("duration_api_ms"),
        duration_ms=(result or {}).get("duration_ms"),
        cost_usd=(result or {}).get("total_cost_usd"),
        error_text=str((result or {}).get("result"))[:300]
        if (result or {}).get("is_error") or not result
        else None,
        stderr=done.stderr.decode("utf-8", errors="replace")[-300:] or None,
        reply=str((result or {}).get("result")),
    )
    stdout = json.dumps(result).encode("utf-8") if result else done.stdout
    return subprocess.CompletedProcess(done.args, done.returncode, stdout, done.stderr)


def install_recorders():
    llm_module.post_json = recording_post_json
    llm_module.parse_reply = recording_parse_reply
    llm_module.subprocess = SimpleNamespace(
        run=recording_run, TimeoutExpired=subprocess.TimeoutExpired
    )


LIMIT_TEXT = re.compile(r"limit|한도", re.IGNORECASE)


def error_class(error: LlmError | None, attempts: list[dict]) -> str:
    """호출 한 건의 실패 종류. ERROR_CLASSES 중 하나다."""
    if error is None:
        return "none"
    text = str(error)
    rejected = any(
        (info or {}).get("status") == "rejected"
        for a in attempts
        for info in a.get("rate_limits") or []
    )
    cli_text = " ".join(a.get("error_text") or "" for a in attempts)
    if isinstance(error, LimitReached) or rejected or LIMIT_TEXT.search(cli_text):
        return "limit"
    if "시간 초과" in text:
        return "timeout"
    if (
        "HTTP" in text
        or "연결 실패" in text
        or any(a.get("api_error_status") for a in attempts)
    ):
        return "http"
    if "JSON" in text or "읽을 수 없음" in text or "claims" in text:
        return "parse"
    return "cli"


@dataclass
class RecordingClient(LlmClient):
    """호출마다 시간, 토큰, 실패 종류, 요청이나 CLI 실행 기록을 calls_log에 남긴다."""

    calls_log: list[dict] = field(default_factory=list)
    # 부르기 전에 확인한다. 멈춰야 하면 이유를, 아니면 None을 돌려준다
    guard: object = None

    def extract(self, instruction, text):
        if self.guard and (reason := self.guard()):
            raise StopSide(reason)
        ATTEMPTS.clear()
        REPLIES.clear()
        tokens_before = self.total_tokens
        started = time.monotonic()
        failure = None
        try:
            return super().extract(instruction, text)
        except LlmError as error:
            failure = error
            raise
        finally:
            self.calls_log.append(
                {
                    "elapsed_s": round(time.monotonic() - started, 3),
                    "tokens": self.total_tokens - tokens_before,
                    "error_class": error_class(failure, ATTEMPTS),
                    "error_text": str(failure)[:300] if failure else None,
                    # 파서가 받은 답 원문. 재생했거나 답을 받기 전에 실패했으면 None
                    "reply": REPLIES[-1] if REPLIES else None,
                    "attempts": list(ATTEMPTS),
                }
            )


def reported_models(calls: list[dict]) -> list[str]:
    return sorted(
        {m for c in calls for a in c["attempts"] for m in a.get("models") or []}
    )


def signature(report) -> list[list]:
    """판정 항목마다 (검사, 상태, 두 쪽 값). 저장된 응답을 재생한 결과와 견줄 때 쓴다."""
    return sorted(
        ([f.check, f.status, *(s.value for s in f.sides)] for f in report.findings),
        key=json.dumps,
    )


def bundle_row(
    side: Side, repeat: int, path: Path, client: RecordingClient, position: int = 0
) -> dict:
    """묶음 하나를 돌려 채점한 한 줄. position은 같은 반복, 같은 묶음에서 몇 번째로 불렀는지다."""
    expected = json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text("utf-8")
    )
    client.calls_log = []
    report = check_bundle(load_bundle(path), client)
    score = score_bundle("dev", expected, report)
    calls = client.calls_log
    classes = [c["error_class"] for c in calls if c["error_class"] != "none"]
    # 호출은 됐지만 답 모양이 틀려 검사가 호출 실패로 둔 경우(claims 목록 없음)
    call_findings = [f.reason for f in report.findings if f.stage == "call"]
    if not classes and call_findings:
        classes = ["parse"]
    return {
        "side": side.name,
        "provider": side.provider,
        "model_requested": side.model,
        "model_reported": reported_models(calls),
        "bundle_id": report.bundle_id,
        "kind": score.kind,
        "repeat": repeat,
        "position": position,
        "verdict": report.verdict,
        "findings": signature(report),
        "as_expected": score.as_expected,
        "reason_match": score.reason_match,
        # tests/test_dev_replay.py와 같은 통과: 판정이 기준대로고, 확인 불가면 이유도 맞다
        "ok": score.as_expected and score.reason_match is not False,
        "cause": score.faults[0].cause if score.faults else None,
        "elapsed_s": report.elapsed_seconds,
        "llm_calls": report.llm.calls,
        "tokens": report.llm.total_tokens,
        "error_class": classes[0] if classes else "none",
        "error_text": next((c["error_text"] for c in calls if c["error_text"]), None)
        or (call_findings[0] if call_findings else None),
        "calls": calls,
    }


def dev_paths(bundle_ids=None) -> list[Path]:
    paths = [p for folder, p in bundle_paths(GOLDSET) if folder == "dev"]
    if bundle_ids is not None and (
        unknown := set(bundle_ids) - {p.stem for p in paths}
    ):
        raise SystemExit(f"개발용 묶음에 없음: {', '.join(sorted(unknown))}")
    return [p for p in paths if bundle_ids is None or p.stem in bundle_ids]


def status_path(out: Path, side: Side) -> Path:
    return out / f"status-{side.name}.json"


def claude_totals(out: Path) -> tuple[int, int]:
    """모든 Claude 쪽의 (부른 수, 한도 오류 수). 쪽마다 자기 상태 파일만 쓰고 여기서 더한다."""
    calls = limits = 0
    for side in SIDES.values():
        path = status_path(out, side)
        if side.provider == "claude" and path.exists():
            try:
                status = json.loads(path.read_text("utf-8"))
            # 다른 쪽이 쓰는 중이면 이번에는 건너뛴다
            except (OSError, ValueError):
                continue
            calls += status["claude_calls"]
            limits += status["limit_errors"]
    return calls, limits


def load_groq_key(env_file: Path):
    """.env에서 GROQ_API_KEY 한 줄만 읽어 환경 변수에 넣는다. 다른 키(ANTHROPIC_API_KEY 등)는 넣지 않는다."""
    for line in env_file.read_text("utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "GROQ_API_KEY" and value.strip():
            os.environ["GROQ_API_KEY"] = value.strip().strip("'\"")
            return
    raise SystemExit(f"{env_file}에 GROQ_API_KEY가 없음")


class SideRun:
    """한 쪽의 호출 객체, 줄 파일, 상태 파일. 만들면 그 쪽 파일을 새로 쓴다.

    call_cap이 있으면 이 쪽 호출이 거기에 닿은 뒤로는 부르지 않는다.
    """

    def __init__(self, side: Side, out: Path, mode, responses_dir, call_cap=None):
        self.side, self.out, self.call_cap = side, out, call_cap
        self.rows_path = out / f"rows-{side.name}.jsonl"
        self.rows_path.write_text("", encoding="utf-8")
        self.calls = 0
        self.status = {
            "claude_calls": 0,
            "limit_errors": 0,
            "state": "running",
            "repeats_done": 0,
        }
        self.client = RecordingClient(
            mode, responses_dir, False, side.provider, side.model, guard=self.guard
        )
        self.save_status()

    @property
    def running(self) -> bool:
        return self.status["state"] == "running"

    def save_status(self):
        status_path(self.out, self.side).write_text(
            json.dumps(self.status), encoding="utf-8"
        )

    def finish(self, state: str):
        self.status["state"] = state
        self.save_status()

    def guard(self):
        if self.call_cap is not None and self.calls >= self.call_cap:
            return f"이 쪽 호출 상한 {self.call_cap}에 닿음"
        if self.side.provider != "claude":
            return None
        calls, limits = claude_totals(self.out)
        if calls >= CLAUDE_CALL_CAP - CAP_MARGIN:
            return f"Claude 호출 상한 {CLAUDE_CALL_CAP}에 닿음 ({calls})"
        if limits >= CLAUDE_LIMIT_STOP:
            return f"Claude 한도 오류가 모두 {limits}번"
        return None

    def write(self, row):
        with self.rows_path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.calls += len(row["calls"])
        if self.side.provider == "claude":
            self.status["claude_calls"] += len(row["calls"])
        self.status["limit_errors"] += row["error_class"] == "limit"
        self.save_status()

    def step(self, repeat: int, path: Path, position: int = 0):
        """묶음 하나를 돌려 쓴다. 한도 오류가 났거나 상한에 닿았으면 StopSide."""
        row = bundle_row(self.side, repeat, path, self.client, position)
        self.write(row)
        if row["error_class"] == "limit":
            raise StopSide(f"{row['bundle_id']}에서 한도 오류")


def run_side(
    side: Side, out: Path, mode="live", bundle_ids=None, responses_dir=None
) -> Path:
    """한 쪽을 반복 수만큼 돌려 rows-<쪽>.jsonl에 쓴다. 다시 돌리면 그 쪽 파일을 새로 쓴다.

    mode와 responses_dir은 시험용이다. recorded로 저장된 응답을 재생하면 네트워크 없이 돈다.
    """
    run = SideRun(side, out, mode, responses_dir)
    try:
        if side.probe:
            row = probe_row(side, run.client)
            run.write(row)
            if not row["ok"]:
                run.finish("not available")
                return run.rows_path
        for repeat in range(1, side.repeats + 1):
            for path in dev_paths(bundle_ids):
                run.step(repeat, path)
            run.status["repeats_done"] = repeat
        run.finish("done")
    except StopSide as stop:
        run.finish(f"stopped: {stop}")
    return run.rows_path


def run_interleaved(
    sides: list[Side],
    out: Path,
    repeats: int,
    mode="live",
    bundle_ids=None,
    responses_dir=None,
    call_cap=None,
) -> None:
    """프로세스 하나에서 차례로 돈다. 반복마다, 묶음마다 모든 쪽을 한 번씩 부른다.

    홀수 반복은 sides 순서로, 짝수 반복은 거꾸로 부른다. 한 쪽이 멈춰도 다른 쪽은 계속한다.
    """
    runs = [SideRun(s, out, mode, responses_dir, call_cap) for s in sides]
    paths = dev_paths(bundle_ids)
    for repeat in range(1, repeats + 1):
        order = runs if repeat % 2 else runs[::-1]
        for path in paths:
            for position, run in enumerate(order):
                if not run.running:
                    continue
                try:
                    run.step(repeat, path, position)
                except StopSide as stop:
                    run.finish(f"stopped: {stop}")
        for run in runs:
            if run.running:
                run.status["repeats_done"] = repeat
                run.save_status()
    for run in runs:
        if run.running:
            run.finish("done")


def probe_row(side: Side, client: RecordingClient) -> dict:
    """짧은 호출 하나로 계정에서 이 모델을 쓸 수 있는지 본다. 답한 모델이 요청한 모델이어야 한다."""
    client.calls_log = []
    try:
        client.extract(*PROBE)
    except LlmError:
        pass
    call = client.calls_log[0]
    models = reported_models([call])
    return {
        "side": side.name,
        "provider": side.provider,
        "model_requested": side.model,
        "model_reported": models,
        "bundle_id": "_probe",
        "kind": "probe",
        "repeat": 0,
        "verdict": None,
        "as_expected": call["error_class"] == "none" and models == [side.model],
        "reason_match": None,
        "ok": call["error_class"] == "none" and models == [side.model],
        "cause": None,
        "elapsed_s": call["elapsed_s"],
        "llm_calls": 1,
        "tokens": call["tokens"],
        "error_class": call["error_class"],
        "error_text": call["error_text"],
        "calls": [call],
    }


def load_rows(out: Path) -> list[dict]:
    rows = []
    for path in sorted(out.glob("rows-*.jsonl")):
        rows += [
            json.loads(line) for line in path.read_text("utf-8").splitlines() if line
        ]
    return rows


def percentile(values: list[float], share: float) -> float | None:
    """가장 가까운 순위 방식. 값이 없으면 None."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)) - 1, 0)]


def side_stats(rows: list[dict], llm_bundles: set[str]) -> dict:
    """한 쪽의 줄을 모은다. 호출 단위 수치는 탐색 호출까지 넣는다."""
    bundle_rows = [r for r in rows if r["kind"] != "probe"]
    calls = [c for r in rows for c in r["calls"]]
    attempts = [a for c in calls for a in c["attempts"]]
    repeats = max((r["repeat"] for r in bundle_rows), default=0)
    passes: dict[str, list[bool]] = {}
    for r in sorted(bundle_rows, key=lambda r: r["repeat"]):
        passes.setdefault(r["bundle_id"], []).append(r["ok"])
    complete = all(len(passes.get(b, [])) == repeats for b in llm_bundles)
    failures = {k: 0 for k in ERROR_CLASSES if k != "none"}
    for c in calls:
        if c["error_class"] != "none":
            failures[c["error_class"]] += 1
    # 호출은 성공했지만 답 모양이 틀린 묶음
    failures["parse"] += sum(
        1
        for r in bundle_rows
        if r["error_class"] == "parse"
        and all(c["error_class"] == "none" for c in r["calls"])
    )
    latency = [c["elapsed_s"] for c in calls]
    tokens = [c["tokens"] for c in calls if c["error_class"] == "none"]
    statuses = [a["status"] for a in attempts if "status" in a]
    return {
        "repeats": repeats,
        "complete": complete and repeats > 0,
        "passes": passes,
        "all_pass": sorted(b for b in llm_bundles if passes.get(b) and all(passes[b])),
        # 이유는 보지 않고 판정만 기준대로인 묶음 수. 보고에서 비교용으로만 쓴다
        "verdict_only": sum(
            1
            for b in llm_bundles
            if (seen := [r["as_expected"] for r in bundle_rows if r["bundle_id"] == b])
            and all(seen)
        ),
        "calls": len(calls),
        "failures": failures,
        "latency": {
            "p50": percentile(latency, 0.5),
            "p95": percentile(latency, 0.95),
            "max": max(latency, default=None),
        },
        "tokens": {
            "min": min(tokens, default=None),
            "median": median(tokens) if tokens else None,
            "max": max(tokens, default=None),
        },
        "models": sorted({m for r in rows for m in r["model_reported"]}),
        "usage_models": sorted(
            {m for a in attempts for m in a.get("usage_models") or []}
        ),
        "api_key_sources": sorted(
            {str(a.get("api_key_source")) for a in attempts if "returncode" in a}
        ),
        "thinking_tokens": sum(a.get("thinking_tokens") or 0 for a in attempts),
        "cost_usd": round(sum(a.get("cost_usd") or 0 for a in attempts), 4),
        "http_429": statuses.count(429),
        "retry_after": [
            a["ratelimit"].get("retry-after")
            for a in attempts
            if a.get("status") == 429
        ],
        "groq_headers": [a["ratelimit"] for a in attempts if a.get("ratelimit")],
        "rate_limits": [i for a in attempts for i in a.get("rate_limits") or [] if i],
        "error_texts": sorted({c["error_text"] for c in calls if c["error_text"]}),
    }


def judge(stats: dict[str, dict]) -> dict[str, dict[str, tuple[bool, str]]]:
    """Claude 쪽마다 미리 정한 기준 다섯을 본다. 값은 (통과, 근거)다."""
    groq = stats["groq"]
    verdicts = {}
    for name, s in stats.items():
        if name == "groq" or not s["repeats"]:
            continue
        regressions = [
            b for b in groq["all_pass"] if not all(s["passes"].get(b) or [False])
        ]
        fixed = [b for b in KNOWN_GAPS if b in s["all_pass"]]
        failed_calls = sum(s["failures"].values())
        p95 = s["latency"]["p95"]
        verdicts[name] = {
            "complete": (
                s["complete"],
                f"반복 {s['repeats']}번을 모두 마침" if s["complete"] else "멈춤",
            ),
            "no_worse": (
                len(s["all_pass"]) >= len(groq["all_pass"]),
                f"{len(s['all_pass'])} ≥ Groq {len(groq['all_pass'])}",
            ),
            "no_regression": (not regressions, ", ".join(regressions) or "없음"),
            "fixes_gap": (bool(fixed), ", ".join(fixed) or "못 고침"),
            "no_failed_calls": (failed_calls == 0, f"{failed_calls}건"),
            "fast_enough": (
                p95 is not None and p95 <= P95_LIMIT_SECONDS,
                f"p95 {p95}초",
            ),
        }
    return verdicts


def recommend(verdicts: dict) -> tuple[str, list[str]]:
    """기준을 모두 넘은 모델 가운데 가장 작은 것. 없으면 Groq를 두고, 떨어진 기준을 모델마다 적는다."""
    qualified = [
        n for n in SIDES if n in verdicts and all(ok for ok, _ in verdicts[n].values())
    ]
    if qualified:
        return qualified[0], qualified
    return "groq", []


# 하루 수요(미리 정함). 평가 한 번은 개발용 18 + 재현 1 + 가린 묶음 약 11번을 부른다
SCENARIOS = {
    "오늘": {
        "passes": 3,
        "calls_per_pass": 18 + 1 + 11,
        "visitors": 30,
        "per_visitor": 5,
    },
    "최악": {"passes": 3, "calls_per_pass": 81 * 6, "visitors": 100, "per_visitor": 5},
}
DOCUMENTED_TOKENS_PER_DAY = 200_000


def demand(scenario: dict, tokens_per_call: float, seconds_per_call: float) -> dict:
    calls = (
        scenario["passes"] * scenario["calls_per_pass"]
        + scenario["visitors"] * scenario["per_visitor"]
    )
    return {
        "calls_per_day": calls,
        "tokens_per_day": round(calls * tokens_per_call),
        "tokens_per_pass": round(scenario["calls_per_pass"] * tokens_per_call),
        # 평가 한 번을 기다리지 않고 이어 부를 때 분당 토큰
        "unpaced_tokens_per_minute": round(tokens_per_call * 60 / seconds_per_call)
        if seconds_per_call
        else None,
    }


def fmt(value) -> str:
    if value is None:
        return "-"
    return f"{value:.2f}" if isinstance(value, float) else str(value)


def marks(passes: list[bool] | None) -> str:
    return "".join("O" if p else "X" for p in passes or []) or "-"


def groq_header_summary(headers: list[dict]) -> dict:
    def ints(key):
        return [int(h[key]) for h in headers if str(h.get(key, "")).isdigit()]

    return {
        "limit_requests": sorted(set(ints("x-ratelimit-limit-requests"))),
        "limit_tokens": sorted(set(ints("x-ratelimit-limit-tokens"))),
        "min_remaining_requests": min(
            ints("x-ratelimit-remaining-requests"), default=None
        ),
        "min_remaining_tokens": min(ints("x-ratelimit-remaining-tokens"), default=None),
        "other_keys": sorted(
            {k for h in headers for k in h}
            - {
                "x-ratelimit-limit-requests",
                "x-ratelimit-limit-tokens",
                "x-ratelimit-remaining-requests",
                "x-ratelimit-remaining-tokens",
                "x-ratelimit-reset-requests",
                "x-ratelimit-reset-tokens",
            }
        ),
    }


def claude_limit_summary(infos: list[dict]) -> str:
    if not infos:
        return "rate_limit_event 없음"
    statuses = sorted({str(i.get("status")) for i in infos})
    windows = {}
    for info in infos:
        for name, window in (info.get("unifiedWindows") or {}).items():
            windows.setdefault(name, []).append(window.get("utilization"))
    used = ", ".join(
        f"{n} {w[0]}→{w[-1]} (최대 {max(x for x in w if x is not None)})"
        for n, w in windows.items()
    )
    overage = sorted({str(i.get("overageStatus")) for i in infos})
    return f"상태 {statuses}, 사용률 {used}, 초과 사용 {overage}"


def summarize(out: Path, concurrent: bool = True) -> str:
    rows = load_rows(out)
    by_side = {n: [r for r in rows if r["side"] == n] for n in SIDES}
    by_side = {n: r for n, r in by_side.items() if r}
    llm_bundles = {
        r["bundle_id"] for r in rows if r["kind"] != "probe" and r["llm_calls"]
    }
    stats = {n: side_stats(r, llm_bundles) for n, r in by_side.items()}
    verdicts = judge(stats) if "groq" in stats else {}
    pick, qualified = recommend(verdicts)
    statuses = {
        n: json.loads(status_path(out, SIDES[n]).read_text("utf-8"))
        for n in by_side
        if status_path(out, SIDES[n]).exists()
    }

    md = [
        "# 모델 비교 결과",
        "",
        (
            f"LLM을 부르는 개발용 묶음 {len(llm_bundles)}개. 통과는 판정이 기준대로이고, 확인 불가 "
            "묶음이면 이유도 맞는 것이다(tests/test_dev_replay.py와 같다). "
            + (
                "지연은 쪽들을 동시에 돌려 잰 값이다."
                if concurrent
                else "지연은 프로세스 하나에서 쪽을 번갈아 차례로 불러 잰 값이다."
            )
        ),
        "",
    ]
    md += [
        "| 쪽 | 요청 모델 | 보고된 모델 | 상태 | 반복 | 모든 반복 통과 (판정만) | n02 | u03 | n03 | 호출 | 실패(종류) | 지연 p50/p95/max 초 | 토큰/호출 min/med/max | 생각 토큰 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for n, s in stats.items():
        fails = ", ".join(f"{k} {v}" for k, v in s["failures"].items() if v) or "0"
        lat, tok = s["latency"], s["tokens"]
        md.append(
            f"| {n} | {SIDES[n].model} | {', '.join(s['models']) or '-'} | {statuses.get(n, {}).get('state', '-')} "
            f"| {s['repeats']} | {len(s['all_pass'])}/{len(llm_bundles)} ({s['verdict_only']}) "
            f"| {marks(s['passes'].get(KNOWN_GAPS[0]))} | {marks(s['passes'].get(KNOWN_GAPS[1]))} "
            f"| {marks(s['passes'].get(CODE_GAP))} | {s['calls']} | {fails} "
            f"| {fmt(lat['p50'])}/{fmt(lat['p95'])}/{fmt(lat['max'])} "
            f"| {fmt(tok['min'])}/{fmt(tok['median'])}/{fmt(tok['max'])} | {s['thinking_tokens']} |"
        )

    md += ["", "## 묶음별 (O 통과, X 아님. 반복 순서)", ""]
    md += ["| 묶음 | " + " | ".join(stats) + " |", "| --- |" + " --- |" * len(stats)]
    for b in sorted(llm_bundles):
        md.append(
            f"| {b} | "
            + " | ".join(marks(s["passes"].get(b)) for s in stats.values())
            + " |"
        )

    md += ["", "## 점검", ""]
    other = {}
    for r in rows:
        if r["kind"] != "probe" and r["bundle_id"] not in llm_bundles:
            other.setdefault(r["bundle_id"], set()).add((r["verdict"], r["ok"]))
    differ = sorted(b for b, seen in other.items() if len(seen) > 1)
    md.append(
        f"- LLM을 부르지 않는 묶음 {len(other)}개: 모든 쪽과 반복에서 같음 = {not differ} {differ or ''}"
    )
    n03_passes = [n for n, s in stats.items() if any(s["passes"].get(CODE_GAP) or [])]
    md.append(f"- {CODE_GAP}가 통과한 쪽: {n03_passes or '없음'}")
    for n, s in stats.items():
        mismatched = [m for m in s["models"] if m != SIDES[n].model]
        md.append(
            f"- {n}: 답한 모델이 요청과 다름 {mismatched or '없음'}, 사용량에 잡힌 모델 {s['usage_models'] or '-'}, "
            f"인증 {s['api_key_sources'] or '-'}, 목록가 기준 비용 ${s['cost_usd']}"
        )

    md += ["", "## 기준 판정", ""]
    names = list(verdicts)
    md += ["| 기준 | " + " | ".join(names) + " |", "| --- |" + " --- |" * len(names)]
    for key in (
        "complete",
        "no_worse",
        "no_regression",
        "fixes_gap",
        "no_failed_calls",
        "fast_enough",
    ):
        md.append(
            f"| {key} | "
            + " | ".join(
                f"{'통과' if verdicts[n][key][0] else '실패'}: {verdicts[n][key][1]}"
                for n in names
            )
            + " |"
        )
    md += ["", f"권고: **{pick}** (기준을 모두 넘은 모델: {qualified or '없음'})", ""]

    md += ["## 한도", ""]
    if "groq" in stats:
        g = stats["groq"]
        headers = groq_header_summary(g["groq_headers"])
        md.append(
            f"- Groq 429 {g['http_429']}번, retry-after {g['retry_after'] or '-'}"
        )
        md.append(f"- Groq 헤더: {json.dumps(headers, ensure_ascii=False)}")
        ok_attempts = [
            c["elapsed_s"]
            for r in by_side["groq"]
            for c in r["calls"]
            if c["error_class"] == "none"
        ]
        tok = g["tokens"]
        for label, scenario in SCENARIOS.items():
            for which in ("median", "max"):
                if tok[which] is None or not ok_attempts:
                    continue
                d = demand(scenario, tok[which], median(ok_attempts))
                md.append(
                    f"- 수요 {label}, 호출당 토큰 {which} {tok[which]}: {json.dumps(d, ensure_ascii=False)}"
                )
        md.append(
            f"- 문서의 하루 토큰 한도 {DOCUMENTED_TOKENS_PER_DAY:,}. 헤더에는 하루 토큰 항목이 없다"
        )
    for n, s in stats.items():
        if SIDES[n].provider == "claude":
            md.append(
                f"- {n}: {claude_limit_summary(s['rate_limits'])}, 한도 실패 {s['failures']['limit']}건"
            )
    md += ["", "## 오류 글", ""]
    for n, s in stats.items():
        md += [f"- {n}: {t}" for t in s["error_texts"]]
    return "\n".join(md) + "\n"


# 엄격한 형식에서 판매 하나가 가져야 하는 키와 형. 값은 그 형이거나 null이다
CLAIM_TYPES = {"target": str, "sale_type": str, "discount_pct": int, "evidence": str}


def strict_problem(reply: str | None) -> str | None:
    """엄격한 형식에 어긋난 이유. 맞으면 None.

    답 전체가 JSON 객체 하나이고(앞뒤 공백만 허용, 코드 블록 표시 없음), 키는 claims 하나이고, claims는
    목록이고, 판매마다 키가 CLAIM_TYPES의 넷이고 값이 그 형이나 null이다. discount_pct에 참·거짓은 안 된다.
    """
    if reply is None:
        return "답 없음"
    try:
        data = json.loads(reply)
    except ValueError:
        return "답 전체가 JSON 하나가 아님"
    if not isinstance(data, dict) or set(data) != {"claims"}:
        return "맨 위가 claims 하나만 가진 객체가 아님"
    if not isinstance(data["claims"], list):
        return "claims가 목록이 아님"
    for claim in data["claims"]:
        if not isinstance(claim, dict) or set(claim) != set(CLAIM_TYPES):
            return "판매의 키가 target, sale_type, discount_pct, evidence가 아님"
        for key, kind in CLAIM_TYPES.items():
            if claim[key] is not None and type(claim[key]) is not kind:
                return f"{key}가 {type(claim[key]).__name__}"
    return None


def lenient_problem(reply: str | None) -> str | None:
    """에이전트의 파서(parse_reply와 parse_claims)가 받지 않는 이유. 받으면 None."""
    if reply is None:
        return "답 없음"
    try:
        parse_claims(ORIGINAL_PARSE_REPLY(reply))
    except LlmError as error:
        return str(error)
    return None


def replay_result(side: Side, path: Path, responses_dir: Path) -> tuple[str, list]:
    """이 쪽 모델의 저장된 응답을 재생한 (판정, 판정 항목 모양)."""
    client = LlmClient("recorded", responses_dir, False, side.provider, side.model)
    report = check_bundle(load_bundle(path), client)
    return report.verdict, signature(report)


def spread(values: list[float]) -> dict:
    return {
        "n": len(values),
        "p50": percentile(values, 0.5),
        "p95": percentile(values, 0.95),
        "max": max(values, default=None),
    }


def side_metrics(name: str, rows: list[dict], responses_dir: Path | None) -> dict:
    """한 쪽의 형식, 지연, 실패, 저장된 응답과의 일치, 기준대로를 모은다."""
    rows = [r for r in rows if r["kind"] != "probe"]
    calls = [(r, c) for r in rows for c in r["calls"]]
    stats = side_stats(rows, {r["bundle_id"] for r in rows})
    noncompliant = {"strict": [], "lenient": []}
    for r, c in calls:
        for kind, check in (("strict", strict_problem), ("lenient", lenient_problem)):
            if problem := check(c["reply"]):
                noncompliant[kind].append(
                    {
                        "bundle_id": r["bundle_id"],
                        "repeat": r["repeat"],
                        "problem": problem,
                        "reply": c["reply"],
                    }
                )
    claude_attempts = [
        a for _, c in calls for a in c["attempts"] if a.get("duration_api_ms")
    ]
    by_position: dict[int, list[float]] = {}
    for r, c in calls:
        by_position.setdefault(r.get("position", 0), []).append(c["elapsed_s"])

    replays, mismatches = {}, []
    if responses_dir is not None:
        side = SIDES[name]
        for bundle_id in sorted({r["bundle_id"] for r in rows}):
            [path] = dev_paths([bundle_id])
            replays[bundle_id] = replay_result(side, path, responses_dir)
        for r in rows:
            verdict, saved = replays[r["bundle_id"]]
            if (r["verdict"], r["findings"]) != (verdict, saved):
                mismatches.append(
                    {
                        "bundle_id": r["bundle_id"],
                        "repeat": r["repeat"],
                        "live": [r["verdict"], r["findings"]],
                        "saved": [verdict, saved],
                    }
                )
    bundles = sorted(stats["passes"])
    return {
        "side": name,
        "model": SIDES[name].model,
        "rows": len(rows),
        "calls": len(calls),
        "format": {
            kind: {"ok": len(calls) - len(found), "of": len(calls), "bad": found}
            for kind, found in noncompliant.items()
        },
        "latency_call": spread([c["elapsed_s"] for _, c in calls]),
        "latency_bundle": spread([r["elapsed_s"] for r in rows]),
        "latency_by_position": {
            str(p): median(v) for p, v in sorted(by_position.items())
        },
        # claude -p를 띄우고 닫는 데 든 시간. 벽시계 시간에서 CLI가 보고한 API 시간을 뺀다
        "cli_overhead": spread(
            [a["elapsed_s"] - a["duration_api_ms"] / 1000 for a in claude_attempts]
        ),
        "api_time": spread([a["duration_api_ms"] / 1000 for a in claude_attempts]),
        "errors": stats["failures"],
        "error_texts": stats["error_texts"],
        "http_429": stats["http_429"],
        "retry_after": stats["retry_after"],
        "groq_headers": groq_header_summary(stats["groq_headers"]),
        "claude_limits": claude_limit_summary(stats["rate_limits"]),
        "reproducibility": None
        if responses_dir is None
        else {
            "match": len(rows) - len(mismatches),
            "of": len(rows),
            "mismatches": mismatches,
        },
        "as_expected": {
            "rows_ok": sum(r["ok"] for r in rows),
            "of": len(rows),
            "bundles_all_ok": [b for b in bundles if all(stats["passes"][b])],
            "bundles": len(bundles),
            "passes": {b: marks(stats["passes"][b]) for b in bundles},
        },
    }


def share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "-"


def head_to_head(out: Path, replay_dirs: dict[str, Path]) -> tuple[str, dict]:
    """--interleaved 결과를 쪽마다 한 줄로 모은 표와 그 근거. (마크다운, JSON으로 쓸 값)."""
    rows = load_rows(out)
    names = [n for n in SIDES if any(r["side"] == n for r in rows)]
    data = {
        n: side_metrics(n, [r for r in rows if r["side"] == n], replay_dirs.get(n))
        for n in names
    }
    md = [
        "# 같은 묶음 나란히 비교",
        "",
        "프로세스 하나에서 반복마다, 묶음마다 쪽을 번갈아 차례로 불렀다(홀수 반복은 앞쪽 먼저, 짝수 반복은 뒤쪽 먼저).",
        "",
        "| 쪽 | 모델 | 형식 엄격 | 형식 관대 | 호출 p50/p95/max 초 | 묶음 p50/p95/max 초 | 실패 | 저장된 응답과 같음 | 기준대로 (줄, 모든 반복 묶음) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for n, m in data.items():
        f, call, bundle = m["format"], m["latency_call"], m["latency_bundle"]
        errors = ", ".join(f"{k} {v}" for k, v in m["errors"].items() if v) or "0"
        repro = m["reproducibility"]
        ok = m["as_expected"]
        md.append(
            f"| {n} | {m['model']} | {share(f['strict']['ok'], f['strict']['of'])} "
            f"| {share(f['lenient']['ok'], f['lenient']['of'])} "
            f"| {fmt(call['p50'])}/{fmt(call['p95'])}/{fmt(call['max'])} "
            f"| {fmt(bundle['p50'])}/{fmt(bundle['p95'])}/{fmt(bundle['max'])} | {errors} "
            f"| {share(repro['match'], repro['of']) if repro else '-'} "
            f"| {share(ok['rows_ok'], ok['of'])}, {len(ok['bundles_all_ok'])}/{ok['bundles']} |"
        )
    md += ["", "## 묶음별 기준대로 (O 통과, X 아님. 반복 순서)", ""]
    md += ["| 묶음 | " + " | ".join(names) + " |", "| --- |" + " --- |" * len(names)]
    for b in sorted({r["bundle_id"] for r in rows if r["kind"] != "probe"}):
        md.append(
            f"| {b} | "
            + " | ".join(data[n]["as_expected"]["passes"].get(b, "-") for n in names)
            + " |"
        )
    md += ["", "## 쪽마다", ""]
    for n, m in data.items():
        md.append(f"### {n}")
        md.append("")
        md.append(
            f"- 부른 순서별 호출 지연 중앙값(0이 먼저): {m['latency_by_position']}"
        )
        if m["cli_overhead"]["n"]:
            o, a = m["cli_overhead"], m["api_time"]
            md.append(
                f"- CLI 시간(벽시계 - API 시간) p50/p95/max: {fmt(o['p50'])}/{fmt(o['p95'])}/{fmt(o['max'])}초, "
                f"API 시간 p50/p95/max: {fmt(a['p50'])}/{fmt(a['p95'])}/{fmt(a['max'])}초 ({o['n']}번)"
            )
        if SIDES[n].provider == "groq":
            md.append(f"- 429 {m['http_429']}번, retry-after {m['retry_after'] or '-'}")
            md.append(f"- 헤더: {json.dumps(m['groq_headers'], ensure_ascii=False)}")
        else:
            md.append(f"- 사용 한도: {m['claude_limits']}")
        md.append(f"- 오류 글: {m['error_texts'] or '없음'}")
        for kind in ("strict", "lenient"):
            for bad in m["format"][kind]["bad"]:
                md.append(
                    f"- 형식 {kind} 어긋남: {bad['bundle_id']} 반복 {bad['repeat']}: {bad['problem']}: "
                    f"`{(bad['reply'] or '')[:200]}`"
                )
        for miss in (m["reproducibility"] or {}).get("mismatches", []):
            md.append(
                f"- 저장된 응답과 다름: {miss['bundle_id']} 반복 {miss['repeat']}: "
                f"실제 {json.dumps(miss['live'], ensure_ascii=False)} / 저장 {json.dumps(miss['saved'], ensure_ascii=False)}"
            )
        md.append("")
    return "\n".join(md), data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="결과 폴더(저장소 밖)")
    parser.add_argument("--sides", nargs="+", choices=list(SIDES), default=list(SIDES))
    parser.add_argument("--env-file", type=Path, default=REPO / ".env")
    parser.add_argument("--only", choices=list(SIDES), help=argparse.SUPPRESS)
    parser.add_argument("--summarize-only", action="store_true")
    parser.add_argument(
        "--interleaved",
        action="store_true",
        help="프로세스 하나에서 쪽을 번갈아 차례로 부른다",
    )
    parser.add_argument("--bundles", nargs="+", help="돌릴 개발용 묶음 아이디")
    parser.add_argument("--repeats", type=int, help="쪽마다 정한 반복 수 대신 쓴다")
    parser.add_argument(
        "--call-cap", type=int, help="--interleaved에서 쪽마다 호출 상한"
    )
    parser.add_argument(
        "--replay",
        nargs="+",
        default=[],
        metavar="쪽=폴더",
        help="저장된 응답 폴더. 실제 결과와 그 재생 결과를 견준다",
    )
    parser.add_argument(
        "--mode",
        choices=("live", "fake"),
        default="live",
        help="fake는 돈을 쓰지 않고 도구만 돌려 본다(LLM_FAKE)",
    )
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.is_relative_to(REPO):
        raise SystemExit("결과는 저장소 밖에 쓴다")
    out.mkdir(parents=True, exist_ok=True)
    sides = [SIDES[n] for n in args.sides]
    if args.repeats:
        sides = [replace(s, repeats=args.repeats) for s in sides]

    if args.interleaved:
        replay_dirs = {}
        for item in args.replay:
            name, _, folder = item.partition("=")
            replay_dirs[name] = Path(folder)
        if not args.summarize_only:
            if args.mode == "live" and any(s.provider == "groq" for s in sides):
                load_groq_key(args.env_file)
            install_recorders()
            run_interleaved(
                sides,
                out,
                args.repeats or min(s.repeats for s in sides),
                args.mode,
                args.bundles,
                call_cap=args.call_cap,
            )
        md, data = head_to_head(out, replay_dirs)
        (out / "compare.md").write_text(md, encoding="utf-8", newline="\n")
        (out / "compare.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        (out / "summary.md").write_text(
            summarize(out, concurrent=False), encoding="utf-8", newline="\n"
        )
        return

    if args.only:
        side = SIDES[args.only]
        if side.provider == "groq":
            load_groq_key(args.env_file)
        install_recorders()
        run_side(side, out)
        return
    if not args.summarize_only:
        children = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "tools.compare_models",
                    "--out",
                    str(out),
                    "--env-file",
                    str(args.env_file),
                    "--only",
                    name,
                ],
                cwd=REPO,
            )
            for name in args.sides
        ]
        for child in children:
            child.wait()
    (out / "summary.md").write_text(summarize(out), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
