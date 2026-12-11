"""문구의 원문. 묶음의 lang(없으면 ja)이 원문의 언어이고, 검사는 원문만 읽는다.

글자를 맞춰 보는 정규화(전각·반각, 공백, 따옴표)도 여기 둔다. 여러 검사가 같은 규칙으로 맞춰 본다.
"""

import re
import unicodedata

DEFAULT_LANG = "ja"
QUOTES = "「」『』\"' "


def original_lang(bundle: dict) -> str:
    return bundle.get("lang", DEFAULT_LANG)


def original_text(bundle: dict, doc: str) -> str:
    """문구 하나(notice, entry_form, push)의 원문."""
    return bundle["wording"][doc][original_lang(bundle)]


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def squash(text: str) -> str:
    """전각·반각 차이와 공백·줄바꿈을 없앤다."""
    return re.sub(r"\s+", "", nfkc(text))


# 같은 글자로 보는 꼴이 여럿인 장음과 물결표. NFKC는 ｰ를 ー로, －를 -로, ～를 ~로 바꾸지만
# ―(U+2015), −(U+2212), 〜(U+301C)는 그대로 둔다
FOLD = str.maketrans(dict.fromkeys("‐‑‒–—―−-", "ー") | {"〜": "~"})


def fold(text: str) -> str:
    """squash에 더해 장음과 물결표의 여러 꼴을 하나로 맞춘다. 이름과 이전 공지 항목을 맞춰 볼 때 쓴다."""
    return squash(text).translate(FOLD)


def line_of(text: str, at: int) -> str:
    """text의 at 자리가 든 줄. 앞뒤 공백만 뺀 원문 그대로라 근거 행에 인용할 수 있다."""
    start = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at)
    return text[start : end if end >= 0 else len(text)].strip()


def clean(name) -> str:
    return name.strip().strip(QUOTES) if isinstance(name, str) else ""
