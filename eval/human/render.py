"""사람 비교용 카드와 답변 CSV 초안을 비공개 폴더에 만든다.

    python -m eval.human.render --out eval/private/human-draft

기준 답안, 묶음 종류, 출처 추정과 fabricated 표시는 카드에 넣지 않는다.
"""

import argparse
import csv
import html
import json
from itertools import zip_longest
from pathlib import Path

from agent import load_bundle

REPO = Path(__file__).resolve().parents[2]
GOLDSET = REPO / "goldset"
PRIVATE = REPO / "eval" / "private"
DOCS = {
    "notice": "공지",
    "entry_form": "응모 폼",
    "push": "PUSH",
    "previous_notice": "이전 공지",
}
FIELDS = {
    "event_settings": "이벤트 설정",
    "item_info": "아이템 정보",
    "audience_summary": "발송 대상 요약",
}


def collect():
    repro = sorted(
        p
        for p in (GOLDSET / "repro").glob("*.json")
        if not p.name.endswith(".expected.json")
    )
    normal, unverifiable = [], []
    for path in sorted((GOLDSET / "holdout").glob("*.json")):
        if path.name.endswith(".expected.json"):
            continue
        expected_path = path.with_name(path.stem + ".expected.json")
        expected = json.loads(expected_path.read_text(encoding="utf-8"))
        (unverifiable if expected["missing"] else normal).append(path)
    if (len(repro), len(normal), len(unverifiable)) != (13, 10, 3):
        raise ValueError("사람 비교 자료는 재현 13·정상 10·확인 불가 3이 필요합니다")
    repro_groups = [repro[index::3] for index in range(3)]
    normal_groups = [[], [], []]
    for index, path in enumerate(normal):
        normal_groups[(index + 1) % 3].append(path)
    return [
        [
            path
            for row in zip_longest(
                repro_groups[person], normal_groups[person], [unverifiable[person]]
            )
            for path in row
            if path is not None
        ]
        for person in range(3)
    ]


def flatten(value, prefix=""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from flatten(child, f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list):
        for index, child in enumerate(value, start=1):
            yield from flatten(child, f"{prefix}[{index}]")
    else:
        yield prefix, str(value)


def card(bundle, number):
    parts = [
        "<!doctype html><html lang='ko'><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>검수 자료 {number}</title>",
        (
            "<style>body{font:16px/1.6 sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem}"
            "pre{white-space:pre-wrap;background:#f5f6f8;padding:1rem}"
            "table{border-collapse:collapse;width:100%}td,th{border:1px solid #aaa;padding:.4rem;text-align:left}"
            "section{margin:2rem 0}</style>"
        ),
        f"<h1>검수 자료 {number}</h1>",
        (
            "<p>시작 시각을 기록하고 아래 자료에서 서로 맞지 않는 값이 있는지 확인해 주세요."
            " 끝난 시각과 어긋난 문서·항목·값을 답변 시트에 적어 주세요.</p>"
        ),
        f"<h2>{html.escape(bundle['event_name'])}</h2>",
    ]
    for key, label in DOCS.items():
        item = bundle.get("wording", {}).get(key)
        if key == "previous_notice":
            item = bundle.get("previous_notice")
        if not item:
            continue
        translated = item.get("ko") or item.get("ja") or ""
        parts += [
            f"<section><h3>{label}</h3>",
            f"<pre>{html.escape(translated)}</pre>",
            "</section>",
        ]
    for key, label in FIELDS.items():
        if key not in bundle:
            continue
        rows = list(flatten(bundle[key]))
        parts += [
            f"<section><h3>{label}</h3>",
            "<table><tr><th>항목</th><th>값</th></tr>",
        ]
        parts += [
            f"<tr><td>{html.escape(field)}</td><td>{html.escape(value)}</td></tr>"
            for field, value in rows
        ]
        parts += ["</table></section>"]
    if "event_settings" not in FIELDS:
        raise AssertionError("설정 표가 빠졌습니다")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def generate(out):
    out = out.resolve()
    if not out.is_relative_to(PRIVATE.resolve()) or out == PRIVATE.resolve():
        raise ValueError("출력 폴더는 eval/private/ 아래여야 합니다")
    if out.exists():
        raise ValueError("출력 폴더가 이미 있습니다. 예전 카드와 섞지 않습니다")
    groups = collect()
    out.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for person, paths in enumerate(groups, start=1):
        folder = out / f"participant-{person}"
        folder.mkdir()
        manifest[str(person)] = []
        with (folder / "answers.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(["card", "started_at", "finished_at", "discrepancies"])
            for number, path in enumerate(paths, start=1):
                bundle = load_bundle(path)
                (folder / f"{number:02d}.html").write_text(
                    card(bundle, number), encoding="utf-8"
                )
                writer.writerow([number, "", "", ""])
                manifest[str(person)].append(path.stem)
    (out / "private-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("사람 비교 카드 준비: 참가자별 9·9·8장, 실제 참가자 답변은 아직 없음")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    generate(args.out)


if __name__ == "__main__":
    main()
