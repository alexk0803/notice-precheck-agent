"""재현 묶음을 저장된 응답 또는 가짜 리포트로 평가한다.

    python -m eval.run [--folder repro|dev] [--fake-report] [--out 파일]

이 실행기는 실제 LLM API를 부르지 않는다. 정상·확인 불가 정답 세트는 읽지 않는다.
"""

import argparse
import json
import os
import subprocess
from datetime import date
from pathlib import Path

from agent import Finding, LlmClient, LlmUsage, Report, Side, check_bundle, load_bundle
from agent.check import InvalidBundle
from agent.llm import RecordingNotFound, make_llm
from agent.report import verdict_of
from eval.score import Folder, not_scored, report_markdown, score_bundle

REPO = Path(__file__).resolve().parent.parent
GOLDSET = REPO / "goldset"
RESULTS = REPO / "eval" / "results"
NO_EXPECTED = {"mismatches": [], "missing": []}


class Replay(LlmClient):
    """기록 응답 재생 중 누락된 응답을 기록한다."""

    def __init__(self, responses_dir: Path):
        selected = make_llm(responses_dir)
        super().__init__(
            mode="recorded",
            responses_dir=selected.responses_dir,
            provider=selected.provider,
            model=selected.model,
        )
        self.not_found: list[str] = []

    def extract(self, instruction: str, text: str) -> dict:
        try:
            return super().extract(instruction, text)
        except RecordingNotFound as error:
            self.not_found.append(str(error))
            raise


def bundle_paths(goldset: Path, folder: Folder) -> list[Path]:
    """개발용 또는 재현 폴더의 묶음만 찾는다. holdout은 허용하지 않는다."""
    if folder not in ("dev", "repro"):
        raise ValueError("평가 실행기는 dev 또는 repro 폴더만 읽습니다")
    return sorted(
        path
        for path in (goldset / folder).glob("*.json")
        if not path.name.endswith(".expected.json")
    )


def read_expected(path: Path) -> dict:
    return json.loads(
        path.with_name(f"{path.stem}.expected.json").read_text(encoding="utf-8")
    )


def fake_report(expected: dict) -> Report:
    """기준 답안 그대로인 가짜 리포트를 만들어 결과 형식을 점검한다."""
    findings = tuple(
        Finding(
            check="fixture",
            status=pair["severity"],
            sides=tuple(
                Side(side["ref"], side["value"], None) for side in pair["sides"]
            ),
            reason="평가 형식 확인용 가짜 리포트",
            method="code",
            stage="compare",
        )
        for pair in expected["mismatches"]
    )
    return Report(
        bundle_id=expected["bundle_id"],
        verdict=verdict_of(findings),
        findings=findings,
        elapsed_seconds=0,
        llm=LlmUsage("fake-report", "-", 0, 0),
    )


def score_path(path: Path, folder: Folder, use_fake_report: bool):
    bundle_id = path.stem
    try:
        expected = read_expected(path)
    except (OSError, ValueError) as error:
        return not_scored(
            folder, bundle_id, NO_EXPECTED, "invalid_bundle", f"기준 답안 오류: {error}"
        ), "-"
    try:
        bundle = load_bundle(path)
    except (OSError, InvalidBundle) as error:
        return not_scored(
            folder, bundle_id, expected, "invalid_bundle", f"묶음 오류: {error}"
        ), "-"

    if use_fake_report:
        report = fake_report(expected)
        model = "가짜 리포트 (에이전트 성능 측정 아님)"
    else:
        # CLI의 환경 설정과 관계없이 recorded만 사용해 실제 API 호출을 막는다.
        os.environ["LLM_MODE"] = "recorded"
        llm = Replay(path.parent / "responses")
        report = check_bundle(bundle, llm)
        if llm.not_found:
            return (
                not_scored(
                    folder,
                    bundle_id,
                    expected,
                    "recording_missing",
                    f"저장된 응답 없음 {len(llm.not_found)}건",
                ),
                llm.model,
            )
        model = llm.model
    return score_bundle(folder, expected, report), model


def render_result(
    scores, *, run_date: str, folder: Folder, fake: bool, model: str
) -> str:
    total = len(scores)
    caught = sum(score.as_expected for score in scores)
    times = [
        score.elapsed_seconds for score in scores if score.elapsed_seconds is not None
    ]
    within_minute = sum(seconds <= 60 for seconds in times)
    time_summary = f"{within_minute}/{len(times)}" if times and not fake else "미측정"
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    commit_id = commit.stdout.strip() if commit.returncode == 0 else "알 수 없음"
    if fake:
        model = "가짜 리포트 (에이전트 성능 측정 아님)"
    return "\n".join(
        [
            f"# {run_date} 평가 결과",
            "",
            f"- 커밋: `{commit_id}`",
            f"- 자료: `goldset/{folder}/` ({total}묶음)",
            f"- {'실행' if fake else '재생 모델'}: {model}",
            "- 실제 API 호출: 없음",
            "",
            "## 성공 기준",
            "",
            f"- 재현 사고를 기준대로 잡은 수: {caught}/{total}",
            "- 정상 묶음을 잘못 막은 수: 미측정",
            "- 확인 불가 묶음을 출고한 수: 미측정",
            f"- 1분 이내 검수: {time_summary}",
            "",
            "## 원인별 결과",
            "",
            report_markdown(scores),
        ]
    )


def evaluate(*, goldset: Path = GOLDSET, folder: Folder = "repro", fake=False):
    paths = bundle_paths(goldset, folder)
    scored = [score_path(path, folder, fake) for path in paths]
    scores = [score for score, _ in scored]
    models = sorted({model for _, model in scored})
    return scores, render_result(
        scores,
        run_date=date.today().isoformat(),
        folder=folder,
        fake=fake,
        model=", ".join(models) or "측정 자료 없음",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", choices=("repro", "dev"), default="repro")
    parser.add_argument(
        "--fake-report",
        action="store_true",
        help="기준 답안으로 가짜 리포트를 만들어 결과 서식만 확인한다",
    )
    parser.add_argument("--out", type=Path, help="결과 Markdown 경로")
    args = parser.parse_args(argv)
    scores, result = evaluate(folder=args.folder, fake=args.fake_report)
    output = args.out or RESULTS / f"{date.today().isoformat()}.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result, encoding="utf-8", newline="\n")
    print(f"평가 결과 저장: {output}")
    print(f"기준대로: {sum(score.as_expected for score in scores)}/{len(scores)}")
    if args.fake_report:
        print("주의: 가짜 리포트 결과이며 에이전트 성능 측정값이 아닙니다.")


if __name__ == "__main__":
    main()
