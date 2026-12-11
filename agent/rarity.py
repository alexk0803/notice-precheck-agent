"""레어도 검사. 문구에 적힌 아이템의 레어도를 아이템 정보와 코드로 맞춰 본다. LLM은 쓰지 않는다."""

import re
from collections.abc import Iterator

from agent.discount import nfkc
from agent.item_text import check_item_field, named_before
from agent.llm import LlmClient
from agent.name import NAME
from agent.report import Finding
from agent.wording import original_lang

CHECK = "rarity"
# 레어도 낱말 전체. レア는 スーパーレア 안에도 있어서 늘 낱말 전체를 읽는다
RARITY_WORD = {
    "ja": r"[ァ-ヴー]*レア|ノーマル|コモン",
    "ko": r"(?:[가-힣]+ ?)?레어|노멀|노말|커먼",
}
WORD = {lang: re.compile(word) for lang, word in RARITY_WORD.items()}
# 이름 바로 뒤 괄호. 「月あかりのランタン」（ウルトラレア）, 「달빛 랜턴」(울트라 레어)
BRACKETED = re.compile(rf"{NAME.pattern}\s*[（(]\s*([^()（）\n]+?)\s*[)）]")
# 레어도라고 적은 곳. 「月明かりのランタン」のレア度はレアです, 「달빛 랜턴」의 레어도는 레어입니다
LABELED = {
    "ja": re.compile(
        rf"(?:レア度|レアリティ)\s*(?:[:：]|は|が)?\s*({RARITY_WORD['ja']})(?![ァ-ヴー])"
    ),
    "ko": re.compile(
        rf"(?:레어도|레어리티)\s*(?:[:：]|는|가)?\s*({RARITY_WORD['ko']})"
        r"(?=입니다|이에요|예요|이다|[^가-힣]|$)"
    ),
}


def check_rarity(bundle: dict, llm: LlmClient) -> list[Finding]:
    lang = original_lang(bundle)

    def read(text: str) -> Iterator[tuple[str, str, str]]:
        for match in BRACKETED.finditer(text):
            if WORD[lang].fullmatch(word := nfkc(match[2])):
                yield match[1], word, match[0]
        for match in LABELED[lang].finditer(text):
            if name := named_before(text, match.start()):
                yield name, nfkc(match[1]), match[0]

    return check_item_field(bundle, CHECK, "rarity", read)
