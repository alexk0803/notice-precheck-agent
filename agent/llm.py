"""LLM 호출. 환경 변수 LLM_MODE로 방식을, LLM_PROVIDER로 모델을 고른다.

- live: LLM_PROVIDER(claude, groq)의 모델을 실제로 부른다. record=True면 응답을 묶음 폴더의
  responses/에 저장한다.
- recorded: 저장된 응답을 재생한다.
- recorded_or_live: 저장된 응답이 있으면 재생하고, 없으면 live처럼 실제로 부른다. 데모가 쓴다.
- fake: 환경 변수 LLM_FAKE(error, timeout, broken_json)가 고른 실패를 일부러 낸다.

저장된 응답을 재생하지 않은 호출(live, recorded_or_live의 실제 호출, fake)은 live_calls로 세고,
live_limit을 넘으면 부르지 않는다. 화면이 접속마다 남은 횟수를 넘긴다.

어느 방식이든 실패는 LlmError로 올린다. 검사는 이것을 확인 불가로 바꾼다.
"""

import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# 모델 이름은 여기 한 곳에만 둔다. claude는 대회 계정의 Claude Code 헤드리스(claude -p), groq는 Groq API다.
# 12/10 비교로 기본을 claude-sonnet-5-5로 바꿨다(구현 계획서 2.1)
PROVIDERS = {"claude": "claude-sonnet-5-5", "groq": "openai/gpt-oss-120b"}
DEFAULT_PROVIDER = "claude"
MODEL = PROVIDERS[DEFAULT_PROVIDER]
API_URL = "https://api.groq.com/openai/v1/chat/completions"
MODES = ("live", "recorded", "recorded_or_live", "fake")
FAKE_FAILURES = ("error", "timeout", "broken_json")

# 호출 한 건에 쓰는 시간 상한(초). 묶음 하나를 1분 안에 끝내야 한다(NFR-04)
CALL_BUDGET_SECONDS = 50
# 일시적인 서버 오류는 짧게 기다리고 다시 보낸다
RETRY_STATUSES = (500, 502, 503, 504)
BACKOFF_SECONDS = (1, 2, 4, 8)
# 한도 초과(429)는 retry-after만큼 기다린다. 12/8 실측: Groq 무료의 분당 8,000토큰은 쓴 만큼 몇 초 만에
# 다시 채워진다. 하루 한도에 걸리면 retry-after가 시간 상한보다 길어서, 기다리지 않고 LimitReached를 올린다
# 12/8 실측: 성공 응답은 1초 안팎이다. 다시 보낼 때 남은 시간이 이보다 적으면 보내지 않는다
MIN_ATTEMPT_SECONDS = 5
USER_AGENT = "notice-precheck-agent"
# 실제 호출 상한(접속마다 횟수, Groq 하루 한도)에 닿았을 때 화면과 근거 행의 이유에 쓰는 말
LIMIT_MESSAGE = "오늘 실제 호출 한도를 다 썼어요"


class LlmError(Exception):
    """호출이 실패했거나 응답을 쓸 수 없다."""


class RecordingNotFound(LlmError):
    """recorded 방식에서 이 호출의 저장된 응답이 없다."""


class LimitReached(LlmError):
    """실제 호출 상한에 닿아 부르지 않았다. 이유는 LIMIT_MESSAGE로 시작한다."""


def recording_key(model: str, instruction: str, text: str) -> str:
    """저장된 응답의 파일 이름. (모델, 지시문, 문구) 중 하나라도 바뀌면 달라진다."""
    joined = f"{model}\n{instruction}\n{text}"
    return hashlib.sha256(joined.encode()).hexdigest()[:16]


@dataclass
class LlmClient:
    """check_bundle에 넘기는 호출 객체. calls, live_calls, total_tokens는 지금까지의 누계다.

    calls는 재생까지 센 호출 수, live_calls는 재생하지 않고 부른 수다. live_limit이 있으면
    live_calls가 거기에 닿은 뒤로는 부르지 않고 LimitReached를 올린다.
    """

    mode: str
    responses_dir: Path | None = None
    record: bool = False
    provider: str = DEFAULT_PROVIDER
    model: str = MODEL
    live_limit: int | None = None
    calls: int = 0
    live_calls: int = 0
    total_tokens: int = 0

    @property
    def can_call_live(self) -> bool:
        """저장된 응답 말고 실제로(fake면 가짜로) 부를 수 있는 방식인지."""
        return self.mode != "recorded"

    def extract(self, instruction: str, text: str) -> dict:
        """지시문과 문구를 보내고 JSON 객체 응답을 돌려준다."""
        self.calls += 1
        if self.mode == "recorded":
            response, tokens = self._replay(instruction, text)
        elif self.mode == "recorded_or_live":
            try:
                response, tokens = self._replay(instruction, text)
            except RecordingNotFound:
                response, tokens = self._call(instruction, text)
        else:
            response, tokens = self._call(instruction, text)
        self.total_tokens += tokens
        return response

    def _call(self, instruction: str, text: str) -> tuple[dict, int]:
        """저장된 응답 없이 부른다. fake면 가짜 실패를, 아니면 LLM_PROVIDER의 모델을 부른다."""
        if self.live_limit is not None and self.live_calls >= self.live_limit:
            raise LimitReached(
                f"{LIMIT_MESSAGE} (이 접속에서 쓸 수 있는 실제 호출을 다 씀)"
            )
        self.live_calls += 1
        live = {"groq": groq_reply, "claude": claude_reply}[self.provider]
        try:
            reply, tokens = (
                fake_reply()
                if self.mode == "fake"
                else live(self.model, instruction, text)
            )
        except TimeoutError as error:
            raise LlmError(
                f"모델 응답 시간 초과 ({CALL_BUDGET_SECONDS}초 안에 답이 없음)"
            ) from error
        except OSError as error:
            raise LlmError(f"모델 연결 실패: {error}") from error
        except ValueError as error:
            raise LlmError("모델 응답을 읽을 수 없음") from error
        response = parse_reply(reply)
        if self.record:
            self._save(instruction, text, response, tokens)
        return response, tokens

    def _path(self, instruction: str, text: str) -> Path:
        key = recording_key(self.model, instruction, text)
        return Path(self.responses_dir) / f"{key}.json"

    def _replay(self, instruction: str, text: str) -> tuple[dict, int]:
        if self.responses_dir is None:
            raise RecordingNotFound("저장된 응답 폴더가 정해지지 않음")
        path = self._path(instruction, text)
        if not path.exists():
            raise RecordingNotFound(
                "이 문구의 저장된 응답이 없음. 저장된 응답만 재생하는 방식이라 "
                f"실제로 부르지 않았음 ({path.name})"
            )
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["response"], saved["total_tokens"]

    def _save(self, instruction: str, text: str, response: dict, tokens: int):
        path = self._path(instruction, text)
        path.parent.mkdir(parents=True, exist_ok=True)
        saved = {
            "model": self.model,
            "instruction_sha256": hashlib.sha256(instruction.encode()).hexdigest(),
            "text": text,
            "response": response,
            "total_tokens": tokens,
        }
        path.write_text(
            json.dumps(saved, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )


def make_llm(
    responses_dir,
    record: bool = False,
    live_limit: int | None = None,
    default_provider: str = DEFAULT_PROVIDER,
) -> LlmClient:
    """환경 변수 LLM_MODE(없으면 recorded)와 LLM_PROVIDER(없으면 default_provider)로 호출 객체를 만든다.

    responses_dir은 묶음 폴더의 responses/다. live_limit은 재생하지 않고 부를 수 있는 횟수다.
    default_provider는 평가와 도구가 쓰는 claude다. 데모 화면만 groq를 넘긴다(app/limits.py).
    """
    mode = os.environ.get("LLM_MODE", "recorded")
    if mode not in MODES:
        raise ValueError(f"LLM_MODE는 {', '.join(MODES)} 중 하나다 (지금: {mode})")
    provider = os.environ.get("LLM_PROVIDER", default_provider)
    if provider not in PROVIDERS:
        raise ValueError(
            f"LLM_PROVIDER는 {', '.join(PROVIDERS)} 중 하나다 (지금: {provider})"
        )
    if mode == "fake" and os.environ.get("LLM_FAKE", "error") not in FAKE_FAILURES:
        raise ValueError(f"LLM_FAKE는 {', '.join(FAKE_FAILURES)} 중 하나다")
    if record and mode != "live":
        raise ValueError("응답 저장은 LLM_MODE=live에서만 한다")
    return LlmClient(
        mode, Path(responses_dir), record, provider, PROVIDERS[provider], live_limit
    )


def parse_reply(reply: str) -> dict:
    """모델의 답 문자열을 JSON 객체로 읽는다."""
    reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply.strip())
    try:
        data = json.loads(reply)
    except ValueError as error:
        raise LlmError("모델 응답이 JSON이 아님") from error
    if not isinstance(data, dict):
        raise LlmError("모델 응답이 JSON 객체가 아님")
    return data


def fake_reply() -> tuple[str, int]:
    """LLM_FAKE가 고른 실패를 낸다. 기본은 error다."""
    failure = os.environ.get("LLM_FAKE", "error")
    if failure == "timeout":
        raise TimeoutError("가짜 시간 초과")
    if failure == "broken_json":
        return '{"claims": [', 0
    raise LlmError("모델 호출 실패 (가짜 HTTP 503)")


def post_json(url, headers, body, timeout):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            **headers,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                response.status,
                response.headers,
                json.loads(response.read().decode()),
            )
    except urllib.error.HTTPError as error:
        return error.code, error.headers, None


def retry_wait(status, headers, attempts):
    """다시 보내기 전에 기다릴 초. 다시 보내지 않을 오류면 None."""
    if attempts > len(BACKOFF_SECONDS):
        return None
    if status == 429:
        try:
            return float(headers.get("retry-after"))
        except (TypeError, ValueError):
            return None
    if status in RETRY_STATUSES:
        return BACKOFF_SECONDS[attempts - 1] * random.uniform(0.8, 1.2)
    return None


def groq_reply(model: str, instruction: str, text: str) -> tuple[str, int]:
    """Groq에 한 번 묻고 (답 문자열, 쓴 토큰 수)를 돌려준다. 재시도와 시간 상한을 지킨다."""
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise LlmError("실제 호출 키 GROQ_API_KEY가 없음")
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": text},
        ],
        "temperature": 0,
        "reasoning_effort": "low",
        "response_format": {"type": "json_object"},
    }
    deadline = time.monotonic() + CALL_BUDGET_SECONDS
    attempts = 0
    while True:
        attempts += 1
        remaining = max(deadline - time.monotonic(), 1)
        status, headers, data = post_json(
            API_URL, {"Authorization": f"Bearer {key}"}, body, remaining
        )
        if status == 200:
            break
        wait = retry_wait(status, headers, attempts)
        # 분당 한도는 몇 초 만에 다시 차므로, 시간 상한보다 오래 기다리라면 하루 한도다(구현 계획서 2.2)
        if status == 429 and wait is not None and wait > CALL_BUDGET_SECONDS:
            raise LimitReached(
                f"{LIMIT_MESSAGE} (Groq 하루 한도, HTTP 429, {wait:.0f}초 뒤 다시 열림)"
            )
        if wait is None:
            raise LlmError(f"모델 호출 실패 (HTTP {status}, {attempts}회 시도)")
        if deadline - (time.monotonic() + wait) < MIN_ATTEMPT_SECONDS:
            raise LlmError(
                f"시간 상한 안에 다시 보낼 수 없음 (마지막 HTTP {status}, {attempts}회 시도)"
            )
        time.sleep(wait)
    choices = data.get("choices") or []
    message = (choices[0].get("message") or {}) if choices else {}
    reply = message.get("content") or ""
    tokens = (data.get("usage") or {}).get("total_tokens") or 0
    return reply, tokens


def claude_command() -> str:
    """claude 실행 파일. CLAUDE_CLI, PATH, claude-agent-sdk 패키지에 든 것 순서로 찾는다."""
    found = os.environ.get("CLAUDE_CLI") or shutil.which("claude")
    if found:
        return found
    # 데모 서버에는 claude-agent-sdk 패키지에 든 실행 파일만 있다
    spec = importlib.util.find_spec("claude_agent_sdk")
    if spec and spec.origin:
        bundled = Path(spec.origin).parent / "_bundled" / "claude"
        if bundled.exists():
            return str(bundled)
    raise LlmError("claude CLI를 찾을 수 없음")


# 바깥 Claude Code 세션이 하위 프로세스에 물려주는 값(CLAUDECODE, CLAUDE_EFFORT, 세션 아이디 등)은 넘기지 않는다.
# 넘기면 중첩 실행으로 막히거나 생각 정도가 바뀌어, 어디서 돌렸느냐에 따라 답이 달라진다.
# ANTHROPIC_API_KEY도 뺀다. .env에 있으면 python -m agent가 읽어 들이고, CLI가 대회 계정 대신 그 키로 부른다
CLAUDE_ENV_KEEP = frozenset(
    {"CLAUDE_CLI", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"}
)


def claude_env() -> dict[str, str]:
    """claude -p에 넘길 환경 변수. 실행 파일, 인증, 로그인 위치 말고는 CLAUDE로 시작하는 값을 뺀다."""
    return {
        name: value
        for name, value in os.environ.items()
        if name in CLAUDE_ENV_KEEP
        or not (name.startswith("CLAUDE") or name == "ANTHROPIC_API_KEY")
    }


def claude_reply(model: str, instruction: str, text: str) -> tuple[str, int]:
    """대회 계정의 Claude Code를 헤드리스로 한 번 부르고 (답 문자열, 쓴 토큰 수)를 돌려준다.

    도구와 MCP를 끄고 빈 폴더에서 돌려서, 저장소의 CLAUDE.md나 설정이 끼어들지 않는다. 바깥 세션의 환경 변수도
    넘기지 않는다(claude_env).
    지시문은 파일로, 문구는 표준 입력으로 넘긴다. 인증은 로그인한 계정이나 CLAUDE_CODE_OAUTH_TOKEN이다.
    재시도는 CLI가 하고, 여기서는 시간 상한만 지킨다.
    """
    command = claude_command()
    with tempfile.TemporaryDirectory(prefix="claude-call-") as folder:
        prompt_file = Path(folder) / "instruction.txt"
        prompt_file.write_text(instruction, encoding="utf-8")
        try:
            done = subprocess.run(
                [
                    command,
                    "-p",
                    "--model",
                    model,
                    "--output-format",
                    "json",
                    "--tools",
                    "",
                    "--strict-mcp-config",
                    "--no-session-persistence",
                    "--setting-sources",
                    "project",
                    "--system-prompt-file",
                    str(prompt_file),
                ],
                input=text.encode("utf-8"),
                capture_output=True,
                cwd=folder,
                env=claude_env(),
                timeout=CALL_BUDGET_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("claude 응답 시간 초과") from error
    try:
        data = json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise LlmError(f"claude 호출 실패 (종료 코드 {done.returncode})")
    if done.returncode != 0 or data.get("is_error"):
        detail = str(data.get("result") or data.get("subtype") or done.returncode)[:80]
        raise LlmError(f"claude 호출 실패 ({detail})")
    usage = data.get("usage") or {}
    tokens = sum(
        usage.get(key) or 0
        for key in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
            "output_tokens",
        )
    )
    return data.get("result") or "", tokens
