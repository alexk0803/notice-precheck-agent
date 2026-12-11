"""사람 비교 답을 가린 묶음 내용 없이 집계한다. 12/12 오전 사수 보고용이다.

    python -m eval.human.tally eval/private/human-1212 [--out eval/results/파일.md]

답 파일(<카드 폴더>/answers/<참가자>.csv)과 private-manifest.json은 이 스크립트만 읽는다.
화면과 --out 파일에는 합계, 묶음 종류별 수, 재현 묶음 대표 1건만 낸다.
가린 묶음(정상, 확인 불가)의 카드 번호, 묶음 id, 답, 메모, 시각은 어떤 경로로도 내지 않는다.
"""

import argparse
import csv
import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from agent import check_bundle, load_bundle
from eval.human.render import ANSWER_HEADER, KINDS
from eval.run import GOLDSET, Replay, read_expected
from eval.score import KIND_LABEL, finding_text, pair_text

REPO = Path(__file__).resolve().parents[2]
JUDGMENTS = ("어긋남", "확인 불가", "문제 없음")
# 한 카드에 판단이 여러 줄이면 앞의 것을 쓴다. 에이전트 판단을 옮기는 규칙과 같은 순서다
PRIORITY = {judgment: rank for rank, judgment in enumerate(JUDGMENTS)}
CARD, START, END, JUDGMENT, WORDING_REF, WORDING_VALUE, OTHER_REF, OTHER_VALUE = (
    ANSWER_HEADER[:8]
)


class TallyError(ValueError):
    """가린 내용이 없는 오류. 화면에는 이 오류의 글만 그대로 낸다."""


@dataclass(frozen=True)
class AgentView:
    """재현 묶음 하나에 대한 에이전트 판단, 찾은 쌍, 기준 답안의 쌍."""

    judgment: str | None  # 저장된 응답이 없으면 None
    found: tuple[str, ...]
    expected: tuple[str, ...]


@dataclass(frozen=True)
class CardAnswer:
    """참가자 한 명이 카드 한 장에 적은 것."""

    judgment: str | None  # 세 값이 아니면 None
    started: bool
    finished: bool
    lines: tuple[tuple[str, str, str, str], ...]  # 문구 쪽, 문구 값, 대조 쪽, 대조 값

    @property
    def complete(self) -> bool:
        return self.judgment is not None and self.started and self.finished


def normalize(judgment: str) -> str | None:
    squeezed = "".join(judgment.split())
    for value in JUDGMENTS:
        if squeezed == value.replace(" ", ""):
            return value
    return None


def read_answers(path: Path, labels) -> dict[str, CardAnswer]:
    """답 파일 하나를 카드별로 묶는다. manifest에 없는 카드 번호는 버린다."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or CARD not in reader.fieldnames:
            raise ValueError("머리줄이 다르다")
        rows: dict[str, list[dict]] = {}
        for row in reader:
            label = (row.get(CARD) or "").strip()
            if label in labels:
                rows.setdefault(label, []).append(row)
    answers = {}
    for label, card_rows in rows.items():

        def cells(name, card_rows=card_rows):
            return [(r.get(name) or "").strip() for r in card_rows]

        judgments = [j for j in map(normalize, cells(JUDGMENT)) if j]
        lines = tuple(
            line
            for line in zip(
                cells(WORDING_REF),
                cells(WORDING_VALUE),
                cells(OTHER_REF),
                cells(OTHER_VALUE),
            )
            if any(line)
        )
        answers[label] = CardAnswer(
            judgment=min(judgments, key=PRIORITY.__getitem__) if judgments else None,
            started=any(cells(START)),
            finished=any(cells(END)),
            lines=lines,
        )
    return answers


def pack_of(label: str) -> str:
    return label.split("-", 1)[0]


@dataclass(frozen=True)
class Participant:
    number: int  # 파일 이름 순서. 이름은 내지 않는다
    pack: str | None  # 카드 번호 앞자리가 하나로 모이지 않으면 None
    answers: dict[str, CardAnswer]


def load_manifest(folder: Path) -> dict[str, dict]:
    try:
        manifest = json.loads(
            (folder / "private-manifest.json").read_text(encoding="utf-8")
        )
        for entry in manifest.values():
            if entry["kind"] not in KINDS or not isinstance(entry["bundle_id"], str):
                raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise TallyError("private-manifest.json을 읽지 못했다") from None
    return manifest


def load_participants(folder: Path, manifest) -> tuple[list[Participant], int]:
    """참가자 목록과 읽지 못한 답 파일 수."""
    participants, unreadable = [], 0
    for path in sorted((folder / "answers").glob("*.csv")):
        try:
            answers = read_answers(path, manifest.keys())
        except (OSError, ValueError, csv.Error):
            unreadable += 1
            continue
        packs = {pack_of(label) for label in answers}
        participants.append(
            Participant(
                number=len(participants) + 1,
                pack=packs.pop() if len(packs) == 1 else None,
                answers=answers,
            )
        )
    return participants, unreadable


def by_kind(manifest, labels) -> dict[str, int]:
    counts = dict.fromkeys(KINDS, 0)
    for label in labels:
        counts[manifest[label]["kind"]] += 1
    return counts


@dataclass(frozen=True)
class Disagreement:
    participant: Participant
    label: str
    agent: AgentView

    @property
    def missed(self) -> bool:
        """사람은 문제 없음으로 넘겼는데 에이전트가 잡았다."""
        human = self.participant.answers[self.label].judgment
        return human == "문제 없음" and self.agent.judgment != "문제 없음"


def agent_judgment(report) -> str:
    """리포트 판정을 사람 판단 셋 가운데 하나로 옮긴다."""
    if report.verdict == "releasable":
        return "문제 없음"
    shown = [f for f in report.findings if f.status != "match"]
    if shown and all(f.status == "unverifiable" for f in shown):
        return "확인 불가"
    return "어긋남"


def replay(bundle_id: str, goldset: Path = GOLDSET) -> AgentView:
    """재현 묶음을 저장된 응답으로 돌린다. eval.run과 같은 방식이고 새 호출은 없다."""
    path = goldset / "repro" / f"{bundle_id}.json"
    expected = tuple(pair_text(p) for p in read_expected(path)["mismatches"])
    os.environ["LLM_MODE"] = "recorded"
    llm = Replay(path.parent / "responses")
    report = check_bundle(load_bundle(path), llm)
    if llm.not_found:
        return AgentView(None, (), expected)
    found = tuple(finding_text(f) for f in report.findings if f.status != "match")
    return AgentView(agent_judgment(report), found, expected)


def commit_id() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip() if result.returncode == 0 else "알 수 없음"


def count_row(name: str, counts: dict[str, int]) -> str:
    cells = [sum(counts.values()), *(counts[k] for k in KINDS)]
    return f"| {name} | " + " | ".join(map(str, cells)) + " |"


def representative(disagreement: Disagreement, participants, manifest) -> list[str]:
    label, agent = disagreement.label, disagreement.agent
    md = [
        f"- 카드: {label}",
        f"- 묶음: `{manifest[label]['bundle_id']}`",
        f"- 에이전트 판단: {agent.judgment}",
        "- 에이전트가 찾은 쌍: " + ("; ".join(agent.found) or "없음"),
        "- 기준 답안의 쌍: " + ("; ".join(agent.expected) or "없음"),
        "- 사람 판단:",
    ]
    for p in participants:
        answer = p.answers.get(label)
        if answer is None or not answer.complete:
            continue
        md.append(f"  - 참가자 {p.number}: {answer.judgment}")
        md += [
            f"    - 문구 {w_ref} `{w_value}` ↔ 대조 {o_ref} `{o_value}`"
            for w_ref, w_value, o_ref, o_value in answer.lines
        ]
    return md


def tally(folder, judge: Callable[[str], AgentView] = replay) -> str:
    """카드 폴더의 답을 집계해 Markdown으로 돌려준다. judge는 재현 묶음 id를 받는다."""
    folder = Path(folder)
    if not (folder / "answers").is_dir():
        raise TallyError("카드 폴더에 answers/ 폴더가 없다")
    manifest = load_manifest(folder)
    participants, unreadable = load_participants(folder, manifest)

    completed = [
        (p, label)
        for p in participants
        for label, answer in p.answers.items()
        if answer.complete
    ]
    dropped = [
        label
        for p in participants
        if p.pack is not None
        for label in manifest
        if pack_of(label) == p.pack
        and not (label in p.answers and p.answers[label].complete)
    ]
    judgments: dict[str, set[str]] = {}
    viewers: dict[str, int] = {}
    for p, label in completed:
        judgments.setdefault(label, set()).add(p.answers[label].judgment)
        viewers[label] = viewers.get(label, 0) + 1
    shared = [label for label, n in viewers.items() if n >= 2]
    split = [label for label in shared if len(judgments[label]) > 1]

    repro_done = sorted(
        {label for _, label in completed if manifest[label]["kind"] == "repro"}
    )
    agents = {label: judge(manifest[label]["bundle_id"]) for label in repro_done}
    disagreements = sorted(
        (
            Disagreement(p, label, agents[label])
            for p, label in completed
            if label in agents
            and agents[label].judgment is not None
            and p.answers[label].judgment != agents[label].judgment
        ),
        key=lambda d: (not d.missed, d.label, d.participant.number),
    )
    no_recording = sum(agent.judgment is None for agent in agents.values())
    unresolved = sum(p.pack is None for p in participants)

    md = [
        "# 사람 비교 집계",
        "",
        f"- 커밋: `{commit_id()}`",
        "- 에이전트 판단: 저장된 응답(recorded). 새 호출 없음",
        (
            f"- 답 파일: {len(participants) + unreadable}개"
            f" (읽지 못함 {unreadable}, 벌을 가릴 수 없음 {unresolved})"
        ),
        "- 가린 묶음(정상, 확인 불가)은 합계만 싣는다.",
        "",
        "| 항목 | 합계 | " + " | ".join(KIND_LABEL[k] for k in KINDS) + " |",
        "| --- | --- | --- | --- | --- |",
        count_row(
            "완료(참가자·카드)", by_kind(manifest, (lbl for _, lbl in completed))
        ),
        count_row("중도 포기·누락(참가자·카드)", by_kind(manifest, dropped)),
        count_row("둘 이상이 완료한 묶음", by_kind(manifest, shared)),
        count_row("사람끼리 판단이 갈린 묶음", by_kind(manifest, split)),
        "",
        (
            "완료는 판단이 셋 가운데 하나이고 시작·끝난 시각이 둘 다 있는 카드다."
            " 중도 포기·누락은 받은 벌의 카드 가운데 완료가 아닌 것이고,"
            " 벌을 가릴 수 없는 파일은 세지 않는다."
        ),
        "",
        "## 에이전트와 사람 판단이 갈린 대표 1건 (재현 묶음)",
        "",
        (
            f"재현 카드에서 갈린 경우 {len(disagreements)}건(참가자·카드),"
            " 이 가운데 사람이 문제 없음으로 넘기고 에이전트가 잡은 경우"
            f" {sum(d.missed for d in disagreements)}건이다."
        ),
    ]
    if no_recording:
        md.append(
            f"저장된 응답이 없어 에이전트 판단을 못 낸 재현 묶음 {no_recording}개는 뺐다."
        )
    md.append("")
    if disagreements:
        md += representative(disagreements[0], participants, manifest)
    else:
        md.append("갈린 경우가 없다.")
    return "\n".join(md) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="카드 폴더(eval/private/<이름>)")
    parser.add_argument("--out", type=Path, help="같은 내용을 쓸 Markdown 파일")
    args = parser.parse_args(argv)
    try:
        result = tally(args.folder, judge=replay)
    except TallyError as error:
        raise SystemExit(f"집계하지 못했다: {error}") from None
    except Exception as error:  # noqa: BLE001
        # 어떤 오류든 글에 가린 카드의 내용이 섞일 수 있어 종류만 알린다
        raise SystemExit(f"집계하지 못했다: {type(error).__name__}") from None
    print(result, end="")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(result, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
