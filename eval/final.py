"""확정된 26묶음의 마지막 평가를 실행한다.

기본 실행은 형식만 확인한다. --live는 고정된 v1.0에서만 실제 Sonnet을
호출하고, 묶음별 리포트는 Git 제외 폴더에 저장한다.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from dataclasses import asdict
from datetime import date
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from agent import check_bundle, load_bundle, make_llm
from agent.__main__ import load_dotenv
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
                    f"holdout {folder_count + 1}번째 묶음 형식 오류, A가 확인"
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


def summary(scores, commit, model, run_id):
    repro = [score for score in scores if score.kind == "repro"]
    normal = [score for score in scores if score.kind == "normal"]
    unknown = [score for score in scores if score.kind == "unverifiable"]
    within = sum(
        score.elapsed_seconds is not None and score.elapsed_seconds <= 60
        for score in scores
    )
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
        f"- 재현 사고를 기준대로 잡은 수: {sum(s.as_expected for s in repro)}/13",
        f"- 정상 묶음을 잘못 막은 수: {sum(not s.as_expected for s in normal)}/10",
        f"- 확인 불가 묶음을 출고한 수: {sum(not s.as_expected for s in unknown)}/3",
        f"- 1분 이내 검수: {within}/26",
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
    print(
        f"재현 사고를 기준대로 잡은 수: "
        f"{sum(s.as_expected for s in scores if s.kind == 'repro')}/13"
    )
    print(
        f"정상 묶음을 잘못 막은 수: "
        f"{sum(not s.as_expected for s in scores if s.kind == 'normal')}/10"
    )
    print(
        f"확인 불가 묶음을 출고한 수: "
        f"{sum(not s.as_expected for s in scores if s.kind == 'unverifiable')}/3"
    )
    print(
        f"1분 이내 검수: "
        f"{sum(s.elapsed_seconds is not None and s.elapsed_seconds <= 60 for s in scores)}/26"
    )
    print("가린 묶음별 결과는 Git 제외 폴더에만 저장했습니다")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--live", action="store_true", help="v1.0에서 Sonnet을 실제 호출한다"
    )
    parser.add_argument("--run-id", help="실행마다 다른 영문 소문자·숫자·하이픈 이름")
    args = parser.parse_args(argv)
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
