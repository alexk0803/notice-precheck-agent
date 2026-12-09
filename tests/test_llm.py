"""LLM 호출 방식 넷. 실제 Groq와 Claude는 부르지 않고 가짜 서버, 저장된 응답, 일부러 낸 실패로 시험한다."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from stub_llm import (
    claim,
    claude_answer,
    findings_of,
    install_fake_claude,
    install_fake_groq,
)

from agent import LlmClient, check_bundle, load_bundle, make_llm
from agent import llm as llm_module
from agent.llm import LIMIT_MESSAGE, PROVIDERS, recording_key

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
POPEYE = load_bundle(DEV / "dev-sale-popeye.json")
POPEYE_CLAIM = claim("あなただけのセール", "わんわんポップアイ", 30, "30%OFF")
GROQ_MODEL = PROVIDERS["groq"]
GOOD_REPLY = {
    "model": GROQ_MODEL,
    "choices": [
        {
            "message": {
                "content": json.dumps({"claims": [POPEYE_CLAIM]}, ensure_ascii=False)
            }
        }
    ],
    "usage": {"total_tokens": 321},
}
EMPTY_REPLY = {"model": GROQ_MODEL, "choices": [{"message": {"content": ""}}]}


def discount_status(report):
    return [f.status for f in findings_of(report, "discount")]


def groq(mode, responses_dir=None, record=False):
    """LLM_PROVIDER=groq로 만든 것과 같은 호출 객체. 기본 공급자는 claude다."""
    return LlmClient(mode, responses_dir, record, "groq", GROQ_MODEL)


@pytest.fixture
def fake_groq(monkeypatch):
    """차례대로 정해 둔 응답을 내는 가짜 Groq 서버. 마지막 응답은 계속 반복한다."""
    script, received, waits = [], [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            status, headers, body = script.pop(0) if len(script) > 1 else script[0]
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(body or {"error": {"message": "fake"}}).encode()
            )

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(
        llm_module, "API_URL", f"http://127.0.0.1:{server.server_port}/chat"
    )
    monkeypatch.setenv("GROQ_API_KEY", "fake-key-for-tests")
    monkeypatch.setattr(llm_module.time, "sleep", waits.append)
    yield script, received, waits
    server.shutdown()
    server.server_close()


# (정해 둔 응답, 기대 판정, 서버가 받은 요청 수, 기다린 횟수)
CALL_CASES = [
    pytest.param(
        [(429, {"retry-after": "2"}, None), (200, {}, GOOD_REPLY)],
        "critical",
        2,
        1,
        id="429 뒤 성공",
    ),
    pytest.param(
        [(429, {"retry-after": "3600"}, None)],
        "unverifiable",
        1,
        0,
        id="하루 한도라 기다리지 않음",
    ),
    pytest.param(
        [(429, {"retry-after": "46"}, None)],
        "unverifiable",
        1,
        0,
        id="기다리면 시간 상한을 넘음",
    ),
    pytest.param(
        [(429, {}, None)], "unverifiable", 1, 0, id="429인데 retry-after가 없음"
    ),
    pytest.param([(503, {}, None)], "unverifiable", 5, 4, id="계속 503"),
    pytest.param(
        [(503, {}, None), (503, {}, None), (200, {}, GOOD_REPLY)],
        "critical",
        3,
        2,
        id="503 두 번 뒤 성공",
    ),
    pytest.param([(400, {}, None)], "unverifiable", 1, 0, id="400은 다시 보내지 않음"),
    pytest.param([(200, {}, EMPTY_REPLY)], "unverifiable", 1, 0, id="빈 응답"),
]


@pytest.mark.parametrize(("steps", "want", "requests", "wait_count"), CALL_CASES)
def test_live_call_failure_never_releases(fake_groq, steps, want, requests, wait_count):
    script, received, waits = fake_groq
    script[:] = steps
    report = check_bundle(POPEYE, groq("live"))
    assert discount_status(report) == [want]
    assert report.verdict == "blocked"
    assert len(received) == requests
    assert len(waits) == wait_count
    assert report.llm.calls == 1
    if want == "critical":
        assert report.llm.total_tokens == 321


def test_live_sends_notice_to_configured_model(fake_groq):
    script, received, _ = fake_groq
    script[:] = [(200, {}, GOOD_REPLY)]
    check_bundle(POPEYE, groq("live"))
    [body] = received
    assert body["model"] == GROQ_MODEL
    assert body["messages"][1]["content"] == POPEYE["wording"]["notice"]["ja"]


def test_missing_key_is_unverifiable(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    report = check_bundle(POPEYE, groq("live"))
    assert discount_status(report) == ["unverifiable"]
    assert report.verdict == "blocked"


def test_recorded_replays_what_live_recorded(fake_groq, tmp_path):
    script, received, _ = fake_groq
    script[:] = [(200, {}, GOOD_REPLY)]
    live = check_bundle(POPEYE, groq("live", tmp_path, record=True))
    [saved] = tmp_path.glob("*.json")
    assert set(json.loads(saved.read_text(encoding="utf-8"))) == {
        "model",
        "instruction_sha256",
        "text",
        "response",
        "total_tokens",
    }

    replayed = check_bundle(POPEYE, groq("recorded", tmp_path))
    assert len(received) == 1
    assert replayed.findings == live.findings
    assert replayed.verdict == "blocked"
    assert (replayed.llm.mode, replayed.llm.total_tokens) == ("recorded", 321)


def test_recorded_without_recording_is_unverifiable(tmp_path):
    report = check_bundle(POPEYE, LlmClient("recorded", tmp_path))
    assert discount_status(report) == ["unverifiable"]
    assert report.verdict == "blocked"


def test_recording_key_changes_with_instruction():
    text = POPEYE["wording"]["notice"]["ja"]
    assert recording_key(GROQ_MODEL, "a", text) != recording_key(GROQ_MODEL, "b", text)


@pytest.mark.parametrize("failure", ["error", "timeout", "broken_json"])
def test_fake_failures_never_release(monkeypatch, tmp_path, failure):
    monkeypatch.setenv("LLM_MODE", "fake")
    monkeypatch.setenv("LLM_FAKE", failure)
    report = check_bundle(POPEYE, make_llm(tmp_path))
    assert discount_status(report) == ["unverifiable"]
    assert report.verdict == "blocked"


def test_make_llm_defaults_to_recorded(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_MODE", raising=False)
    assert make_llm(tmp_path).mode == "recorded"


@pytest.mark.parametrize(
    ("env", "record"),
    [
        ({"LLM_MODE": "online"}, False),
        ({"LLM_MODE": "recorded"}, True),
        ({"LLM_MODE": "fake", "LLM_FAKE": "slow"}, False),
    ],
)
def test_make_llm_rejects_bad_settings(monkeypatch, tmp_path, env, record):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        make_llm(tmp_path, record=record)


POPEYE_35 = {
    **POPEYE,
    "wording": {
        "notice": {
            "ja": POPEYE["wording"]["notice"]["ja"].replace("30%OFF", "35%OFF"),
            "ko": "-",
        }
    },
}
CLAIM_35 = claim("あなただけのセール", "わんわんポップアイ", 35, "35%OFF")


def discount_reasons(report):
    return [f.reason for f in findings_of(report, "discount")]


def test_recorded_or_live_replays_saved_wording_and_calls_on_new(monkeypatch):
    claude = install_fake_claude(monkeypatch, claude_answer([CLAIM_35]))
    llm = LlmClient("recorded_or_live", DEV / "responses")

    saved = check_bundle(POPEYE, llm)
    assert discount_reasons(saved) == ["공지는 30%, 설정은 10%"]
    assert claude.requests == [] and llm.live_calls == 0

    new = check_bundle(POPEYE_35, llm)
    assert discount_reasons(new) == ["공지는 35%, 설정은 10%"]
    assert len(claude.requests) == 1 and llm.live_calls == 1
    assert (new.llm.calls, new.llm.total_tokens) == (1, 1234)


def test_live_limit_stops_new_wording_but_not_replay(monkeypatch):
    claude = install_fake_claude(monkeypatch, claude_answer([CLAIM_35]))
    llm = LlmClient("recorded_or_live", DEV / "responses", live_limit=1)
    check_bundle(POPEYE_35, llm)

    limited = check_bundle(POPEYE_35, llm)
    assert discount_status(limited) == ["unverifiable"]
    assert limited.verdict == "blocked"
    [reason] = discount_reasons(limited)
    assert reason.startswith(LIMIT_MESSAGE)
    assert len(claude.requests) == 1 and llm.live_calls == 1

    assert discount_status(check_bundle(POPEYE, llm)) == ["critical"]


def test_fake_calls_count_toward_live_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODE", "fake")
    llm = make_llm(tmp_path, live_limit=1)
    [first] = discount_reasons(check_bundle(POPEYE, llm))
    [second] = discount_reasons(check_bundle(POPEYE, llm))
    assert first == "모델 호출 실패 (가짜 HTTP 503)"
    assert second.startswith(LIMIT_MESSAGE)


@pytest.mark.parametrize(
    ("steps", "reason"),
    [
        (
            [(429, {"retry-after": "3600"}, None)],
            f"{LIMIT_MESSAGE} (Groq 하루 한도, HTTP 429, 3600초 뒤 다시 열림)",
        ),
        (
            [(429, {"retry-after": "46"}, None)],
            "시간 상한 안에 다시 보낼 수 없음 (마지막 HTTP 429, 1회 시도)",
        ),
        ([(503, {}, None)], "모델 호출 실패 (HTTP 503, 5회 시도)"),
    ],
    ids=["하루 한도", "분당 한도가 시간 상한에 걸림", "계속 503"],
)
def test_groq_daily_limit_is_told_apart(monkeypatch, steps, reason):
    install_fake_groq(monkeypatch, *steps)
    report = check_bundle(POPEYE, groq("live"))
    assert discount_reasons(report) == [reason]
    assert report.verdict == "blocked"


def test_make_llm_accepts_recorded_or_live(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODE", "recorded_or_live")
    llm = make_llm(tmp_path, live_limit=5)
    assert (llm.mode, llm.live_limit, llm.can_call_live) == (
        "recorded_or_live",
        5,
        True,
    )
