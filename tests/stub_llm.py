"""시험에서 check_bundle에 넘기는 가짜 LLM."""


class StubLlm:
    """정해 둔 응답을 돌려준다. 예외를 넣으면 그것을 올리고, None이면 불리는 것 자체를 실패로 본다."""

    mode = "stub"
    model = "stub"

    def __init__(self, reply=None):
        self.reply = reply
        self.calls = 0
        self.total_tokens = 0

    def extract(self, instruction, text):
        self.calls += 1
        if self.reply is None:
            raise AssertionError("이 묶음에서는 LLM을 부르면 안 된다")
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def claim(sale, item, pct, evidence):
    return {
        "target": item,
        "sale_type": sale,
        "discount_pct": pct,
        "evidence": evidence,
    }


def bundle(notice, sales=(), period=None, lang=None, **docs):
    """공지와 설정만 있는 시험용 묶음. sales는 (세일, 아이템, 할인율)의 목록이다.

    lang이 ko면 문구를 한국어 원문으로 넣고, 없으면 일본어 원문에 대역 "-"을 붙인다.
    """
    settings = {
        "sales": [
            {"target": item, "sale_type": sale, "discount_pct": pct}
            for sale, item, pct in sales
        ]
    }
    if period:
        settings["period"] = {"start": period[0], "end": period[1]}
    texts = {"notice": notice, **docs}
    if lang == "ko":
        wording = {doc: {"ko": text} for doc, text in texts.items()}
    else:
        wording = {doc: {"ja": text, "ko": "-"} for doc, text in texts.items()}
    made = {
        "bundle_id": "test",
        "event_name": "test",
        "wording": wording,
        "event_settings": settings,
    }
    if lang:
        made["lang"] = lang
    return made


def item_bundle(item_info, prices=(), items=(), sales=()):
    """설정과 아이템 정보를 대조하는 시험용 묶음. prices는 (item_id, 판매가), items는 (item_id, 레플리카 허용)의 목록이다."""
    made = bundle("新アイテム登場", sales=sales)
    if prices:
        made["event_settings"]["prices"] = [
            {"item_id": item_id, "price": price} for item_id, price in prices
        ]
    if items:
        made["event_settings"]["items"] = [
            {"item_id": item_id, "replica_allowed": allowed}
            for item_id, allowed in items
        ]
    made["item_info"] = list(item_info)
    return made


def findings_of(report, check):
    return [f for f in report.findings if f.check == check]


def pair(finding):
    return {(side.ref, side.value) for side in finding.sides}
