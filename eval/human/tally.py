"""사람 비교 답을 가린 묶음 내용 없이 집계한다. 12/12 오전 사수 보고용이다.

    python -m eval.human.tally eval/private/human-1212 [--out eval/results/파일.md]

답 파일(<카드 폴더>/answers/<참가자>.csv)과 private-manifest.json은 이 스크립트만 읽는다.
화면과 --out 파일에는 합계, 묶음 종류별 수, 재현 묶음 대표 1건만 낸다.
가린 묶음(정상, 확인 불가)의 카드 번호, 묶음 id, 답, 메모, 시각은 어떤 경로로도 내지 않는다.
"""

import argparse
import csv
import io
import json
import os
import subprocess
import sys
import unicodedata
from collections import Counter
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
NEEDED = (CARD, START, END, JUDGMENT)
QUESTION_HEADER = ["질문", "답"]  # render가 만드는 questions.csv의 머리줄
# 한국어 Excel의 'CSV (쉼표로 분리)'는 cp949로 저장한다
ENCODINGS = ("utf-8-sig", "cp949")


class TallyError(ValueError):
    """가린 내용이 없는 오류. 화면에는 이 오류의 글만 그대로 낸다."""


class QuestionFile(ValueError):
    """answers/에 섞여 들어온 questions.csv."""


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
    withheld: int = 0  # 다른 카드 줄일 수 있어 싣지 않은 줄 수
    rows: int = 1  # 이 카드로 쓴 줄 수. 벌을 정할 때 센다
    unread: bool = False  # 판단 칸에 무언가 적었지만 세 값으로 읽지 못했다

    @property
    def complete(self) -> bool:
        return self.judgment is not None and self.started and self.finished


def normalize(judgment: str) -> str | None:
    """NFC로 맞추고 공백과 폭 없는 글자(Cf)를 지운 뒤 세 값과 견준다."""
    squeezed = "".join(
        ch
        for ch in unicodedata.normalize("NFC", judgment)
        if not ch.isspace() and unicodedata.category(ch) != "Cf"
    )
    for value in JUDGMENTS:
        if squeezed == value.replace(" ", ""):
            return value
    return None


def read_rows(path: Path) -> list[dict]:
    """답 파일의 줄. utf-8로 못 읽으면 cp949로 한 번 더 읽는다."""
    data = path.read_bytes()
    for encoding in ENCODINGS:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        reader = csv.DictReader(io.StringIO(text, newline=""))
        fieldnames = [name.strip() for name in reader.fieldnames or ()]
        if fieldnames[:2] == QUESTION_HEADER:
            raise QuestionFile
        if not set(NEEDED) <= set(fieldnames):
            raise ValueError("머리줄이 다르다")
        reader.fieldnames = fieldnames
        return list(reader)
    raise ValueError("인코딩을 읽지 못했다")


def runs_of(rows: list[dict], labels) -> list[tuple[str, list[dict]]]:
    """manifest에 있는 카드 번호의 줄을 파일 순서대로, 같은 번호가 이어지는 덩어리로 나눈다."""
    runs: list[tuple[str, list[dict]]] = []
    for row in rows:
        label = (row.get(CARD) or "").strip()
        if label not in labels:
            continue
        if runs and runs[-1][0] == label:
            runs[-1][1].append(row)
        else:
            runs.append((label, [row]))
    return runs


def has_line(row: dict) -> bool:
    return any((row.get(name) or "").strip() for name in ANSWER_HEADER[4:8])


def card_answer(used: list[dict], other_rows: list[dict]) -> CardAnswer:
    def cells(name):
        return [(r.get(name) or "").strip() for r in used]

    judgments = [j for j in map(normalize, cells(JUDGMENT)) if j]
    judgment = min(judgments, key=PRIORITY.__getitem__) if judgments else None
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
    withheld = sum(map(has_line, other_rows))
    # 같은 번호가 떨어져 다시 나왔거나 문제 없음으로 넘긴 카드는 적은 줄을 싣지 않는다.
    # 어느 쪽이 그 카드의 줄인지 알 수 없어서, 가린 카드 줄이 섞여도 나가지 않게 한다
    if withheld or judgment == "문제 없음":
        withheld, lines = withheld + len(lines), ()
    return CardAnswer(
        judgment=judgment,
        started=any(cells(START)),
        finished=any(cells(END)),
        lines=lines,
        withheld=withheld,
        unread=judgment is None and any(cells(JUDGMENT)),
        rows=len(used),
    )


def read_answers(path: Path, labels) -> dict[str, CardAnswer]:
    """답 파일 하나를 카드별로 묶는다. manifest에 없는 카드 번호는 버린다.

    카드마다 그 번호가 처음 나온 덩어리(바로 이어지는 줄)만 쓴다. 다른 카드 줄 사이에
    끼어 있는 덩어리와 떨어져 다시 나온 덩어리는 쓰지 않는다. 줄을 복사하고 카드 칸을
    안 고친 경우 가린 카드의 줄이 재현 카드 번호로 들어올 수 있기 때문이다.
    """
    runs = runs_of(read_rows(path), labels)
    by_label: dict[str, list[tuple[bool, list[dict]]]] = {}
    for i, (label, rows) in enumerate(runs):
        tucked = 0 < i < len(runs) - 1 and runs[i - 1][0] == runs[i + 1][0]
        by_label.setdefault(label, []).append((tucked, rows))
    answers = {}
    for label, label_runs in by_label.items():
        usable = [rows for tucked, rows in label_runs if not tucked]
        if not usable:
            continue
        others = [
            row for _, rows in label_runs if rows is not usable[0] for row in rows
        ]
        answers[label] = card_answer(usable[0], others)
    return answers


def pack_of(label: str) -> str:
    return label.split("-", 1)[0]


def pack_key(pack: str):
    return (0, int(pack), "") if pack.isdigit() else (1, 0, pack)


@dataclass(frozen=True)
class Participant:
    number: int  # 파일 이름 순서. 이름은 내지 않는다
    pack: str | None  # 줄이 가장 많은 카드 번호 앞자리. 하나로 정해지지 않으면 None
    answers: dict[str, CardAnswer]


@dataclass(frozen=True)
class Files:
    """answers/ 폴더에서 읽은 것. 파일 이름은 내지 않는다."""

    participants: list[Participant]
    unreadable: int
    questions: int
    subfolders: int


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


def main_pack(answers: dict[str, CardAnswer]) -> str | None:
    """줄이 가장 많은 벌 번호. 한 줄 오타로 다른 벌 번호가 섞여도 벌을 정한다."""
    rows: Counter[str] = Counter()
    for label, answer in answers.items():
        rows[pack_of(label)] += answer.rows
    top = rows.most_common(2)
    if not top or (len(top) == 2 and top[0][1] == top[1][1]):
        return None
    return top[0][0]


def load_files(folder: Path, manifest) -> Files:
    """답 파일 하나를 참가자 한 명으로 읽는다. 벌이 정해지면 다른 벌의 카드는 버린다."""
    answers_dir = folder / "answers"
    participants, unreadable, questions = [], 0, 0
    for path in sorted(answers_dir.glob("*.csv")):
        try:
            answers = read_answers(path, manifest.keys())
        except QuestionFile:
            questions += 1
            continue
        except (OSError, ValueError, csv.Error):
            unreadable += 1
            continue
        pack = main_pack(answers)
        if pack is not None:
            answers = {k: v for k, v in answers.items() if pack_of(k) == pack}
        participants.append(Participant(len(participants) + 1, pack, answers))
    subfolders = sum(p.is_dir() for p in answers_dir.iterdir())
    return Files(participants, unreadable, questions, subfolders)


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
    """리포트를 사람 판단 셋 가운데 하나로 옮긴다.

    판정(verdict) 대신 match가 아닌 결과로 정한다. 사람 안내의 어긋남에는 심각도가 없어서,
    경고만 있어 출고 가능인 리포트도 어긋남이다.
    """
    shown = [f for f in report.findings if f.status != "match"]
    if not shown:
        return "문제 없음"
    if all(f.status == "unverifiable" for f in shown):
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


def merged_row(name: str, counts: dict[str, int]) -> str:
    """정상과 확인 불가를 한 칸으로. 묶음이 하나뿐인 종류의 결과가 드러나지 않게 한다."""
    repro = counts["repro"]
    hidden = sum(counts.values()) - repro
    return f"| {name} | {repro + hidden} | {repro} | {hidden} |"


def inline(value: str) -> str:
    """markdown 한 줄 안에 넣을 수 있게 줄바꿈과 백틱을 바꾼다."""
    return " / ".join(value.splitlines()).replace("`", "'")


def representative(disagreement: Disagreement, participants, manifest) -> list[str]:
    label, agent = disagreement.label, disagreement.agent
    md = [
        f"- 카드: {label}",
        f"- 묶음: `{manifest[label]['bundle_id']}`",
        f"- 에이전트 판단: {agent.judgment}",
        "- 에이전트가 찾은 쌍: " + ("; ".join(map(inline, agent.found)) or "없음"),
        "- 기준 답안의 쌍: " + ("; ".join(map(inline, agent.expected)) or "없음"),
        "- 사람 판단:",
    ]
    for p in participants:
        answer = p.answers.get(label)
        if answer is None or not answer.complete:
            continue
        note = f" (적은 줄 {answer.withheld}줄 뺌)" if answer.withheld else ""
        md.append(f"  - 참가자 {p.number}: {answer.judgment}{note}")
        md += [
            f"    - 문구 {inline(w_ref)} `{inline(w_value)}`"
            f" ↔ 대조 {inline(o_ref)} `{inline(o_value)}`"
            for w_ref, w_value, o_ref, o_value in answer.lines
        ]
    return md


def tally(folder, judge: Callable[[str], AgentView] = replay) -> str:
    """카드 폴더의 답을 집계해 Markdown으로 돌려준다. judge는 재현 묶음 id를 받는다."""
    folder = Path(folder)
    if not (folder / "answers").is_dir():
        raise TallyError("카드 폴더에 answers/ 폴더가 없다")
    manifest = load_manifest(folder)
    files = load_files(folder, manifest)
    participants = files.participants
    if not any(p.answers for p in participants):
        raise TallyError(
            "answers/에서 manifest 카드 번호와 맞는 답을 하나도 찾지 못했다"
            f"(답 파일 {len(participants) + files.unreadable}개,"
            f" 읽지 못함 {files.unreadable}, 질문 파일 {files.questions}개,"
            f" 하위 폴더 {files.subfolders}개)."
            " 답 파일을 answers/<참가자>.csv로 한 단계에 두었는지,"
            " 카드 번호가 날짜로 바뀌지 않았는지 본다"
        )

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
    unread = sum(
        a.unread and a.started and a.finished
        for p in participants
        for a in p.answers.values()
    )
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
    agents: dict[str, AgentView] = {}
    broken = []
    for label in repro_done:
        bundle_id = manifest[label]["bundle_id"]
        try:
            agents[label] = judge(bundle_id)
        except Exception as error:  # noqa: BLE001
            # judge는 재현 묶음만 받는다. 오류 글은 내지 않고 묶음 id와 종류만 적는다
            broken.append(f"`{bundle_id}`({type(error).__name__})")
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
    packs = Counter(p.pack for p in participants if p.pack is not None)

    md = [
        "# 사람 비교 집계",
        "",
        f"- 커밋: `{commit_id()}`",
        "- 에이전트 판단: 저장된 응답(recorded). 새 호출 없음",
        (
            f"- 답 파일: {len(participants) + files.unreadable}개"
            f" (읽지 못함 {files.unreadable}, 벌을 가릴 수 없음 {unresolved})"
        ),
        "- 벌별 답 파일: "
        + (
            ", ".join(f"{k}벌 {packs[k]}" for k in sorted(packs, key=pack_key))
            or "없음"
        ),
    ]
    if files.questions:
        md.append(f"- 질문 파일 {files.questions}개는 세지 않았다.")
    if unread:
        md.append(
            f"- 시각은 있는데 판단을 읽지 못한 카드 {unread}장은 완료로 세지 않았다."
        )
    md += [
        "- 가린 묶음(정상, 확인 불가)은 합계만 싣는다.",
        "",
        "| 항목 | 합계 | " + " | ".join(KIND_LABEL[k] for k in KINDS) + " |",
        "| --- | --- | --- | --- | --- |",
        count_row(
            "완료(참가자·카드)", by_kind(manifest, (lbl for _, lbl in completed))
        ),
        count_row("중도 포기·누락(참가자·카드)", by_kind(manifest, dropped)),
        "",
        "| 항목 | 합계 | 재현 | 가린 묶음(정상·확인 불가) |",
        "| --- | --- | --- | --- |",
        merged_row("둘 이상이 완료한 묶음", by_kind(manifest, shared)),
        merged_row("사람끼리 판단이 갈린 묶음", by_kind(manifest, split)),
        "",
        (
            "완료는 판단이 셋 가운데 하나이고 시작·끝난 시각이 둘 다 있는 카드다."
            " 중도 포기·누락은 받은 벌의 카드 가운데 완료가 아닌 것이고,"
            " 벌을 가릴 수 없는 파일은 세지 않는다. 벌은 파일에서 줄이 가장 많은"
            " 카드 번호 앞자리로 정하고, 다른 벌의 카드 번호 줄은 버린다."
        ),
        "",
        "## 에이전트와 사람 판단이 갈린 대표 1건 (재현 묶음)",
        "",
        (
            f"재현 카드에서 갈린 경우 {len(disagreements)}건(참가자·카드),"
            " 이 가운데 사람이 문제 없음으로 넘기고 에이전트가 잡은 경우"
            f" {sum(d.missed for d in disagreements)}건이다."
            " 에이전트 판단은 match가 아닌 결과로 정한다(경고만 있어도 어긋남)."
        ),
    ]
    if no_recording:
        md.append(
            f"저장된 응답이 없어 에이전트 판단을 못 낸 재현 묶음 {no_recording}개는 뺐다."
        )
    if broken:
        md.append(
            "저장된 응답이나 기준 답안을 읽지 못한 재현 묶음은 뺐다: "
            + ", ".join(broken)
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
    # 화면 출력이 실패해도 파일은 남게 먼저 쓴다
    if args.out:
        try:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(result, encoding="utf-8", newline="\n")
        except OSError as error:
            raise SystemExit(
                f"--out 파일을 쓰지 못했다: {type(error).__name__}"
            ) from None
    # 파이프나 리디렉션이면 콘솔 인코딩(cp949)이 일본어를 못 써서 utf-8로 바꾼다
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(result, end="")


if __name__ == "__main__":
    main()
