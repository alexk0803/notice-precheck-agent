"""사람 비교용 카드와 답 시트를 비공개 폴더에 만들고, 보여 준 묶음이 그대로인지 확인한다.

    python -m eval.human.render --out eval/private/human-1212
    python -m eval.human.render --check eval/private/human-1212/hashes.csv

카드에는 묶음 이름, 이벤트 이름, 출처, fabricated 표시, 기준 답안, 묶음 종류를 넣지 않는다.
묶음 이름과 종류는 private-manifest.json에만 남는다.
"""

import argparse
import csv
import hashlib
import html
import io
import json
import random
import re
import zipfile
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from agent import load_bundle
from agent.wording import original_lang

REPO = Path(__file__).resolve().parents[2]
GOLDSET = REPO / "goldset"
PRIVATE = REPO / "eval" / "private"
SEED = 20261212  # 벌 안의 카드 순서를 섞는 고정 씨앗
PACKS = 3
KINDS = ("repro", "normal", "unverifiable")
DOCS = {
    "notice": "공지",
    "entry_form": "응모 폼",
    "push": "PUSH",
    "previous_notice": "이전 공지",
}
# 표 이름과 번호 앞글자
TABLES = {
    "event_settings": ("설정", "S"),
    "item_info": ("아이템 정보", "I"),
    "audience_summary": ("발송 대상", "A"),
}
CARD_LABEL = {
    "sales": "판매",
    "target": "대상",
    "sale_type": "판매 종류",
    "discount_pct": "할인율(%)",
    "prices": "가격",
    "item_id": "아이템 ID",
    "price": "판매가",
    "items": "아이템",
    "replica_allowed": "레플리카 허용",
    "period": "기간",
    "start": "시작",
    "end": "끝",
    "unlock_conditions": "해금 조건",
    "condition": "조건",
    "missions": "미션",
    "mission_id": "미션 ID",
    "tag": "태그",
    "schedule": "일정",
    "label": "이름",
    "at": "시각",
    "name": "이름",
    "list_price": "정가",
    "rarity": "레어도",
    "recipe_no": "레시피 번호",
    "replica_eligible": "레플리카 가능",
    "count": "인원",
    "winners_count": "당첨 인원",
}
EMPTY = "(비어 있음)"
ANSWER_HEADER = [
    "카드",
    "시작 시각",
    "끝난 시각",
    "판단",
    "문구 쪽",
    "문구 값",
    "대조 쪽",
    "대조 값",
    "메모",
]
QUESTIONS = [
    "시작 전. 일본어를 읽을 수 있나요? (못 읽음 / 조금 읽음 / 읽음)",
    "시작 전. 공지나 이벤트 설정을 검수해 본 적이 있나요? (없음 / 있음)",
    "다 끝난 뒤. 가장 오래 걸린 일은 무엇이었나요?",
]
HASH_HEADER = ["벌", "카드", "확인 번호"]

STYLE = """<style>
body{font:16px/1.6 system-ui,-apple-system,"Segoe UI","Malgun Gothic","Apple SD Gothic Neo",sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#111}
table{border-collapse:collapse;width:100%;table-layout:fixed;margin:.3rem 0 1.8rem}
th,td{border:1px solid #999;padding:.35rem .5rem;text-align:left;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere}
th{background:#f0f2f5}
.no{width:4rem;white-space:nowrap}
.field{width:40%}
.small,.hint{color:#555;font-size:.9rem}
.hint{margin:.2rem 0}
button{font:inherit;padding:.4rem 1.4rem;margin-right:.8rem}
</style>"""
SHOW_WITHOUT_SCRIPT = (
    "<noscript><style>#material{display:block!important}</style></noscript>"
)
TIMER = """<script>
const pad = (n) => String(n).padStart(2, "0");
const clock = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
const start = document.getElementById("start");
const done = document.getElementById("done");
let began;
start.addEventListener("click", () => {
  began = new Date();
  document.getElementById("material").hidden = false;
  document.getElementById("started").textContent = `시작 ${clock(began)}`;
  start.disabled = true;
  done.disabled = false;
});
done.addEventListener("click", () => {
  const end = new Date();
  const seconds = Math.round((end - began) / 1000);
  document.getElementById("finished").textContent =
    `끝 ${clock(end)} · 걸린 시간 ${Math.floor(seconds / 60)}분 ${seconds % 60}초`;
  done.disabled = true;
});
</script>"""

# 참가자 안내 본문. 문장은 팀장이 쓴 그대로 두고, guide()가 HTML로 옮긴다.
GUIDE_TEXT = """\
## 하는 일

이벤트 공지를 내보내기 전에 공지 문구와 이벤트 설정이 서로 맞는지 확인하는 일이에요. 카드 한 장이 공지 한 건이에요. 카드에는 문구(공지, 응모 폼, PUSH, 이전 공지)와 표(설정, 아이템 정보, 발송 대상)가 있어요. 카드마다 있는 것만 나와요.

틀린 곳이 있는 카드도 있고 없는 카드도 있어요. 한 장에 몇 군데가 틀렸는지도 정해져 있지 않아요.

## 순서

1. 카드를 번호 순서대로 하나씩 열어요. 한 번에 한 장만 열어 두세요.
2. 시작을 누르면 자료가 보이고 시작 시각이 나와요.
3. 문구와 표를 맞춰 보고, 찾은 것을 answers.csv에 적어요.
4. 다 보면 다 봤어요를 눌러요. 끝난 시각과 걸린 시간이 나와요.
5. 시작 시각과 끝난 시각을 answers.csv의 그 카드 줄에 옮겨 적어요.
6. 쉬지 않고 다음 카드로 넘어가요. 쉬어야 하면 다 봤어요를 누른 뒤에 쉬어요.

## 무엇을 맞춰 보나

- 문구에 적힌 값이 표나 다른 문구의 값과 같은지 봐요. 숫자, 날짜, 요일, 기간, 이름, 조건, 태그 같은 값이에요.
- 날짜 옆에 요일이 있으면 그 날짜의 실제 요일과 맞는지도 봐요.
- 이전 공지가 있으면 이번 문구와도 맞춰 봐요. 이전 공지에 있던 항목이 이번 문구에서 빠졌어도 어긋남이에요.
- 값은 원문 글자로 맞춰 봐요. 한국어 대역은 뜻을 알려 주는 번역이라 이름이나 태그가 한국어로 옮겨져 있을 수 있어요.
- 이름은 원문 글자 하나까지 맞춰 봐요. 띄어쓰기와 전각·반각(Ａ와 A처럼 글자 폭만 다른 것) 차이는 같은 것으로 보고, 그 밖에 한 글자만 달라도 어긋남이에요.

## 판단은 셋 중 하나예요

- 어긋남. 문구의 값과 표나 다른 문구의 값이 달라요. 어긋난 곳마다 한 줄씩 적어요.
- 확인 불가. 문구에 적힌 값을 맞춰 볼 값이 자료에 없어요. 무엇이 없는지 메모에 적어요.
- 문제 없음. 맞춰 본 값이 모두 같아요.

어떻게 고칠지, 얼마나 심각한지는 적지 않아도 돼요.

## 답 적는 법

answers.csv에는 카드마다 줄이 하나 있어요. 어긋난 곳이 둘 이상이면 줄을 더하고, 카드 칸에 같은 카드 번호를 적어요.

- 위치는 카드에 붙은 번호로 적어요. 문구는 공지 3줄처럼, 표는 S4(설정), I2(아이템 정보), A1(발송 대상)처럼 적어요.
- 값은 카드에 적힌 글자 그대로 옮겨 적어요.
- 시각은 카드에 나온 시:분:초를 그대로 적어요.

아래는 적는 예예요. 실제 카드의 내용이 아니에요.

| 카드 | 시작 시각 | 끝난 시각 | 판단 | 문구 쪽 | 문구 값 | 대조 쪽 | 대조 값 | 메모 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1-01 | 10:04:12 | 10:06:40 | 어긋남 | 공지 2줄 | 30% | S3 | 10 | |
| 1-02 | 10:06:55 | 10:08:30 | 확인 불가 | 공지 4줄 | 5月10日 | | | 표에 맞춰 볼 값이 없음 |
| 1-03 | 10:08:41 | 10:09:50 | 문제 없음 | | | | | |

## 쓸 수 있는 것

- 달력, 계산기, 종이 메모는 써도 돼요.
- AI, 번역기, 검색, 다른 사람의 도움은 쓰지 않아요. 사람이 눈으로 볼 때 걸리는 시간과 찾는 수를 재는 자리예요.
- 카드를 다른 사람에게 보여 주거나 보내지 않아요.

## 시작 전과 끝난 뒤

1. 시작 전에 questions.csv의 시작 전 질문 두 개에 답해요.
2. 카드를 다 보면 questions.csv의 마지막 질문에 답해요.
3. answers.csv와 questions.csv를 평가 담당에게 보내요. 받는 곳은 자료를 받을 때 함께 안내받아요.
"""


@dataclass(frozen=True)
class Card:
    pack: int  # 벌 번호, 1부터
    number: int  # 벌 안의 순서, 1부터
    path: Path  # 묶음 파일. 이름은 private-manifest.json에만 남는다
    kind: str  # "repro" | "normal" | "unverifiable". manifest에만
    digest: str  # bundle_digest(path)

    @property
    def label(self) -> str:
        return f"{self.pack}-{self.number:02d}"


def bundle_digest(path) -> str:
    """묶음 내용의 확인 번호. 줄바꿈이나 들여쓰기가 바뀌어도 내용이 같으면 같다."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    canonical = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def bundle_files(folder):
    return sorted(
        p for p in folder.glob("*.json") if not p.name.endswith(".expected.json")
    )


def hidden(number, read, path):
    """가린 묶음을 읽는다. 실패하면 원래 오류와 파일 이름 대신 순번만 알린다."""
    try:
        return read(path)
    # 없는 파일(OSError), JSON·글자·형식 오류(ValueError), 기준 답안 칸 오류(KeyError, TypeError)
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(
            f"가린 묶음 {number}번째 파일을 읽지 못했다. A에게 알린다"
        ) from None


def holdout_missing(path) -> bool:
    """형식을 확인하고, 기준 답안에 확인 불가 자리가 있는지 돌려준다."""
    load_bundle(path)
    expected_path = path.with_name(path.stem + ".expected.json")
    return bool(json.loads(expected_path.read_text(encoding="utf-8"))["missing"])


def collect(goldset=GOLDSET) -> dict[str, list[Path]]:
    """재현은 repro 폴더, 정상과 확인 불가는 holdout 기준 답안의 missing으로 가른다."""
    kinds = {"repro": bundle_files(goldset / "repro"), "normal": [], "unverifiable": []}
    for number, path in enumerate(bundle_files(goldset / "holdout"), start=1):
        missing = hidden(number, holdout_missing, path)
        kinds["unverifiable" if missing else "normal"].append(path)
    repro, normal, unverifiable = (len(kinds[k]) for k in KINDS)
    if repro != 13 or not 6 <= normal <= 10 or not 0 <= unverifiable <= 3:
        raise ValueError(
            "사람 비교 자료는 재현 13, 정상 6~10, 확인 불가 0~3이 필요합니다."
            f" 지금은 재현 {repro}, 정상 {normal}, 확인 불가 {unverifiable}입니다"
        )
    return kinds


def plan(kinds, seed=SEED) -> list[Card]:
    """세 벌로 나누고 벌 안의 순서를 섞는다. 같은 입력이면 늘 같은 결과다."""
    packs = [[("repro", p) for p in kinds["repro"][i::PACKS]] for i in range(PACKS)]
    for index, path in enumerate(kinds["normal"]):
        packs[(index + 1) % PACKS].append(("normal", path))
    for index, path in enumerate(kinds["unverifiable"]):
        packs[index].append(("unverifiable", path))
    rng = random.Random(seed)
    cards = []
    for pack, entries in enumerate(packs, start=1):
        rng.shuffle(entries)
        cards += [
            Card(pack, number, path, kind, bundle_digest(path))
            for number, (kind, path) in enumerate(entries, start=1)
        ]
    return cards


def shown(value) -> str:
    if value is True:
        return "예"
    if value is False:
        return "아니요"
    if value is None or value == [] or value == {}:
        return EMPTY
    return str(value)


def rows(value, path=()):
    """(항목, 값) 줄. 항목은 한국어 이름을 › 로 잇고, 목록 순서는 1부터 붙인다."""
    if isinstance(value, dict) and value:
        for key, child in value.items():
            yield from rows(child, (*path, CARD_LABEL.get(key, key)))
    elif isinstance(value, list) and value:
        *head, last = path or (CARD_LABEL["items"],)
        for index, child in enumerate(value, start=1):
            yield from rows(child, (*head, f"{last} {index}"))
    else:
        yield " › ".join(path), shown(value)


def cell(tag, text, css=None):
    attr = f" class='{css}'" if css else ""
    return f"<{tag}{attr}>{html.escape(text)}</{tag}>"


def document_table(name, original, translation):
    if translation is None:
        header = cell("th", "줄", "no") + cell("th", "원문")
        lines = ((line,) for line in original.splitlines())
    else:
        header = cell("th", "줄", "no") + cell("th", "원문") + cell("th", "한국어 대역")
        lines = zip_longest(
            original.splitlines(), translation.splitlines(), fillvalue=""
        )
    body = [
        f"<tr>{cell('td', str(number), 'no')}{''.join(cell('td', t) for t in texts)}</tr>"
        for number, texts in enumerate(lines, start=1)
    ]
    return [
        f"<section><h2>{html.escape(name)}</h2>",
        f"<p class='hint'>위치는 {html.escape(name)} 3줄처럼 적어요.</p>",
        f"<table><tr>{header}</tr>",
        *body,
        "</table></section>",
    ]


def field_table(name, prefix, value):
    if not value:
        return [
            f"<section><h2>{html.escape(name)}</h2>",
            "<p>값이 없어요.</p></section>",
        ]
    header = cell("th", "번호", "no") + cell("th", "항목", "field") + cell("th", "값")
    body = [
        f"<tr>{cell('td', f'{prefix}{number}', 'no')}{cell('td', field)}"
        f"{cell('td', text)}</tr>"
        for number, (field, text) in enumerate(rows(value), start=1)
    ]
    return [
        f"<section><h2>{html.escape(name)}</h2>",
        f"<table><tr>{header}</tr>",
        *body,
        "</table></section>",
    ]


def card(bundle, c: Card) -> str:
    lang = original_lang(bundle)
    parts = [
        "<!doctype html><html lang='ko'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>검수 자료 {c.label}</title>",
        STYLE,
        SHOW_WITHOUT_SCRIPT,
        "</head><body>",
        f"<h1>검수 자료 {c.label}</h1>",
        f"<p class='small'>확인 번호 {c.digest[:8]}</p>",
        (
            "<p>시작을 누르면 자료가 보여요. 문구의 값을 표와 맞춰 보고 answers.csv에 적은 뒤"
            " 다 봤어요를 눌러 주세요. 값은 원문 글자로 맞춰 봐요.</p>"
        ),
        "<p><button id='start' type='button'>시작</button><span id='started'></span></p>",
        "<div id='material' hidden>",
    ]
    for key, name in DOCS.items():
        text = (
            bundle.get("previous_notice")
            if key == "previous_notice"
            else bundle["wording"].get(key)
        )
        if not text:
            continue
        translation = None if lang == "ko" else text.get("ko")
        parts += document_table(name, text[lang], translation)
    for key, (name, prefix) in TABLES.items():
        if key in bundle:
            parts += field_table(name, prefix, bundle[key])
    parts += [
        "</div>",
        "<p>판단은 어긋남, 확인 불가, 문제 없음 가운데 하나예요.</p>",
        (
            "<p><button id='done' type='button' disabled>다 봤어요</button>"
            "<span id='finished'></span></p>"
        ),
        TIMER,
        "</body></html>",
    ]
    return "\n".join(parts) + "\n"


def markdown(text):
    """안내 본문에 쓰는 만큼만 옮긴다. 제목, 번호 목록, 점 목록, 표, 문단."""
    parts = []
    for block in text.strip().split("\n\n"):
        lines = block.splitlines()
        if lines[0].startswith("## "):
            parts.append(cell("h2", lines[0][3:]))
        elif lines[0].startswith("- "):
            parts += ["<ul>", *(cell("li", line[2:]) for line in lines), "</ul>"]
        elif re.match(r"\d+\. ", lines[0]):
            items = (line.split(". ", 1)[1] for line in lines)
            parts += ["<ol>", *(cell("li", item) for item in items), "</ol>"]
        elif lines[0].startswith("|"):
            table = [
                [c.strip() for c in line.strip()[1:-1].split("|")]
                for line in lines
                if not set(line) <= set("|- ")
            ]
            head, *body = table
            parts.append("<table><tr>" + "".join(cell("th", t) for t in head) + "</tr>")
            parts += [
                "<tr>" + "".join(cell("td", t) for t in row) + "</tr>" for row in body
            ]
            parts.append("</table>")
        else:
            parts.append(cell("p", " ".join(lines)))
    return parts


def guide(pack: int, count: int) -> str:
    title = f"공지 검수 안내 · {pack}벌, 카드 {count}장"
    parts = [
        "<!doctype html><html lang='ko'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        cell("title", title),
        STYLE,
        "</head><body>",
        cell("h1", title),
        *markdown(GUIDE_TEXT),
        "</body></html>",
    ]
    return "\n".join(parts) + "\n"


def csv_bytes(header, body) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(header)
    writer.writerows(body)
    return stream.getvalue().encode("utf-8-sig")


def generate(out, goldset=GOLDSET):
    out = Path(out).resolve()
    if not out.is_relative_to(PRIVATE.resolve()) or out == PRIVATE.resolve():
        raise ValueError("출력 폴더는 eval/private/ 아래여야 합니다")
    if out.exists():
        raise ValueError("출력 폴더가 이미 있습니다. 예전 카드와 섞지 않습니다")
    kinds = collect(goldset)
    cards = plan(kinds)
    out.mkdir(parents=True)
    sizes = []
    for pack in range(1, PACKS + 1):
        pack_cards = [c for c in cards if c.pack == pack]
        sizes.append(len(pack_cards))
        files = {
            "00-guide.html": guide(pack, len(pack_cards)).encode("utf-8"),
            **{
                f"{c.label}.html": card(load_bundle(c.path), c).encode("utf-8")
                for c in pack_cards
            },
            "answers.csv": csv_bytes(
                ANSWER_HEADER,
                ([c.label] + [""] * (len(ANSWER_HEADER) - 1) for c in pack_cards),
            ),
            "questions.csv": csv_bytes(["질문", "답"], ([q, ""] for q in QUESTIONS)),
        }
        # 카드는 ZIP 안에만 둔다. 풀린 사본이 없어야 실수로 열 일이 줄어든다
        with zipfile.ZipFile(out / f"pack-{pack}.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(f"pack-{pack}/{name}", data)
    (out / "hashes.csv").write_bytes(
        csv_bytes(HASH_HEADER, ([c.pack, c.label, c.digest] for c in cards))
    )
    manifest = {
        c.label: {"bundle_id": c.path.stem, "kind": c.kind, "digest": c.digest}
        for c in cards
    }
    (out / "private-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    zips = ", ".join(f"pack-{pack}.zip" for pack in range(1, PACKS + 1))
    print(
        f"사람 비교 카드 준비: 재현 {len(kinds['repro'])}·정상 {len(kinds['normal'])}"
        f"·확인 불가 {len(kinds['unverifiable'])}, 벌마다 {'·'.join(map(str, sizes))}장."
        f" {zips}, hashes.csv, private-manifest.json"
    )


def check(hashes: Path, goldset=GOLDSET) -> list[str]:
    """카드로 보여 준 묶음의 내용이 지금 goldset과 같은지 본다. 묶음 이름은 찍지 않는다."""
    current = {bundle_digest(path) for path in bundle_files(goldset / "repro")}
    current |= {
        hidden(number, bundle_digest, path)
        for number, path in enumerate(bundle_files(goldset / "holdout"), start=1)
    }
    with Path(hashes).open(encoding="utf-8-sig", newline="") as stream:
        shown_cards = list(csv.DictReader(stream))
    changed = [row["카드"] for row in shown_cards if row["확인 번호"] not in current]
    same = len(shown_cards) - len(changed)
    print(f"카드 {len(shown_cards)}장 중 같음 {same}, 바뀌었거나 없음 {len(changed)}")
    if changed:
        print(", ".join(changed))
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--out", type=Path, help="카드를 만들 eval/private/ 아래 새 폴더"
    )
    action.add_argument("--check", type=Path, help="만들 때 나온 hashes.csv")
    args = parser.parse_args(argv)
    if args.out:
        generate(args.out)
    elif check(args.check):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
