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
import re
import subprocess
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from agent import check_bundle, load_bundle
from eval.human.render import ANSWER_HEADER, DOCS, KINDS, TABLES
from eval.human.render import rows as field_rows
from eval.run import GOLDSET, Replay, read_expected
from eval.score import finding_text, pair_text

REPO = Path(__file__).resolve().parents[2]
JUDGMENTS = ("어긋남", "확인 불가", "문제 없음")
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
    # 참가자가 카드에서 본 자리와 글. ("공지3", 그 줄의 원문과 대역), ("s4", 항목과 값)
    places: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class CardAnswer:
    """참가자 한 명이 카드 한 장에 적은 것."""

    judgment: str | None  # 처음 읽힌 판단. 세 값이 아니면 None
    started: bool
    finished: bool
    lines: tuple[tuple[str, str, str, str], ...]  # 문구 쪽, 문구 값, 대조 쪽, 대조 값
    withheld: bool = False  # 적은 줄 가운데 싣지 않은 것이 있다
    rows: int = 1  # 이 카드로 쓴 줄 수. 벌을 정할 때 센다
    unread: bool = False  # 판단 칸에 무언가 적었지만 세 값으로 읽지 못했다
    mixed: bool = False  # 서로 다른 판단이 적혀 있다

    @property
    def complete(self) -> bool:
        return self.judgment is not None and self.started and self.finished


def squeeze(text: str) -> str:
    """NFC로 맞추고 공백과 폭 없는 글자(Cf)를 지우고 소문자로 바꾼다."""
    return "".join(
        ch
        for ch in unicodedata.normalize("NFC", text)
        if not ch.isspace() and unicodedata.category(ch) != "Cf"
    ).casefold()


def normalize(judgment: str) -> str | None:
    """공백과 폭 없는 글자를 지운 뒤 세 값과 견준다."""
    squeezed = squeeze(judgment)
    for value in JUDGMENTS:
        if squeezed == value.replace(" ", ""):
            return value
    return None


def read_rows(path: Path) -> list[dict]:
    """답 파일의 줄. utf-8로 못 읽으면 cp949로 한 번 더 읽는다.

    머리줄 앞의 빈 줄과 겹친 BOM은 건너뛴다.
    """
    data = path.read_bytes()
    for encoding in ENCODINGS:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        table = list(csv.reader(io.StringIO(text.lstrip("\ufeff"), newline="")))
        while table and not any(cell.strip() for cell in table[0]):
            table.pop(0)
        fieldnames = [name.strip("\ufeff \t") for name in (table[0] if table else ())]
        if fieldnames[:2] == QUESTION_HEADER:
            raise QuestionFile
        if not set(NEEDED) <= set(fieldnames):
            raise ValueError("머리줄이 다르다")
        return [dict(zip(fieldnames, cells)) for cells in table[1:]]
    raise ValueError("인코딩을 읽지 못했다")


MONTHS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
MONTH = "(" + "|".join(MONTHS) + ")[a-z]*"
# Excel이 카드 번호(벌-순서)를 날짜(월-일)로 바꾼 모양. (월, 일) 순서로 잡는다
DATE_SHAPES = [
    (re.compile(r"(\d{1,2})-(\d{1,2})"), "md"),  # 1-3처럼 0을 빼고 적음
    (re.compile(r"(\d{1,2})월\s*(\d{1,2})일"), "md"),
    (re.compile(r"\d{4}[-/.]\s*(\d{1,2})[-/.]\s*(\d{1,2})\.?(?:\s+\d.*)?"), "md"),
    (re.compile(r"(\d{1,2})/(\d{1,2})/\d{2,4}(?:\s+\d.*)?"), "md"),
    (re.compile(rf"(\d{{1,2}})[-\s]{MONTH}", re.IGNORECASE), "dm"),
    (re.compile(rf"{MONTH}[-\s](\d{{1,2}})", re.IGNORECASE), "md"),
]


def card_label(raw: str, labels) -> str | None:
    """카드 칸을 manifest 카드 번호로 읽는다. 날짜로 바뀐 번호는 되돌린다."""
    raw = unicodedata.normalize("NFC", raw).strip()
    if raw in labels:
        return raw
    for pattern, order in DATE_SHAPES:
        match = pattern.fullmatch(raw)
        if match is None:
            continue
        first, second = match.groups()
        if order == "dm":
            first, second = second, first
        month = int(first) if first.isdigit() else MONTHS.index(first[:3].lower()) + 1
        label = f"{month}-{int(second):02d}"
        return label if label in labels else None
    return None


def runs_of(rows: list[dict], labels) -> list[tuple[str, list[dict]]]:
    """manifest에 있는 카드 번호의 줄을 파일 순서대로, 같은 번호가 이어지는 덩어리로 나눈다."""
    runs: list[tuple[str, list[dict]]] = []
    for row in rows:
        label = card_label(row.get(CARD) or "", labels)
        if label is None:
            continue
        if runs and runs[-1][0] == label:
            runs[-1][1].append(row)
        else:
            runs.append((label, [row]))
    return runs


def card_answer(label_runs: list[list[dict]], apart: bool) -> CardAnswer:
    """카드 한 장의 줄 전체로 판단과 완료를 정한다.

    apart는 그 번호가 한 덩어리로만 나오고 다른 카드 줄 사이에 끼지 않았다는 뜻이다.
    끼임과 떨어짐은 줄을 실을지 정할 때만 쓰고, 완료와 판단에는 쓰지 않는다.
    """
    used = [row for rows in label_runs for row in rows]

    def cells(name):
        return [(r.get(name) or "").strip() for r in used]

    judgments = [j for j in map(normalize, cells(JUDGMENT)) if j]
    # 처음 읽힌 판단을 쓴다. 양식 줄이 먼저 오고, 붙은 줄이 판단을 뒤집지 못하게 한다
    judgment = judgments[0] if judgments else None
    mixed = len(set(judgments)) > 1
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
    # 같은 번호가 떨어져 다시 나왔거나 끼였거나, 판단이 섞였거나, 문제 없음으로 넘긴 카드는
    # 어느 줄이 그 카드의 것인지 알 수 없어 줄을 싣지 않는다
    withheld = bool(lines) and (not apart or mixed or judgment == "문제 없음")
    return CardAnswer(
        judgment=judgment,
        started=any(cells(START)),
        finished=any(cells(END)),
        lines=() if withheld else lines,
        withheld=withheld,
        rows=len(used),
        unread=judgment is None and any(cells(JUDGMENT)),
        mixed=mixed,
    )


def read_answers(path: Path, labels) -> dict[str, CardAnswer]:
    """답 파일 하나를 카드별로 묶는다. manifest에 없는 카드 번호는 버린다.

    완료와 판단은 그 카드 번호의 줄 전체로 정한다. 줄을 실을지는 따로 정한다. 줄을 복사하고
    카드 칸을 안 고친 경우 가린 카드의 줄이 재현 카드 번호로 들어올 수 있기 때문이다.
    """
    runs = runs_of(read_rows(path), labels)
    by_label: dict[str, list[list[dict]]] = {}
    tucked = set()
    for i, (label, rows) in enumerate(runs):
        if 0 < i < len(runs) - 1 and runs[i - 1][0] == runs[i + 1][0]:
            tucked.add(label)
        by_label.setdefault(label, []).append(rows)
    return {
        label: card_answer(label_runs, len(label_runs) == 1 and label not in tucked)
        for label, label_runs in by_label.items()
    }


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
    others: int  # .csv가 아닌 파일과 하위 폴더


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
    entries = list(answers_dir.iterdir())
    csvs = sorted(p for p in entries if p.is_file() and p.suffix.lower() == ".csv")
    for path in csvs:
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
    return Files(participants, unreadable, questions, len(entries) - len(csvs))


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
    def mixed(self) -> bool:
        return self.participant.answers[self.label].mixed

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


def card_places(bundle: dict) -> dict[str, str]:
    """참가자가 카드에서 본 자리마다의 글. render.card와 같은 번호를 붙인다.

    문구는 '공지3'처럼 줄마다(원문과 대역), 표는 's4'처럼 항목마다(항목 이름과 값)다.
    """
    places = {}
    for key, name in DOCS.items():
        doc = (
            bundle.get(key) if key == "previous_notice" else bundle["wording"].get(key)
        )
        if not doc:
            continue
        texts = [text.splitlines() for text in doc.values() if isinstance(text, str)]
        for number, line in enumerate(zip_longest(*texts, fillvalue=""), start=1):
            places[f"{squeeze(name)}{number}"] = "\n".join(line)
    for key, (_, prefix) in TABLES.items():
        if bundle.get(key):
            for number, (field, text) in enumerate(field_rows(bundle[key]), start=1):
                places[f"{squeeze(prefix)}{number}"] = f"{field}\n{text}"
    return places


def replay(bundle_id: str, goldset: Path = GOLDSET) -> AgentView:
    """재현 묶음을 저장된 응답으로 돌린다. eval.run과 같은 방식이고 새 호출은 없다."""
    path = goldset / "repro" / f"{bundle_id}.json"
    expected = tuple(pair_text(p) for p in read_expected(path)["mismatches"])
    os.environ["LLM_MODE"] = "recorded"
    llm = Replay(path.parent / "responses")
    bundle = load_bundle(path)
    places = tuple(card_places(bundle).items())
    report = check_bundle(bundle, llm)
    if llm.not_found:
        return AgentView(None, (), expected, places)
    found = tuple(finding_text(f) for f in report.findings if f.status != "match")
    return AgentView(agent_judgment(report), found, expected, places)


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


def merged_row(name: str, counts: dict[str, int]) -> str:
    """정상과 확인 불가를 한 칸으로. 확인 불가는 벌마다 많아야 한 장이라
    종류 칸을 나누면 그 칸이 카드 한 장을 가리킨다."""
    repro = counts["repro"]
    hidden = sum(counts.values()) - repro
    return f"| {name} | {repro + hidden} | {repro} | {hidden} |"


def inline(value: str) -> str:
    """markdown 한 줄 안에 넣을 수 있게 줄바꿈과 백틱을 바꾼다."""
    return " / ".join(value.splitlines()).replace("`", "'")


PLACE = re.compile(
    "("
    + "|".join(sorted((squeeze(name) for name in DOCS.values()), key=len, reverse=True))
    + r")(\d+)(?:번째)?(?:줄|행)?|("
    + "|".join(squeeze(prefix) for _, prefix in TABLES.values())
    + r")(\d+)"
)


def place_key(ref: str) -> str | None:
    """'공지 3줄', 'S4' 같은 위치를 card_places의 키로. 형식이 다르면 None."""
    match = PLACE.fullmatch(squeeze(ref))
    if match is None:
        return None
    doc, doc_number, table, table_number = match.groups()
    return f"{doc}{int(doc_number)}" if doc else f"{table}{int(table_number)}"


def on_card(ref: str, value: str, places: dict[str, str]) -> bool:
    """적은 위치와 값이 그 재현 카드에 있는가. 위치를 비웠으면 값이 카드 어딘가에 있으면 된다."""
    value = squeeze(value)
    if ref:
        key = place_key(ref)
        return key in places and value in squeeze(places[key])
    return not value or any(value in squeeze(text) for text in places.values())


def shown_lines(answer: CardAnswer, agent: AgentView):
    """대표 1건에 실을 줄과, 뺀 줄이 있는지.

    줄의 위치와 값이 공개된 재현 카드에 실제로 있을 때만 싣는다. 가린 카드에 적으려던 줄이
    재현 카드 번호로 바로 붙어 들어와도 위치로는 가릴 수 없어서 내용으로 거른다.
    """
    places = dict(agent.places)
    lines = [
        line
        for line in answer.lines
        if (squeeze(line[1]) or squeeze(line[3]))
        and on_card(line[0], line[1], places)
        and on_card(line[2], line[3], places)
    ]
    return lines, answer.withheld or len(lines) < len(answer.lines)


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
        if answer.mixed:
            # 처음 판단이 가린 카드의 줄에서 왔을 수 있어 판단도 싣지 않는다
            md.append(f"  - 참가자 {p.number}: 판단이 둘 이상이라 싣지 않음")
            continue
        lines, withheld = shown_lines(answer, agent)
        # 뺀 줄의 수는 가린 카드에서 찾은 어긋남 수일 수 있어 적지 않는다
        note = " (적은 줄 일부 뺌)" if withheld else ""
        md.append(f"  - 참가자 {p.number}: {answer.judgment}{note}")
        md += [
            f"    - 문구 {inline(w_ref)} `{inline(w_value)}`"
            f" ↔ 대조 {inline(o_ref)} `{inline(o_value)}`"
            for w_ref, w_value, o_ref, o_value in lines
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
            f" 세지 않은 파일·폴더 {files.others}개)."
            " 답 파일은 열지 말고, answers/<참가자>.csv로 한 단계에 두었는지와"
            " 참가자가 보낸 파일이 .csv인지만 본다"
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
    candidates = [d for d in disagreements if not d.mixed]
    mixed = sum(d.mixed for d in disagreements)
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
    if files.others:
        md.append(
            f"- answers/ 안의 세지 않은 파일·폴더 {files.others}개"
            "(.csv가 아닌 파일, 하위 폴더)가 있다."
        )
    if unread:
        md.append(
            f"- 시각은 있는데 판단을 읽지 못한 카드 {unread}장은 완료로 세지 않았다."
        )
    md += [
        "- 가린 묶음(정상, 확인 불가)은 합계만 싣는다.",
        "",
        "| 항목 | 합계 | 재현 | 가린 묶음(정상·확인 불가) |",
        "| --- | --- | --- | --- |",
        merged_row(
            "완료(참가자·카드)", by_kind(manifest, (lbl for _, lbl in completed))
        ),
        merged_row("중도 포기·누락(참가자·카드)", by_kind(manifest, dropped)),
        merged_row("둘 이상이 완료한 묶음", by_kind(manifest, shared)),
        merged_row("사람끼리 판단이 갈린 묶음", by_kind(manifest, split)),
        "",
        (
            "완료는 판단이 셋 가운데 하나이고 시작·끝난 시각이 둘 다 있는 카드다."
            " 한 카드에 줄이 여럿이면 그 번호의 줄을 모두 보고, 판단은 처음 적힌 것으로 센다."
            " 중도 포기·누락은 받은 벌의 카드 가운데 완료가 아닌 것이고,"
            " 벌을 가릴 수 없는 파일은 세지 않는다(그 파일의 완료 카드는 완료와 갈림에 넣는다)."
            " 벌은 파일에서 줄이 가장 많은 카드 번호 앞자리로 정하고, 다른 벌의 카드 번호 줄은"
            " 버린다. Excel이 날짜로 바꾼 카드 번호(01월 03일 등)는 되돌려 읽는다."
            " 한 사람이 파일을 둘 보내면 두 사람으로 센다."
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
    if mixed:
        md.append(
            f"판단이 둘 이상 적힌 카드 {mixed}장은 대표 1건 후보에서 뺐다."
            " 처음 판단이 가린 카드에 적으려던 줄에서 왔을 수 있어서다."
        )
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
    if candidates:
        md += representative(candidates[0], participants, manifest)
    elif disagreements:
        md.append("대표로 실을 수 있는 경우가 없다.")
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
