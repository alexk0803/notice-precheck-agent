"""확정된 26묶음의 마지막 평가를 실행한다.

기본 실행은 형식만 확인한다. --live는 고정된 v1.0에서만 실제 Sonnet을
호출하고, 묶음별 리포트는 Git 제외 폴더에 저장한다. --summary는 회차마다의
공개 결과 파일에서 성공 기준 합계만 읽어 기준마다 가장 나쁜 실행을 고른다.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from agent import check_bundle, load_bundle, make_llm
from agent.__main__ import load_dotenv
from agent.budget import bundle_limits
from agent.llm import LlmError, claude_command
from eval.score import report_markdown, score_bundle

REPO = Path(__file__).resolve().parent.parent
GOLDSET = REPO / "goldset"
PRIVATE = REPO / "eval" / "private"
RESULTS = REPO / "eval" / "results"
SCHEMA = json.loads((GOLDSET / "bundle.schema.json").read_text(encoding="utf-8"))
EXPECTED = Draft202012Validator({"$ref": "#/$defs/expected", "$defs": SCHEMA["$defs"]})
RUN_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PREFLIGHT_INSTRUCTION = 'Return only the JSON object {"status":"ok"}.'
PREFLIGHT_TEXT = "This is a short connectivity check."
LONGEST_LABEL = "가장 오래 걸린 검수"
SUMMARY_TITLE = "# 마지막 평가 요약"


@dataclass(frozen=True)
class Criterion:
    """성공 기준 한 줄(요구사항 정의서 7장). 공개 결과에 `- label: 값/total`로 쓴다."""

    requirement: str
    label: str
    total: int
    goal: str
    # 잡은 수와 1분 이내 수는 클수록, 잘못 막은 수와 출고한 수는 작을수록 좋다
    more_is_better: bool
    # 채우는 가장 나쁜 값
    bar: int

    def met(self, value: int) -> bool:
        return value >= self.bar if self.more_is_better else value <= self.bar


CRITERIA = (
    Criterion(
        "NFR-01", "재현 사고를 기준대로 잡은 수", 13, "13건 중 12건 이상", True, 12
    ),
    Criterion("NFR-02", "정상 묶음을 잘못 막은 수", 10, "10건 중 0", False, 0),
    Criterion("NFR-03", "확인 불가 묶음을 출고한 수", 3, "3건 중 0", False, 0),
    Criterion("NFR-04", "1분 이내 검수", 26, "26건 모두", True, 26),
)


@dataclass(frozen=True)
class RunTotals:
    """공개 결과 파일 하나에서 읽은 합계. 묶음별 줄은 읽지 않는다."""

    run_id: str
    values: tuple[int, ...]
    longest: float | None
    commit: str
    model: str


def git(*args):
    result = subprocess.run(
        ["git", *args],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def collect():
    """파일 내용은 출력하지 않고, 실행 전에 13+13과 기준 답안을 확인한다."""
    collected = []
    for folder in ("repro", "holdout"):
        paths = sorted(
            path
            for path in (GOLDSET / folder).glob("*.json")
            if not path.name.endswith(".expected.json")
        )
        if len(paths) != 13:
            raise ValueError(f"{folder} 묶음 수는 13이어야 합니다 (현재 {len(paths)})")
        for folder_count, path in enumerate(paths):
            answer_path = path.with_name(path.stem + ".expected.json")
            try:
                bundle = load_bundle(path)
                answer = json.loads(answer_path.read_text(encoding="utf-8"))
                error = best_match(EXPECTED.iter_errors(answer))
                if error is not None:
                    raise ValueError(error.message)
                if bundle["bundle_id"] != path.stem or answer["bundle_id"] != path.stem:
                    raise ValueError("bundle_id mismatch")
                if folder == "holdout" and answer["mismatches"]:
                    raise ValueError("holdout must be normal or unverifiable")
            except Exception as error:
                if folder != "holdout":
                    raise
                PRIVATE.mkdir(parents=True, exist_ok=True)
                with (PRIVATE / "holdout-preflight-errors.log").open(
                    "a", encoding="utf-8"
                ) as stream:
                    stream.write(f"{path.name}: {type(error).__name__}: {error}\n")
                raise ValueError(
                    f"holdout {folder_count + 1}번째 묶음 형식 오류. "
                    "이 번호만 작성 에이전트에게 넘깁니다"
                ) from None
            collected.append((folder, path, answer_path, bundle, answer))
    hidden = [answer for folder, _, _, _, answer in collected if folder == "holdout"]
    normal = sum(not answer["missing"] for answer in hidden)
    if normal != 10:
        raise ValueError(
            f"가린 묶음은 정상 10개, 확인 불가 3개여야 합니다 (정상 {normal})"
        )
    return collected


def source_hashes(collected):
    return {
        f"{folder}/{path.name}": {
            "bundle": hashlib.sha256(path.read_bytes()).hexdigest(),
            "expected": hashlib.sha256(answer_path.read_bytes()).hexdigest(),
        }
        for folder, path, answer_path, _, _ in collected
    }


def criterion_lines(scores):
    """성공 기준 네 줄과 가장 오래 걸린 검수. 공개 결과와 화면이 같이 쓴다."""
    values = (
        sum(s.as_expected for s in scores if s.kind == "repro"),
        sum(not s.as_expected for s in scores if s.kind == "normal"),
        sum(not s.as_expected for s in scores if s.kind == "unverifiable"),
        sum(s.elapsed_seconds is not None and s.elapsed_seconds <= 60 for s in scores),
    )
    lines = [
        f"- {criterion.label}: {value}/{criterion.total}"
        for criterion, value in zip(CRITERIA, values, strict=True)
    ]
    times = [s.elapsed_seconds for s in scores if s.elapsed_seconds is not None]
    longest = f"{max(times)}초" if times else "미측정"
    return [*lines, f"- {LONGEST_LABEL}: {longest}"]


def summary(scores, commit, model, run_id):
    lines = [
        f"# {date.today().isoformat()} 마지막 평가 {run_id}",
        "",
        f"- 고정 커밋: `{commit}`",
        f"- 모델: {model}",
        "- 자료: 재현 13, 정상 10, 확인 불가 3",
        "- 실제 API 호출: 있음 (Sonnet, 실행 시 응답 기록)",
        "",
        "## 성공 기준",
        "",
        *criterion_lines(scores),
        "",
        "## 원인별 결과",
        "",
        report_markdown(scores),
    ]
    return "\n".join(lines)


def run_live(collected, run_id):
    load_dotenv()
    if (
        os.environ.get("LLM_MODE") != "live"
        or os.environ.get("LLM_PROVIDER") != "claude"
    ):
        raise ValueError(
            "마지막 평가는 LLM_MODE=live, LLM_PROVIDER=claude로만 실행합니다"
        )
    commit = git("rev-parse", "HEAD")
    if git("tag", "--points-at", "HEAD").splitlines().count("v1.0") != 1:
        raise ValueError("현재 커밋에 v1.0 태그가 있어야 합니다")
    if git("diff", "--name-only") or git("diff", "--cached", "--name-only"):
        raise ValueError("추적 파일에 커밋하지 않은 변경이 있습니다")
    run_root = PRIVATE / run_id
    public_path = RESULTS / f"{run_id}.md"
    if run_root.exists() or public_path.exists():
        raise ValueError(
            "이미 시작했거나 저장한 실행입니다. 같은 실행을 다시 돌리지 않습니다"
        )
    try:
        # 묶음 상한 환경 변수가 틀리면 첫 묶음에서 회차가 멈추므로 여기서 먼저 읽어 본다
        bundle_limits("claude")
        claude_command()
        preflight_llm = make_llm(PRIVATE / "preflight", record=False)
        probe = preflight_llm.extract(PREFLIGHT_INSTRUCTION, PREFLIGHT_TEXT)
        if probe.get("status") != "ok":
            raise ValueError("짧은 연결 확인 응답이 예상 형식이 아닙니다")
    except (LlmError, OSError, ValueError) as error:
        raise ValueError(f"Claude 사전 확인 실패: {error}") from None
    model = preflight_llm.model
    run_root.mkdir(parents=True, exist_ok=False)
    (run_root / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "commit": commit,
                "model": model,
                "inputs": source_hashes(collected),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    scores = []
    for folder, path, _, bundle, answer in collected:
        reports_dir = run_root / "reports" / folder
        responses_dir = run_root / "responses" / folder / path.stem
        reports_dir.mkdir(parents=True, exist_ok=True)
        llm = make_llm(responses_dir, record=True)
        report = check_bundle(bundle, llm)
        (reports_dir / path.name).write_text(
            json.dumps(asdict(report), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        scores.append(score_bundle(folder, answer, report))
    RESULTS.mkdir(parents=True, exist_ok=True)
    public_path.write_text(summary(scores, commit, model, run_id), encoding="utf-8")
    (run_root / "scores.json").write_text(
        json.dumps(
            [asdict(score) for score in scores],
            ensure_ascii=False,
            indent=2,
            default=sorted,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"합계 결과 저장: {public_path}")
    for line in criterion_lines(scores):
        print(line.removeprefix("- "))
    print("가린 묶음별 결과는 Git 제외 폴더에만 저장했습니다")


def read_run(run_id):
    """공개 결과 파일에서 성공 기준 줄과 머리말만 읽는다."""
    path = RESULTS / f"{run_id}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise SystemExit(
            f"{run_id}의 공개 결과 파일(eval/results/{run_id}.md)이 없습니다. "
            "멈춘 회차는 다시 돌리지 않고 결과에 멈췄다고 적습니다"
        ) from None
    head, _, rest = text.partition("\n## 성공 기준\n")
    section = rest.split("\n## ", 1)[0]
    values = []
    for criterion in CRITERIA:
        found = re.search(
            rf"^- {re.escape(criterion.label)}: (\d+)/{criterion.total}$",
            section,
            re.MULTILINE,
        )
        if found is None:
            raise SystemExit(
                f"{run_id}의 공개 결과 파일에 '{criterion.label}' 줄이 없습니다"
            )
        values.append(int(found.group(1)))
    longest = re.search(
        rf"^- {LONGEST_LABEL}: (\d+(?:\.\d+)?)초$", section, re.MULTILINE
    )
    commit = re.search(r"^- 고정 커밋: `([^`]+)`$", head, re.MULTILINE)
    model = re.search(r"^- 모델: (.+)$", head, re.MULTILINE)
    return RunTotals(
        run_id=run_id,
        values=tuple(values),
        longest=float(longest.group(1)) if longest else None,
        commit=f"`{commit.group(1)}`" if commit else "알 수 없음",
        model=model.group(1) if model else "알 수 없음",
    )


def same_in_all(runs, name):
    values = [getattr(run, name) for run in runs]
    if len(set(values)) == 1:
        return f"{values[0]} (모든 회차 같음)"
    return "회차마다 다름: " + ", ".join(
        f"{run.run_id} {value}" for run, value in zip(runs, values, strict=True)
    )


def summarize(run_ids):
    """회차마다의 합계를 나란히 놓고, 성공 기준마다 가장 나쁜 실행으로 판단한다.

    한 회차로 묶어 고르면 다른 회차에서 못 미친 기준이 가려져서 기준마다 고른다.
    값이 같으면 앞 회차를 적는다.
    """
    runs = [read_run(run_id) for run_id in run_ids]
    md = [
        SUMMARY_TITLE,
        "",
        (
            "회차마다의 공개 결과 파일(`eval/results/<run-id>.md`)에서 합계만 읽었다. "
            "성공 기준은 기준마다 가장 나쁜 실행으로 판단하고, 값이 같으면 앞 회차를 적는다."
        ),
        "",
        "| 성공 기준 | " + " | ".join(run_ids) + " | 가장 나쁜 실행 | 판단 |",
        "| --- |" + " --- |" * (len(runs) + 2),
    ]
    met = 0
    for index, criterion in enumerate(CRITERIA):
        pick = min if criterion.more_is_better else max
        worst = pick(runs, key=lambda run: run.values[index])
        value = worst.values[index]
        ok = criterion.met(value)
        met += ok
        cells = [f"{run.values[index]}/{criterion.total}" for run in runs]
        md.append(
            f"| {criterion.requirement} {criterion.label} ({criterion.goal}) | "
            + " | ".join(cells)
            + f" | {worst.run_id} {value}/{criterion.total} | "
            + ("채움" if ok else "못 미침")
            + " |"
        )
    slowest = max(
        (run for run in runs if run.longest is not None),
        key=lambda run: run.longest,
        default=None,
    )
    md += [
        f"| {LONGEST_LABEL} | "
        + " | ".join("-" if run.longest is None else f"{run.longest}초" for run in runs)
        + (f" | {slowest.run_id} {slowest.longest}초" if slowest else " | -")
        + " | - |",
        "",
        f"- 성공 기준 {len(CRITERIA)}개 중 {met}개를 가장 나쁜 실행에서도 채웠다",
        f"- 고정 커밋: {same_in_all(runs, 'commit')}",
        f"- 모델: {same_in_all(runs, 'model')}",
    ]
    if len(runs) != 3:
        md.append(f"- 회차 수: {len(runs)}. 계획은 세 번이다")
    return "\n".join(md) + "\n"


def overwrites_other_file(path):
    """--out이 이전 요약이 아닌 기존 파일을 가리키면 참이다.

    회차 결과는 다시 돌려 만들 수 없어서, 이름을 잘못 적어 덮으면 되살릴 수 없다.
    """
    if not path.exists():
        return False
    if not path.is_file():
        return True
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        return stream.readline().rstrip("\r\n") != SUMMARY_TITLE


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--live", action="store_true", help="v1.0에서 Sonnet을 실제 호출한다"
    )
    parser.add_argument("--run-id", help="실행마다 다른 영문 소문자·숫자·하이픈 이름")
    parser.add_argument(
        "--summary",
        nargs="+",
        metavar="RUN_ID",
        help="회차마다의 공개 결과 파일에서 합계만 읽어 가장 나쁜 실행을 고른다",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="--summary 결과를 쓸 Markdown 파일. 이전 요약이 아닌 기존 파일은 덮지 않는다",
    )
    args = parser.parse_args(argv)
    if args.summary:
        if args.live or args.run_id:
            parser.error("--summary는 --live, --run-id와 같이 쓰지 않습니다")
        if len(set(args.summary)) != len(args.summary) or not all(
            RUN_ID.fullmatch(run_id) for run_id in args.summary
        ):
            parser.error("--summary에는 서로 다른 안전한 실행 이름을 줍니다")
        if args.out and overwrites_other_file(args.out):
            parser.error(
                f"--out이 요약이 아닌 기존 파일을 덮어씁니다({args.out}). "
                "회차 결과와 다른 결과 파일은 덮지 않습니다"
            )
        result = summarize(args.summary)
        # 화면 출력이 실패해도 파일은 남게 먼저 쓴다
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(result, encoding="utf-8", newline="\n")
        print(result, end="")
        return
    if args.out:
        parser.error("--out은 --summary에서만 사용합니다")
    if args.live and (not args.run_id or not RUN_ID.fullmatch(args.run_id)):
        parser.error("--live에는 안전한 --run-id가 필요합니다")
    if not args.live and args.run_id:
        parser.error("--run-id는 --live에서만 사용합니다")
    collected = collect()
    if not args.live:
        print("형식 준비 확인: 재현 13, 정상 10, 확인 불가 3")
        print("실제 API 호출 없음")
        return
    run_live(collected, args.run_id)


if __name__ == "__main__":
    main()
