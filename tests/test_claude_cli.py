"""Claude Code 헤드리스 호출(LLM_PROVIDER=claude). 실제 claude는 부르지 않고 가짜 실행 파일로 시험한다."""

import json
import os
import sys
from pathlib import Path

import pytest
from stub_llm import claim, findings_of

from agent import LlmClient, check_bundle, load_bundle, make_llm
from agent import llm as llm_module
from agent.discount import INSTRUCTIONS
from agent.llm import PROVIDERS

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
POPEYE = load_bundle(DEV / "dev-sale-popeye.json")
POPEYE_CLAIM = claim("あなただけのセール", "わんわんポップアイ", 30, "30%OFF")
CLAUDE_MODEL = PROVIDERS["claude"]

# 가짜 claude. FAKE_CLAUDE_PLAN의 출력을 내고, 받은 것을 FAKE_CLAUDE_SEEN에 적는다
FAKE_CLI = """
import json, os, sys, time
from pathlib import Path
plan = json.loads(Path(os.environ["FAKE_CLAUDE_PLAN"]).read_text(encoding="utf-8"))
args = sys.argv[1:]
prompt_file = Path(args[args.index("--system-prompt-file") + 1])
seen = {
    "args": args,
    "instruction": prompt_file.read_text(encoding="utf-8"),
    "stdin": sys.stdin.buffer.read().decode("utf-8"),
    "cwd_files": sorted(os.listdir(os.getcwd())),
    "prompt_folder": str(prompt_file.parent.resolve()),
    "cwd": str(Path(os.getcwd()).resolve()),
    "claude_env": sorted(k for k in os.environ if k.startswith(("CLAUDE", "ANTHROPIC"))),
    "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"),
}
Path(os.environ["FAKE_CLAUDE_SEEN"]).write_text(json.dumps(seen), encoding="utf-8")
time.sleep(plan["sleep"])
sys.stdout.buffer.write(plan["stdout"].encode("utf-8"))
sys.exit(plan["code"])
"""


def result(reply, is_error=False):
    """claude -p --output-format json이 내는 결과 한 줄."""
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": is_error,
            "result": reply,
            "usage": {
                "input_tokens": 2,
                "cache_creation_input_tokens": 700,
                "cache_read_input_tokens": 800,
                "output_tokens": 300,
            },
        },
        ensure_ascii=False,
    )


GOOD = result(json.dumps({"claims": [POPEYE_CLAIM]}, ensure_ascii=False))


def claude(responses_dir=None, record=False):
    return LlmClient("live", responses_dir, record, "claude", CLAUDE_MODEL)


def discount_status(report):
    return [f.status for f in findings_of(report, "discount")]


@pytest.fixture
def fake_claude(monkeypatch, tmp_path):
    """CLAUDE_CLI를 가짜 실행 파일로 바꾼다. (출력 정하기, 받은 것 읽기)를 돌려준다."""
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    if os.name == "nt":
        cli = tmp_path / "fake_claude.cmd"
        cli.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        cli = tmp_path / "fake_claude"
        cli.write_text(f"#!{sys.executable}\n{FAKE_CLI}", encoding="utf-8")
        cli.chmod(0o755)
    plan, seen = tmp_path / "plan.json", tmp_path / "seen.json"
    monkeypatch.setenv("CLAUDE_CLI", str(cli))
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", str(plan))
    monkeypatch.setenv("FAKE_CLAUDE_SEEN", str(seen))

    def answer(stdout, code=0, sleep=0):
        plan.write_text(
            json.dumps({"stdout": stdout, "code": code, "sleep": sleep}),
            encoding="utf-8",
        )

    yield answer, lambda: json.loads(seen.read_text(encoding="utf-8"))


def test_claude_answer_is_checked_like_groq(fake_claude):
    answer, _ = fake_claude
    answer(GOOD)
    report = check_bundle(POPEYE, claude())
    assert discount_status(report) == ["critical"]
    assert report.verdict == "blocked"
    assert (report.llm.model, report.llm.calls) == (CLAUDE_MODEL, 1)
    assert report.llm.total_tokens == 1802


def test_claude_call_is_isolated_from_repo_and_session(fake_claude, monkeypatch):
    """지시문은 파일로, 공지는 표준 입력으로 가고, 빈 폴더에서 도구 없이 돈다."""
    answer, seen = fake_claude
    answer(GOOD)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-token-for-tests")
    check_bundle(POPEYE, claude())
    got = seen()
    assert got["instruction"] == INSTRUCTIONS["ja"]
    assert got["stdin"] == POPEYE["wording"]["notice"]["ja"]
    assert INSTRUCTIONS["ja"] not in got["args"]
    assert got["args"][got["args"].index("--model") + 1] == CLAUDE_MODEL
    assert got["args"][got["args"].index("--tools") + 1] == ""
    assert got["cwd"] == got["prompt_folder"]
    assert got["cwd_files"] == ["instruction.txt"]
    assert not Path(got["prompt_folder"]).exists()
    assert "CLAUDECODE" not in got["claude_env"]
    assert got["token"] == "fake-token-for-tests"


def test_claude_call_drops_parent_session_settings(fake_claude, monkeypatch):
    """바깥 Claude Code 세션의 값과 API 키는 넘기지 않는다. 어느 셸에서 돌려도 같은 설정으로 부른다."""
    answer, seen = fake_claude
    answer(GOOD)
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "ANTHROPIC")) and name != "CLAUDE_CLI":
            monkeypatch.delenv(name)
    parent_session = (
        "CLAUDECODE",
        "CLAUDE_EFFORT",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_ENTRYPOINT",
        "ANTHROPIC_API_KEY",
    )
    for name in parent_session:
        monkeypatch.setenv(name, "from-parent-session")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-token-for-tests")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "login-folder")
    report = check_bundle(POPEYE, claude())
    assert discount_status(report) == ["critical"]
    assert seen()["claude_env"] == [
        "CLAUDE_CLI",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CONFIG_DIR",
    ]
    # 부른 쪽의 환경은 그대로 둔다
    assert os.environ["CLAUDE_EFFORT"] == "from-parent-session"


# (가짜 claude의 출력, 종료 코드, 늦게 답하는 초)
FAILURE_CASES = [
    pytest.param(
        result("Claude AI usage limit reached", is_error=True), 1, 0, id="한도 초과"
    ),
    pytest.param("not json", 0, 0, id="JSON이 아닌 출력"),
    pytest.param("", 1, 0, id="출력 없이 실패"),
    pytest.param(result(""), 0, 0, id="빈 답"),
    pytest.param(result("claims를 찾지 못했어요"), 0, 0, id="답이 JSON이 아님"),
    pytest.param(GOOD, 0, 3, id="시간 상한 초과"),
]


@pytest.mark.parametrize(("stdout", "code", "sleep"), FAILURE_CASES)
def test_claude_failure_never_releases(fake_claude, monkeypatch, stdout, code, sleep):
    answer, _ = fake_claude
    answer(stdout, code, sleep)
    monkeypatch.setattr(llm_module, "CALL_BUDGET_SECONDS", 1)
    report = check_bundle(POPEYE, claude())
    assert discount_status(report) == ["unverifiable"]
    assert [f.stage for f in findings_of(report, "discount")] == ["call"]
    assert report.verdict == "blocked"


def test_missing_cli_is_unverifiable(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_CLI", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(llm_module.importlib.util, "find_spec", lambda name: None)
    report = check_bundle(POPEYE, claude())
    assert discount_status(report) == ["unverifiable"]
    assert report.verdict == "blocked"


def test_recordings_are_kept_per_model(fake_claude, tmp_path):
    """Claude로 기록한 응답은 Groq 재생에 쓰이지 않는다."""
    answer, _ = fake_claude
    answer(GOOD)
    responses = tmp_path / "responses"
    check_bundle(POPEYE, claude(responses, record=True))
    groq_replay = check_bundle(
        POPEYE, LlmClient("recorded", responses, model=PROVIDERS["groq"])
    )
    claude_replay = check_bundle(POPEYE, LlmClient("recorded", responses))
    assert discount_status(groq_replay) == ["unverifiable"]
    assert discount_status(claude_replay) == ["critical"]


@pytest.mark.parametrize(
    ("provider", "model"),
    [(None, CLAUDE_MODEL), ("claude", CLAUDE_MODEL), ("groq", PROVIDERS["groq"])],
)
def test_make_llm_picks_provider(monkeypatch, tmp_path, provider, model):
    monkeypatch.setenv("LLM_MODE", "live")
    if provider is None:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("LLM_PROVIDER", provider)
    llm = make_llm(tmp_path)
    assert (llm.provider, llm.model) == (provider or "claude", model)


def test_default_replays_saved_responses_without_claude_cli(monkeypatch):
    """배포한 데모는 LLM Secrets 없이 기본값(recorded, claude)으로 돈다. claude CLI가 없어도 저장된 응답을 재생한다."""
    for name in ("LLM_MODE", "LLM_PROVIDER", "CLAUDE_CLI", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(llm_module.importlib.util, "find_spec", lambda name: None)
    llm = make_llm(DEV / "responses")
    report = check_bundle(POPEYE, llm)
    assert (llm.mode, llm.model) == ("recorded", "claude-sonnet-5-5")
    assert discount_status(report) == ["critical"]
    assert (report.llm.calls, report.llm.live_calls) == (1, 0)


def test_make_llm_rejects_unknown_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        make_llm(tmp_path)
