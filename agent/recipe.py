"""레시피 번호 검사. 문구에 적힌 아이템의 레시피 번호를 아이템 정보와 코드로 맞춰 본다(FR-06). LLM은 쓰지 않는다."""

import re
from collections.abc import Iterator

from agent.discount import nfkc
from agent.item_text import check_item_field, named_before
from agent.llm import LlmClient
from agent.report import Finding
from agent.wording import original_lang

CHECK = "recipe_no"
# 번호 앞에 붙는 표시. No.3174, Ｎｏ．３１７４, №3174, #3174
NUMBER_MARK = r"(?:[NnＮｎ][OoＯｏ][.．]?|№|[#＃])"
# 레시피 번호라고 적은 곳. \d는 전각 숫자도 받는다
RECIPE = {
    # レシピ番号：No.3174, レシピ番号は2951, レシピNo.５０２１
    "ja": re.compile(
        rf"レシピ\s*(?:番号|ナンバー|{NUMBER_MARK})\s*(?:[:：]|は|が)?\s*"
        rf"{NUMBER_MARK}?\s*(?P<number>\d+)(?!\d)"
    ),
    # 레시피 번호: No.3174, 레시피 번호는 2951, 레시피 No.５０２１
    "ko": re.compile(
        rf"레시피\s*(?:번호|넘버|{NUMBER_MARK})\s*(?:[:：]|는|가)?\s*"
        rf"{NUMBER_MARK}?\s*(?P<number>\d+)(?!\d)"
    ),
}


def check_recipe_no(bundle: dict, llm: LlmClient) -> list[Finding]:
    pattern = RECIPE[original_lang(bundle)]

    def read(text: str) -> Iterator[tuple[str, str, str]]:
        for match in pattern.finditer(text):
            if name := named_before(text, match.start()):
                yield name, nfkc(match["number"]), match[0]

    return check_item_field(bundle, CHECK, "recipe_no", read)
