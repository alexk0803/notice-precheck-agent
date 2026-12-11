"""LLM 붙여 넣기 비교(W34)를 돌리고 사람 비교와 같은 방식으로 채점한다. 구현 계획서 3.6.

    python -m eval.paste --run-id 2026-12-12-paste-sonnet --model claude-sonnet-5-5
    python -m eval.paste --score 2026-12-12-paste-sonnet

--run-id는 재현 13과 가린 13을 질문 둘(공지만, 묶음 전체)로 한 번씩 claude -p에 붙여 넣는다(모두 52번).
LLM_MODE=live일 때만 부르고, 같은 실행 이름과 같은 모델은 다시 돌리지 않는다. 답은 eval/private/<run-id>/에만 쓴다.
--score는 답을 기준 답안과 쌍·값으로 채점하고(구현 계획서 3.4) 비교표 수치 파일에 합계 두 줄을 쓴다.
둘 다 eval.final이 쓴 마지막 평가 세 회차의 결과가 있어야 돈다. 화면에는 개수만 내고 가린 묶음의 이름과 글은 내지 않는다.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path

from agent.__main__ import load_dotenv
from agent.llm import PROVIDERS, LlmError, claude_command, claude_env
from agent.wording import original_lang
from app.view import COMPARISON_COLUMNS, COMPARISON_ROWS
from eval.comparison import COMPARISON, set_row, time_cell
from eval.final import PREFLIGHT_INSTRUCTION, PREFLIGHT_TEXT, RUN_ID, collect
from eval.human.render import ANSWER_HEADER, DOCS, TABLES, bundle_digest
from eval.human.render import rows as field_rows
from eval.human.tally import PLACE, commit_id, normalize, squeeze
from eval.score import kind_of, pair_text

REPO = Path(__file__).resolve().parent.parent
PRIVATE = REPO / "eval" / "private"
RESULTS = REPO / "eval" / "results"
KST = timezone(timedelta(hours=9), "KST")

# 에이전트와 같은 모델과, claude -p로 고를 수 있는 가장 센 모델(CONTRIBUTING.md "평가").
# 12/10 모델 비교(구현 계획서 2.1)가 이 계정의 claude -p로 부를 수 있다고 확인한 Fable 5.2다
SAME_MODEL = PROVIDERS["claude"]
STRONGER_MODEL = "claude-fable-5-2"
MODELS = (SAME_MODEL, STRONGER_MODEL)
# 마지막 평가 세 회차(eval/FINAL.md). eval.final이 쓴 이 회차들의 결과가 모두 있어야 실행과 채점이 돈다
FINAL_RUNS = ("2026-12-12-a1", "2026-12-12-a2", "2026-12-12-a3")
# 붙여 넣기 한 번의 시간 상한(초). 에이전트의 호출 상한(50초)보다 길게 둬서 상한 때문에 답을 잃지 않는다.
# Fable 5.2는 생각이 늘 켜져 있어 한 번이 몇 분 걸릴 수 있다(구현 계획서 3.6)
CALL_SECONDS = 600
# manifest.json의 종류. 마지막 평가(eval.final)의 manifest와 가른다
RUN_KIND = "eval.paste"

MODES = {"notice": "공지만", "bundle": "묶음 전체"}
METHOD = {"notice": COMPARISON_ROWS[1], "bundle": COMPARISON_ROWS[2]}
# 공지만 쪽에 넣는 문서. 고객에게 나가는 문구 셋이다(GLOSSARY.md "문구")
WORDING = ("notice", "entry_form", "push")
# 답의 칸은 사람 카드 answers.csv의 판단부터 메모까지와 같다
ANSWER_FIELDS = tuple(ANSWER_HEADER[3:])
JUDGMENT, WORDING_REF, WORDING_VALUE, OTHER_REF, OTHER_VALUE, MEMO = ANSWER_FIELDS
JUDGMENTS = ("어긋남", "확인 불가", "문제 없음")

# 질문 문장. 12/12에 돌리기 전에 정해 구현 계획서 3.6에 글자 그대로 둔다. 바꾸면 tests/test_paste.py가 잡는다
NOTICE_QUESTION = """\
아래는 게임 이벤트를 내보내기 전의 문구예요. 공지, 응모 폼, PUSH 가운데 이 이벤트에 있는 것만 들어 있어요. 문구만 보고 틀린 곳이 있으면 찾아 주세요. 설정 같은 다른 자료는 넣지 않았어요.

- 문구에 적힌 값이 문구의 다른 곳과 맞는지 봐 주세요. 숫자, 날짜, 요일, 기간, 이름, 조건, 태그 같은 값이에요.
- 날짜 옆에 요일이 있으면 그 날짜의 실제 요일과 맞는지도 봐 주세요.
- 이름은 글자 하나까지 맞춰 봐 주세요. 띄어쓰기와 전각·반각 차이는 같은 것으로 봐요.

답은 JSON 배열 하나로만 적어 주세요. 배열 앞뒤에 다른 글을 쓰지 마세요.

- 원소 하나가 답 한 줄이에요. 키는 "판단", "문구 쪽", "문구 값", "대조 쪽", "대조 값", "메모" 여섯이고, 값은 모두 글자예요.
- 판단은 "어긋남", "확인 불가", "문제 없음" 가운데 하나예요.
- 어긋남: 문구의 값과 맞춰 본 값이 달라요. 어긋난 곳마다 원소를 하나씩 적어요.
- 확인 불가: 문구의 값이 빠졌거나 하나로 정할 수 없어서 맞춰 볼 수 없어요. 무엇이 없는지 메모에 적어요. 다른 자료를 넣지 않은 것은 확인 불가로 치지 않아요.
- 문제 없음: 맞춰 본 값이 모두 같아요. 원소 하나만 적고 나머지 칸은 비워요.
- 위치는 자료에 붙은 번호로 "공지 3줄"처럼 적어요.
- 값은 자료에 적힌 글자 그대로 옮겨 적어요.
- 어떻게 고칠지, 얼마나 심각한지는 적지 않아도 돼요.

아래는 적는 예예요. 실제 자료의 내용이 아니에요.

[{"판단": "어긋남", "문구 쪽": "공지 2줄", "문구 값": "30%", "대조 쪽": "PUSH 1줄", "대조 값": "20%", "메모": ""}]"""

BUNDLE_QUESTION = """\
아래는 게임 이벤트를 내보내기 전의 자료예요. 문구(공지, 응모 폼, PUSH)와 이전 공지, 설정, 아이템 정보, 발송 대상 가운데 이 이벤트에 있는 것만 들어 있어요. 틀린 곳이 있으면 찾아 주세요.

- 문구에 적힌 값이 표나 다른 문구의 값과 같은지 봐 주세요. 숫자, 날짜, 요일, 기간, 이름, 조건, 태그 같은 값이에요.
- 날짜 옆에 요일이 있으면 그 날짜의 실제 요일과 맞는지도 봐 주세요.
- 이전 공지가 있으면 이번 문구와도 맞춰 봐 주세요. 이전 공지에 있던 항목이 이번 문구에서 빠졌어도 어긋남이에요.
- 이름은 글자 하나까지 맞춰 봐 주세요. 띄어쓰기와 전각·반각 차이는 같은 것으로 봐요.

답은 JSON 배열 하나로만 적어 주세요. 배열 앞뒤에 다른 글을 쓰지 마세요.

- 원소 하나가 답 한 줄이에요. 키는 "판단", "문구 쪽", "문구 값", "대조 쪽", "대조 값", "메모" 여섯이고, 값은 모두 글자예요.
- 판단은 "어긋남", "확인 불가", "문제 없음" 가운데 하나예요.
- 어긋남: 문구의 값과 표나 다른 문구의 값이 달라요. 어긋난 곳마다 원소를 하나씩 적어요.
- 확인 불가: 문구에 적힌 값을 맞춰 볼 값이 자료에 없어요. 무엇이 없는지 메모에 적어요.
- 문제 없음: 맞춰 본 값이 모두 같아요. 원소 하나만 적고 나머지 칸은 비워요.
- 위치는 자료에 붙은 번호로 적어요. 문구는 "공지 3줄"처럼, 표는 "S4"(설정), "I2"(아이템 정보), "A1"(발송 대상)처럼 적어요.
- 값은 자료에 적힌 글자 그대로 옮겨 적어요.
- 어떻게 고칠지, 얼마나 심각한지는 적지 않아도 돼요.

아래는 적는 예예요. 실제 자료의 내용이 아니에요.

[{"판단": "어긋남", "문구 쪽": "공지 2줄", "문구 값": "30%", "대조 쪽": "S3", "대조 값": "10", "메모": ""}]"""

QUESTIONS = {"notice": NOTICE_QUESTION, "bundle": BUNDLE_QUESTION}


class PasteError(ValueError):
    """가린 묶음의 이름과 글이 없는 오류. 화면에는 이 오류의 글만 그대로 낸다."""


# ---- 붙여 넣는 자료


def material(bundle: dict, mode: str) -> str:
    """붙여 넣는 자료. 사람 카드(eval/human/render.py)와 같은 이름과 번호를 붙이고 원문만 싣는다.

    문구는 '공지 3줄: 원문', 표는 'S4 항목: 값'이다. 카드처럼 이벤트 이름, 출처, 한국어 대역은 넣지 않는다.
    공지만(notice)은 문구 셋만, 묶음 전체(bundle)는 이전 공지와 표까지 넣는다.
    """
    lang = original_lang(bundle)
    parts = []
    for key, name in DOCS.items():
        if mode == "notice" and key not in WORDING:
            continue
        doc = (
            bundle.get(key) if key == "previous_notice" else bundle["wording"].get(key)
        )
        if not doc:
            continue
        # 카드는 원문과 대역을 같은 줄에 놓고 긴 쪽까지 번호를 붙인다. 번호를 맞추려고 같은 수만큼 적는다
        texts = [doc[lang].splitlines()]
        if lang != "ko" and doc.get("ko"):
            texts.append(doc["ko"].splitlines())
        lines = (pair[0] for pair in zip_longest(*texts, fillvalue=""))
        parts.append(
            "\n".join(
                [f"## {name}"]
                + [f"{name} {n}줄: {line}" for n, line in enumerate(lines, start=1)]
            )
        )
    if mode == "bundle":
        for key, (name, prefix) in TABLES.items():
            if key not in bundle:
                continue
            # 카드처럼 빈 표는 "값이 없어요."로 싣는다
            body = (
                [
                    f"{prefix}{n} {field}: {text}"
                    for n, (field, text) in enumerate(field_rows(bundle[key]), start=1)
                ]
                if bundle[key]
                else ["값이 없어요."]
            )
            parts.append("\n".join([f"## {name}", *body]))
    return "\n\n".join(parts) + "\n"


# ---- claude -p 한 번


def paste_call(
    model: str, question: str, text: str, timeout: float = CALL_SECONDS
) -> dict:
    """claude -p에 질문과 자료를 한 번 붙여 넣고 답과 쓴 양을 돌려준다. 다시 보내지 않는다.

    에이전트의 claude_reply와 같이 도구와 MCP를 끄고 빈 폴더에서 돌린다. 저장소의 CLAUDE.md나 설정,
    바깥 세션의 환경 변수가 끼어들지 않는다(claude_env). 질문은 파일로, 자료는 표준 입력으로 넘긴다.
    """
    record = {
        "ok": False,
        "reply": "",
        "error": None,
        "usage": {},
        "cost_usd": None,
        "models_used": [],
    }
    command = claude_command()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="claude-paste-") as folder:
        question_file = Path(folder) / "question.txt"
        question_file.write_text(question, encoding="utf-8")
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
                    str(question_file),
                ],
                input=text.encode("utf-8"),
                capture_output=True,
                cwd=folder,
                env=claude_env(),
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            done = None
            record["error"] = f"시간 초과 ({timeout:.0f}초)"
        except OSError as error:
            done = None
            record["error"] = f"실행 실패 ({type(error).__name__})"
    record["elapsed_seconds"] = round(time.monotonic() - started, 2)
    if done is None:
        return record
    try:
        data = json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        data = None
    if not isinstance(data, dict):
        record["error"] = f"claude 출력이 JSON이 아님 (종료 코드 {done.returncode})"
        return record
    record.update(
        reply=str(data.get("result") or ""),
        usage=data.get("usage") or {},
        cost_usd=data.get("total_cost_usd"),
        models_used=sorted(data.get("modelUsage") or {}),
    )
    if done.returncode != 0 or data.get("is_error"):
        record["error"] = f"claude 호출 실패 ({data.get('subtype') or done.returncode})"
        return record
    record["ok"] = True
    return record


# ---- 막음


def is_final_result(text: str, run_id: str) -> bool:
    """eval.final이 끝까지 돌고 쓴 그 회차의 공개 결과인가.

    첫 줄이 eval.final.summary의 '# <날짜> 마지막 평가 <회차>'이고 성공 기준이 있어야 한다.
    매일 평가 결과(eval/results/2026-12-09.md)에도 '## 성공 기준'이 있어서 첫 줄까지 본다.
    """
    first = text.lstrip("\ufeff").split("\n", 1)[0].rstrip()
    title = rf"# \d{{4}}-\d{{2}}-\d{{2}} 마지막 평가 {re.escape(run_id)}"
    return bool(re.fullmatch(title, first)) and "\n## 성공 기준\n" in text


def missing_final_runs(results: Path, run_ids) -> list[str]:
    """eval.final이 쓴 공개 결과(eval/results/<run-id>.md)가 없는 마지막 평가 회차."""
    missing = []
    for run_id in run_ids:
        try:
            text = (Path(results) / f"{run_id}.md").read_text(encoding="utf-8")
        except OSError:
            text = ""
        if not is_final_result(text, run_id):
            missing.append(run_id)
    return missing


def check_final_runs(results: Path, run_ids):
    if not all(RUN_ID.fullmatch(run_id) for run_id in run_ids):
        raise PasteError("마지막 평가 회차에는 안전한 실행 이름을 준다")
    missing = missing_final_runs(results, run_ids)
    if missing:
        raise PasteError(
            "가린 묶음이 들어 있어 마지막 평가 세 회차가 끝난 뒤에만 돈다."
            " eval.final이 쓴 마지막 평가 결과(첫 줄 '# <날짜> 마지막 평가 <회차>'와"
            f" 성공 기준)가 없는 회차: {', '.join(missing)}"
        )


def check_live():
    load_dotenv()
    mode = os.environ.get("LLM_MODE")
    if mode != "live":
        raise PasteError(
            f"붙여 넣기 실행은 LLM_MODE=live에서만 claude -p를 부른다 (지금: {mode or '없음'})"
        )


def input_digests(collected) -> dict:
    """묶음과 기준 답안의 내용 확인 번호. 줄바꿈만 바뀌어도 같다(render.bundle_digest)."""
    return {
        f"{folder}/{path.name}": {
            "bundle": bundle_digest(path),
            "expected": bundle_digest(answer_path),
        }
        for folder, path, answer_path, _, _ in collected
    }


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def answer_path(root: Path, mode: str, folder: str, bundle_path: Path) -> Path:
    return root / "answers" / mode / folder / f"{bundle_path.stem}.json"


def runs_of_model(private: Path, model: str) -> list[str]:
    """private 아래에서 이 모델로 시작한 붙여 넣기 실행의 이름. 마지막 평가 회차의 manifest는 빼고 본다."""
    found = []
    for manifest in sorted(Path(private).glob("*/manifest.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            isinstance(data, dict)
            and data.get("kind") == RUN_KIND
            and data.get("model") == model
        ):
            found.append(manifest.parent.name)
    return found


def first_json(text: str, opener: str):
    """글에서 opener('['나 '{')로 시작해 JSON으로 읽히는 값을 앞에서부터 하나씩 낸다."""
    decoder = json.JSONDecoder()
    for match in re.finditer(re.escape(opener), text):
        try:
            yield decoder.raw_decode(text, match.start())[0]
        except ValueError:
            continue


def unfenced(reply: str) -> str:
    """코드 울타리(```)를 벗긴 답 글."""
    return re.sub(r"^```[^\n]*\n|\n?```\s*$", "", (reply or "").strip())


def preflight_ok(reply: str) -> bool:
    """사전 확인의 답이 {"status":"ok"}인가. 앞뒤 글과 코드 울타리는 건너뛴다."""
    return any(
        isinstance(data, dict) and data.get("status") == "ok"
        for data in first_json(unfenced(reply), "{")
    )


# ---- 실행


def run_paste(
    collected,
    run_id: str,
    model: str,
    *,
    private: Path = PRIVATE,
    results: Path = RESULTS,
    after=FINAL_RUNS,
):
    """묶음마다 질문 둘로 한 번씩 붙여 넣는다. 답은 private/<run-id>/에만 쓰고 화면에는 개수만 낸다."""
    check_live()
    if not RUN_ID.fullmatch(run_id):
        raise PasteError("실행 이름은 영문 소문자·숫자·하이픈이다")
    if model not in MODELS:
        raise PasteError(f"모델은 {', '.join(MODELS)} 가운데 하나다")
    check_final_runs(results, after)
    root = Path(private) / run_id
    if root.exists():
        raise PasteError(
            "이미 시작했거나 저장한 실행이다. 같은 실행 이름은 다시 돌리지 않는다"
        )
    earlier = runs_of_model(private, model)
    if earlier:
        # 모델마다 실행 하나다. 다른 이름으로 다시 돌려 앞 실행을 대체하지 않는다(구현 계획서 3.6)
        raise PasteError(
            f"{model}로 시작한 붙여 넣기 실행이 이미 있다: {', '.join(earlier)}."
            " 같은 모델은 다시 돌리지 않고, 멈췄으면 까닭을 결과에 적는다"
        )
    # 자료는 부르기 전에 모두 만든다. 중간에 멈춰 다시 돌릴 수 없는 반쪽 실행을 남기지 않는다
    pasted = [
        (mode, entry, material(entry[3], mode)) for mode in MODES for entry in collected
    ]
    try:
        probe = paste_call(model, PREFLIGHT_INSTRUCTION, PREFLIGHT_TEXT, timeout=120)
    except LlmError as error:
        raise PasteError(f"Claude 사전 확인 실패: {error}") from None
    if not probe["ok"]:
        raise PasteError(f"Claude 사전 확인 실패: {probe['error']}")
    if not preflight_ok(probe["reply"]):
        raise PasteError('Claude 사전 확인 실패: 답이 {"status":"ok"}가 아니다')

    root.mkdir(parents=True)
    started = datetime.now(KST)
    manifest = {
        "kind": RUN_KIND,
        "run_id": run_id,
        "model": model,
        "date": started.date().isoformat(),
        "started_at": started.isoformat(timespec="seconds"),
        "commit": commit_id(),
        "call_seconds": CALL_SECONDS,
        "questions": {
            mode: {
                "label": MODES[mode],
                "sha256": hashlib.sha256(QUESTIONS[mode].encode()).hexdigest(),
            }
            for mode in MODES
        },
        "inputs": input_digests(collected),
    }
    write_json(root / "manifest.json", manifest)
    total, failed = len(pasted), 0
    for done, (mode, (folder, path, _, _, _), text) in enumerate(pasted, start=1):
        record = {
            "mode": mode,
            "folder": folder,
            "bundle_id": path.stem,
            "model": model,
            "started_at": datetime.now(KST).isoformat(timespec="seconds"),
            "material": text,
        }
        record |= paste_call(model, QUESTIONS[mode], text)
        write_json(answer_path(root, mode, folder, path), record)
        failed += not record["ok"]
        print(f"붙여 넣기 {done}/{total}", flush=True)
    manifest |= {
        "finished_at": datetime.now(KST).isoformat(timespec="seconds"),
        "calls": total,
        "failed": failed,
    }
    write_json(root / "manifest.json", manifest)
    counts = ", ".join(f"{MODES[mode]} {len(collected)}묶음" for mode in MODES)
    print(
        f"붙여 넣기 실행 {run_id} ({model}, {manifest['date']}): {counts},"
        f" 모두 {total}번 불렀고 호출 실패 {failed}"
    )
    print(
        f"답은 eval/private/{run_id}/에만 있다. 채점: python -m eval.paste --score {run_id}"
    )


# ---- 답 읽기


@dataclass(frozen=True)
class AnswerLine:
    """모델 답의 한 줄. 사람 카드 answers.csv의 판단부터 메모까지와 같다."""

    judgment: str | None  # 세 판단 가운데 하나. 읽지 못하면 None
    wording_ref: str = ""
    wording_value: str = ""
    other_ref: str = ""
    other_value: str = ""
    memo: str = ""


def cell(item: dict, key: str) -> str:
    value = item.get(key)
    return "" if value is None else str(value).strip()


def answer_lines(data) -> tuple[AnswerLine, ...] | None:
    """JSON 값 하나를 답 줄로. 판단을 하나도 못 읽으면 None."""
    if isinstance(data, dict):
        data = next(
            (v for v in data.values() if isinstance(v, list)),
            [data] if JUDGMENT in data else None,
        )
    if not isinstance(data, list):
        return None
    lines = tuple(
        AnswerLine(
            normalize(cell(item, JUDGMENT)),
            cell(item, WORDING_REF),
            cell(item, WORDING_VALUE),
            cell(item, OTHER_REF),
            cell(item, OTHER_VALUE),
            cell(item, MEMO),
        )
        for item in data
        if isinstance(item, dict)
    )
    return lines if any(line.judgment for line in lines) else None


def parse_answer(reply: str) -> tuple[AnswerLine, ...] | None:
    """모델 답에서 JSON 배열을 읽는다. 판단을 하나도 못 읽으면 None.

    코드 울타리(```)와 앞뒤 글은 건너뛴다. '[참고]'나 '[1]'처럼 대괄호가 든 글이 앞뒤에 와도
    '['마다 JSON을 읽어 보고, 판단이 든 첫 배열을 쓴다.
    """
    text = unfenced(reply)
    try:
        whole = [json.loads(text)]
    except ValueError:
        whole = []
    for data in (*whole, *first_json(text, "[")):
        lines = answer_lines(data)
        if lines:
            return lines
    return None


def judgment_of(lines) -> str | None:
    """묶음 하나의 판단. 어긋남이 한 줄이라도 있으면 어긋남, 다음은 확인 불가, 그다음 문제 없음이다."""
    found = {line.judgment for line in lines or ()}
    return next((j for j in JUDGMENTS if j in found), None)


# ---- 값 맞춰 보기


def nfkc(text) -> str:
    return unicodedata.normalize("NFKC", str(text))


def plain(text) -> str:
    """NFKC로 맞추고 소문자로 바꾼 뒤 공백, 문장 부호, 제어 글자를 지운다. 기호(★, ～, +)는 남긴다."""
    return "".join(
        ch for ch in nfkc(text).casefold() if unicodedata.category(ch)[0] not in "PZC"
    )


NUMBER = re.compile(r"\d+(?:\.\d+)?")
NUMERIC = re.compile(r"[\d.,\s]+")
YMD = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")
MD = re.compile(r"(?<![\d/.\-])(\d{1,2})\s*(?:/|月)\s*(\d{1,2})(?![\d/])")
MD_KO = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")
HM = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
H_WORD = re.compile(r"(?<!\d)(\d{1,2})\s*[時시](?:\s*(\d{1,2})\s*[分분])?")
OFFSET = re.compile(r"[+-]\d{2}:\d{2}$")
ITEM_SPLIT = re.compile(r"[/、,・。;\n]+")
FALSE_WORDS = ("아니요", "아니오", "불가", "false", "不可", "対象外", "いいえ", "×")
TRUE_WORDS = ("예", "true", "yes", "가능", "허용", "可能", "可", "対象", "はい", "○")


def numbers_in(text) -> set[float]:
    """글에 든 수. 1,000처럼 세 자리 쉼표는 지운다."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", nfkc(text))
    return {float(n) for n in NUMBER.findall(text)}


def dates_in(text) -> set[tuple[int, int]]:
    """글에 든 (월, 일). 2026-01-01, 1/1, 1月1日, 1월 1일을 읽고 연도는 보지 않는다."""
    text = nfkc(text)
    found = set()
    for pattern, (m, d) in ((YMD, (2, 3)), (MD, (1, 2)), (MD_KO, (1, 2))):
        for match in pattern.finditer(text):
            month, day = int(match.group(m)), int(match.group(d))
            if 1 <= month <= 12 and 1 <= day <= 31:
                found.add((month, day))
    return found


def times_in(text) -> set[tuple[int, int]]:
    """글에 든 (시, 분). 12:00, 18時, 18시 30분을 읽는다."""
    text = nfkc(text)
    found = {(int(h), int(m)) for h, m in HM.findall(text)}
    found |= {(int(h), int(m or 0)) for h, m in H_WORD.findall(text)}
    return {(h, m) for h, m in found if h <= 24 and m < 60}


def moment_of(value) -> tuple[set, set] | None:
    """기준 값의 날짜와 시각. 시간대(+09:00)는 뺀다. 둘 다 없으면 None."""
    text = OFFSET.sub("", nfkc(value).strip())
    dates, times = dates_in(text), times_in(text)
    return (dates, times) if dates or times else None


def truth_of(text) -> bool | None:
    """예·아니요 같은 글을 참·거짓으로. 카드는 참을 '예', 거짓을 '아니요'로 싣는다."""
    word = plain(text)
    if any(w in word for w in FALSE_WORDS):
        return False
    if any(w in word for w in TRUE_WORDS):
        return True
    return None


def items_of(text) -> set[str]:
    """목록 값(특전 등)을 항목으로 나눈다."""
    return {p for p in (plain(part) for part in ITEM_SPLIT.split(nfkc(text))) if p}


def comparable(expected) -> bool:
    """기준 값을 글자로 맞춰 볼 수 있는가. 수, 참·거짓, 날짜, 시각이면 참이다.

    이름, 조건, 특전 같은 글은 모델이 말을 바꿔 적을 수 있어서, 값이 안 맞아도 사람이 본다.
    """
    if isinstance(expected, bool | int | float):
        return True
    return bool(NUMERIC.fullmatch(nfkc(expected))) or moment_of(expected) is not None


def value_matches(text, expected) -> bool:
    """답에 적은 값이 기준 답안의 값과 같은가(구현 계획서 3.2의 값 규칙을 답 글에 맞게 넓힌 것).

    수는 글에 든 수 가운데 하나가 같으면, 날짜·시각은 기준의 (월, 일)과 (시, 분)이 글에 모두 있으면 맞다.
    그 밖의 글은 NFKC로 맞추고 공백과 문장 부호를 뺀 뒤, 기준 값이 답 글에 들어 있거나 답 글의 항목이
    모두 기준 값의 항목이면 맞다.
    """
    text = "" if text is None else str(text)
    if expected is None or not text.strip():
        return False
    if isinstance(expected, bool):
        return truth_of(text) is expected
    if isinstance(expected, int | float):
        return float(expected) in numbers_in(text)
    moment = moment_of(expected)
    if moment is not None:
        dates, times = moment
        return dates <= dates_in(text) and times <= times_in(text)
    want = plain(expected)
    if want and want in plain(text):
        return True
    parts = items_of(text)
    return bool(parts) and parts <= items_of(expected)


# 기준 답안 ref의 문서마다 답의 위치로 받는 카드 칸. 문구 셋은 서로 바꿔 적어도 받는다.
# 재현 묶음의 ref가 push인데 카드에는 공지로 실린 경우가 있다(repro-2026-01-31-push-time)
WORDING_PLACES = frozenset({"공지", "응모폼", "push"})
REF_PLACES = {
    "notice": WORDING_PLACES,
    "entry_form": WORDING_PLACES,
    "push": WORDING_PLACES,
    "previous_notice": frozenset({"이전공지"}),
    "event_settings": frozenset({"s"}),
    "item_info": frozenset({"i"}),
    "audience_summary": frozenset({"a"}),
}


def place_kind(ref: str) -> str | None:
    """'공지 3줄', 'S4(할인율)' 같은 위치에서 카드 칸의 종류(공지, s 등)만 꺼낸다. 줄 번호는 보지 않는다."""
    match = PLACE.search(squeeze(nfkc(ref or "")))
    if match is None:
        return None
    doc, _, table, _ = match.groups()
    return doc or table


def side_fit(side: dict, ref: str, value: str) -> str:
    """기준 쌍의 한 쪽과 답의 한 쪽. full(위치·값 맞음), value(값만), place(위치만, 값이 글이라 사람이 봄), none."""
    place = place_kind(ref) in REF_PLACES[side["ref"].split("[", 1)[0]]
    if value_matches(value, side["value"]):
        return "full" if place else "value"
    if place and not comparable(side["value"]):
        return "place"
    return "none"


def unsure(fits: list[str]) -> bool:
    """사람이 정할 줄. 한 쪽은 맞고 다른 쪽은 값이 글이라 못 견줬거나, 값은 둘 다 맞는데 위치가 다르다."""
    return "none" not in fits and ("full" in fits or all(f == "value" for f in fits))


def line_status(pair: dict, line: AnswerLine) -> str:
    """답 한 줄이 기준 쌍 하나를 hit(잡음), unsure(사람이 정함), none(못 맞힘) 가운데 무엇으로 맞히는가.

    기준 두 쪽은 답의 서로 다른 두 쪽(문구 쪽, 대조 쪽)에 맞춘다. 요일 쌍처럼 기준 두 쪽이 공지 한 줄에
    같이 있으면 답의 한 쪽이 두 쪽을 함께 맞힌다. 그때는 답의 다른 쪽 값이 기준 값 하나와 같아야 잡은 것이고,
    비었거나 다르면 무엇과 견줬는지 모르니 사람이 정한다(구현 계획서 3.6).
    """
    sides = pair["sides"]
    answer = (
        (line.wording_ref, line.wording_value),
        (line.other_ref, line.other_value),
    )
    fit = [[side_fit(side, ref, value) for ref, value in answer] for side in sides]
    crossed = ([fit[0][0], fit[1][1]], [fit[0][1], fit[1][0]])
    if any(all(f == "full" for f in fits) for fits in crossed):
        return "hit"
    for one in (0, 1):
        if fit[0][one] == fit[1][one] == "full":
            other = answer[1 - one][1]
            if any(value_matches(other, side["value"]) for side in sides):
                return "hit"
            return "unsure"
    return "unsure" if any(unsure(fits) for fits in crossed) else "none"


def pair_statuses(pairs, lines) -> list[str]:
    """기준 쌍마다 found(잡음), check(확인 필요), missed(못 잡음). lines는 어긋남 줄이다.

    답 한 줄이 쌍의 두 쪽을 위치와 값으로 모두 맞히면 잡은 것이다(구현 계획서 3.4의 쌍 모두와 값).
    한 줄이 두 쌍을 맞혀도 둘 다 잡은 것으로 친다. 어느 쌍을 맞힌 줄은 다른 쌍의 확인 필요로 쓰지 않는다.
    """
    lines = list(lines)
    status = [[line_status(pair, line) for line in lines] for pair in pairs]
    used = {j for row in status for j, s in enumerate(row) if s == "hit"}
    statuses = []
    for row in status:
        if "hit" in row:
            statuses.append("found")
        elif any(s == "unsure" and j not in used for j, s in enumerate(row)):
            statuses.append("check")
        else:
            statuses.append("missed")
    return statuses


def reason_match(missing, lines) -> bool:
    """확인 불가 줄이 기준 답안의 빠진 곳마다 그 문서·표의 칸을 가리키는가. 값은 빠졌으니 위치 종류만 본다."""
    kinds = {
        place_kind(ref)
        for line in lines or ()
        if line.judgment == "확인 불가"
        for ref in (line.wording_ref, line.other_ref)
    }
    return all(kinds & REF_PLACES[ref.split("[", 1)[0]] for ref in missing)


# ---- 채점


STATUS_LABEL = {"found": "잡음", "check": "확인 필요", "missed": "못 잡음"}
DECISION = {"잡음": "found", "못잡음": "missed"}
REVIEW_HEADER = ["방법", "묶음", "쌍", "자동 판정", "기준 쌍", "답 줄", "판단", "이유"]


@dataclass(frozen=True)
class BundleResult:
    mode: str
    folder: str
    bundle_id: str
    kind: str
    judgment: str | None  # 답을 읽지 못했으면(호출 실패 포함) None
    call_ok: bool
    elapsed_seconds: float | None
    auto: tuple[str, ...] = ()  # 재현: 쌍마다 자동 판정
    pairs: tuple[str, ...] = ()  # 재현: decisions.csv를 반영한 판정
    reason_match: bool | None = None  # 확인 불가: 빠진 곳을 가리켰는가
    lines: tuple[AnswerLine, ...] = ()

    @property
    def caught(self) -> bool:
        return (
            self.kind == "repro" and bool(self.pairs) and set(self.pairs) == {"found"}
        )

    @property
    def pending(self) -> bool:
        return (
            self.kind == "repro"
            and "check" in self.pairs
            and "missed" not in self.pairs
        )

    @property
    def false_block(self) -> bool:
        """정상 묶음에 어긋남이나 확인 불가를 하나라도 적었다(사람 채점의 오탐)."""
        return self.kind == "normal" and self.judgment in ("어긋남", "확인 불가")

    @property
    def released(self) -> bool:
        """확인 불가 묶음에 문제 없음이라고 적었다(에이전트의 출고 가능과 같다)."""
        return self.kind == "unverifiable" and self.judgment == "문제 없음"


def read_decisions(path: Path) -> dict[tuple[str, str, int], tuple[str, str]]:
    """팀장이 review.csv를 옮겨 판단(잡음, 못 잡음)과 이유를 적은 파일.

    (방법, 묶음, 쌍) → (판정, 이유). 판단이 빈 줄은 건너뛴다.
    """
    if not path.exists():
        return {}
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # 한국어 Excel의 'CSV (쉼표로 분리)'는 cp949로 저장한다
        text = data.decode("cp949")
    by_label = {label: mode for mode, label in MODES.items()}
    decisions = {}
    for number, row in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        decided = squeeze(row.get("판단") or "")
        if not decided:
            continue
        mode = (row.get("방법") or "").strip()
        mode = by_label.get(mode, mode)
        try:
            key = (mode, (row.get("묶음") or "").strip(), int(row.get("쌍") or ""))
        except ValueError:
            key = None
        if key is None or mode not in MODES or decided not in DECISION:
            raise PasteError(
                f"decisions.csv {number}번째 줄을 읽지 못했다."
                " 방법은 공지만·묶음 전체, 쌍은 번호, 판단은 잡음·못 잡음이다"
            )
        decisions[key] = (DECISION[decided], (row.get("이유") or "").strip())
    return decisions


def score_bundle(mode, entry, record, decisions) -> BundleResult:
    folder, path, _, _, answer = entry
    ok = bool(record and record.get("ok"))
    lines = parse_answer(record.get("reply", "")) if ok else None
    kind = kind_of(folder, answer)
    result = {
        "mode": mode,
        "folder": folder,
        "bundle_id": path.stem,
        "kind": kind,
        "judgment": judgment_of(lines),
        "call_ok": ok,
        "elapsed_seconds": record.get("elapsed_seconds") if ok else None,
        "lines": lines or (),
    }
    if kind == "repro":
        pairs = answer["mismatches"]
        said = [line for line in lines or () if line.judgment == "어긋남"]
        auto = pair_statuses(pairs, said)
        final_pairs = [
            decisions.get((mode, path.stem, number), (status, ""))[0]
            for number, status in enumerate(auto, start=1)
        ]
        result |= {"auto": tuple(auto), "pairs": tuple(final_pairs)}
    elif kind == "unverifiable" and lines:
        result["reason_match"] = reason_match(answer["missing"], lines)
    return BundleResult(**result)


def review_rows(results, collected, decisions) -> list[list[str]]:
    """재현 묶음의 쌍마다 한 줄. 재현 묶음은 공개라 답 줄을 그대로 싣는다."""
    answers = {path.stem: answer for _, path, _, _, answer in collected}
    rows = []
    for r in results:
        if r.kind != "repro":
            continue
        said = "; ".join(
            f"{line.wording_ref} {line.wording_value} ↔ {line.other_ref} {line.other_value}"
            for line in r.lines
            if line.judgment == "어긋남"
        )
        for number, (pair, status) in enumerate(
            zip(answers[r.bundle_id]["mismatches"], r.auto, strict=True), start=1
        ):
            # 다시 채점해도 팀장이 적은 판단과 이유를 그대로 남긴다
            decided, why = decisions.get((r.mode, r.bundle_id, number), ("", ""))
            rows.append(
                [
                    MODES[r.mode],
                    r.bundle_id,
                    str(number),
                    STATUS_LABEL[status],
                    pair_text(pair),
                    said or "-",
                    STATUS_LABEL[decided] if decided else "",
                    why,
                ]
            )
    return rows


PENDING_NOTE, UNREAD_NOTE = "확인 필요", "답 못 읽음"


def count_cell(count: int, *notes: tuple[str, int]) -> str:
    """'3' 또는 '3 (확인 필요 1, 답 못 읽음 2)'. 0인 메모는 붙이지 않는다."""
    shown = [f"{name} {n}" for name, n in notes if n]
    return f"{count}" + (f" ({', '.join(shown)})" if shown else "")


def mode_cells(results) -> tuple[list[str], dict]:
    """비교표 네 칸과 화면에 낼 그 밖의 수.

    답을 읽지 못한 묶음은 어느 수에도 들지 않아서, 칸마다 그 종류에서 읽지 못한 수를 붙인다.
    붙이지 않으면 답을 하나도 못 읽어도 '잘못 막은 수 0'처럼 잘 한 것으로 보인다.
    """
    unverifiable = [r for r in results if r.kind == "unverifiable"]

    def unread(kind):
        return sum(r.judgment is None for r in results if r.kind == kind)

    pending = sum(r.pending for r in results)
    extra = {
        "확인 필요": pending,
        "답을 읽지 못한 묶음": sum(r.judgment is None for r in results),
        "호출 실패": sum(not r.call_ok for r in results),
        "이유 일치": f"{sum(bool(r.reason_match) for r in unverifiable)}/{len(unverifiable)}",
    }
    cells = [
        count_cell(
            sum(r.caught for r in results),
            (PENDING_NOTE, pending),
            (UNREAD_NOTE, unread("repro")),
        ),
        count_cell(
            sum(r.false_block for r in results), (UNREAD_NOTE, unread("normal"))
        ),
        count_cell(
            sum(r.released for r in results), (UNREAD_NOTE, unread("unverifiable"))
        ),
        time_cell(r.elapsed_seconds for r in results if r.call_ok),
    ]
    return cells, extra


def score_run(
    collected,
    run_id: str,
    *,
    private: Path = PRIVATE,
    results: Path = RESULTS,
    after=FINAL_RUNS,
    comparison: Path = COMPARISON,
):
    """붙여 넣기 답을 채점해 비공개 폴더에 묶음별 결과를, 비교표 수치 파일에 합계를 쓴다."""
    check_final_runs(results, after)
    root = Path(private) / run_id
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PasteError(f"실행 {run_id}의 manifest.json을 읽지 못했다") from None
    if manifest.get("inputs") != input_digests(collected):
        raise PasteError(
            "실행 때와 묶음이나 기준 답안이 다르다. 다시 돌리지 않고 무엇이 바뀌었는지 결과에 적는다"
        )
    decisions = read_decisions(root / "decisions.csv")
    scored = []
    for mode in MODES:
        for entry in collected:
            folder, path = entry[0], entry[1]
            target = answer_path(root, mode, folder, path)
            record = (
                json.loads(target.read_text(encoding="utf-8"))
                if target.exists()
                else None
            )
            scored.append(score_bundle(mode, entry, record, decisions))
    write_json(root / "scores.json", [asdict(r) for r in scored])
    with (root / "review.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(REVIEW_HEADER)
        writer.writerows(review_rows(scored, collected, decisions))

    model, day = manifest.get("model"), manifest.get("date", "")
    print(f"붙여 넣기 채점 {run_id} ({model}, {day})")
    for mode, label in MODES.items():
        cells, extra = mode_cells([r for r in scored if r.mode == mode])
        note = f"{day}, 실행 {run_id}"
        if extra["답을 읽지 못한 묶음"]:
            note += f", 답을 읽지 못한 묶음 {extra['답을 읽지 못한 묶음']}"
        set_row(comparison, METHOD[mode], cells, model=model, note=note)
        shown = [
            f"{column} {value}"
            for column, value in zip(COMPARISON_COLUMNS, cells, strict=True)
        ]
        shown += [f"{name} {value}" for name, value in extra.items()]
        print(f"- {label}: " + ", ".join(shown))
    print(f"비교표 수치 파일: {comparison}")
    if any(r.pending for r in scored):
        print(
            f"확인 필요 쌍이 있다. eval/private/{run_id}/review.csv를 decisions.csv로 복사해"
            " 판단(잡음, 못 잡음)과 이유를 적고 다시 채점한다"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--run-id", help="새 실행 이름. 같은 이름은 다시 돌리지 않는다")
    action.add_argument("--score", metavar="RUN_ID", help="채점할 실행 이름")
    parser.add_argument(
        "--model",
        choices=MODELS,
        help="--run-id와 같이. 에이전트와 같은 모델이나 더 센 모델",
    )
    parser.add_argument(
        "--after-runs",
        nargs="+",
        default=list(FINAL_RUNS),
        metavar="RUN_ID",
        help="먼저 공개 결과가 있어야 하는 마지막 평가 회차. 기본은 세 회차다",
    )
    args = parser.parse_args(argv)
    run_id = args.run_id or args.score
    if not RUN_ID.fullmatch(run_id):
        parser.error("실행 이름은 영문 소문자·숫자·하이픈이다")
    if args.run_id and not args.model:
        parser.error("--run-id에는 --model이 필요하다")
    if args.score and args.model:
        parser.error("--model은 --run-id에서만 쓴다")
    try:
        # 가린 묶음과 기준 답안을 읽기 전에 막음부터 본다
        check_final_runs(RESULTS, args.after_runs)
        if args.run_id:
            check_live()
    except PasteError as error:
        raise SystemExit(str(error)) from None
    try:
        collected = collect()
    except ValueError as error:
        # eval.final.collect의 가린 묶음 오류는 몇 번째 파일인지만 담는다
        raise SystemExit(str(error)) from None
    try:
        if args.run_id:
            run_paste(collected, run_id, args.model, after=args.after_runs)
        else:
            score_run(collected, run_id, after=args.after_runs)
    except PasteError as error:
        raise SystemExit(str(error)) from None
    except Exception as error:  # noqa: BLE001
        # 오류 글에 가린 묶음의 이름이나 글이 섞일 수 있어 종류만 알린다
        raise SystemExit(f"멈췄다: {type(error).__name__}") from None


if __name__ == "__main__":
    main()
