"""문구의 원문. 묶음의 lang(없으면 ja)이 원문의 언어이고, 검사는 원문만 읽는다."""

DEFAULT_LANG = "ja"


def original_lang(bundle: dict) -> str:
    return bundle.get("lang", DEFAULT_LANG)


def original_text(bundle: dict, doc: str) -> str:
    """문구 하나(notice, entry_form, push)의 원문."""
    return bundle["wording"][doc][original_lang(bundle)]
