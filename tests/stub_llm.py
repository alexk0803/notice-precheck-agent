"""시험에서 check_bundle에 넘기는 가짜 LLM."""

import json
from unittest.mock import patch

from agent import llm
from agent.check import CHECKS, check_bundle


class UnexpectedCall(BaseException):
    """시험이 막은 호출. check_bundle은 검사의 예외(Exception)를 확인 불가로 바꾸므로, 시험을 실패시키려면
    그 밖의 BaseException이어야 한다."""


class StubLlm:
    """정해 둔 응답을 돌려준다. 예외를 넣으면 그것을 올리고, None이면 불리는 것 자체를 실패로 본다."""

    mode = "stub"
    model = "stub"

    def __init__(self, reply=None):
        self.reply = reply
        self.calls = 0
        self.live_calls = 0
        self.total_tokens = 0

    def extract(self, instruction, text):
        self.calls += 1
        if self.reply is None:
            raise UnexpectedCall("이 묶음에서는 LLM을 부르면 안 된다")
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


def check_with(name, check, made, client):
    """최종 평가 범위에서 뺀 검사(향후 확장, agent/push.py·schedule.py·audience.py)를 이 호출에서만
    CHECKS 끝에 넣고 묶음 전체를 돌린다. 그 검사가 다른 검사와 함께 돌 때의 판정을 본다.

    호출이 끝나면 CHECKS는 그대로 돌아간다.
    """
    assert name not in CHECKS, f"{name}은 이미 check_bundle이 부르는 검사다"
    with patch.dict(CHECKS, {name: check}):
        return check_bundle(made, client)


def groq_body(claims, tokens=321) -> dict:
    """Groq가 200으로 돌려주는 본문. 답은 {"claims": claims}다."""
    content = json.dumps({"claims": claims}, ensure_ascii=False)
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"total_tokens": tokens},
    }


class FakeGroq:
    """agent.llm.post_json 자리에 끼우는 가짜 Groq. 네트워크로 나가지 않는다.

    steps는 (상태, 헤더, 본문)의 목록이다. 차례대로 내고, 마지막 것은 계속 반복한다.
    """

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def __call__(self, url, headers, body, timeout):
        self.requests.append(body)
        return self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]


def install_fake_groq(monkeypatch, *steps) -> FakeGroq:
    """실제 Groq 대신 FakeGroq가 답하게 한다. 진짜 연결은 시험을 실패시킨다."""

    def no_network(*args, **kwargs):
        raise UnexpectedCall("시험에서 네트워크로 나가면 안 된다")

    fake = FakeGroq(*steps)
    monkeypatch.setattr(llm, "post_json", fake)
    monkeypatch.setattr(llm.urllib.request, "urlopen", no_network)
    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("GROQ_API_KEY", "fake-key-for-tests")
    return fake


class FakeClaude:
    """agent.llm.claude_reply 자리에 끼우는 가짜 Claude. claude CLI를 띄우지 않는다.

    replies는 답 문자열의 목록이다. 차례대로 내고, 마지막 것은 계속 반복한다. 부를 때마다 (모델, 문구)를 남긴다.
    """

    def __init__(self, *replies, tokens=1234):
        self.replies = list(replies)
        self.tokens = tokens
        self.requests = []

    def __call__(self, model, instruction, text):
        self.requests.append((model, text))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return reply, self.tokens


def claude_answer(claims) -> str:
    """Claude가 내는 답 문자열. 답은 {"claims": claims}다."""
    return json.dumps({"claims": claims}, ensure_ascii=False)


def install_fake_claude(monkeypatch, *replies, tokens=1234) -> FakeClaude:
    """기본 공급자(claude)를 FakeClaude가 답하게 한다. CLI를 다루는 시험은 tests/test_claude_cli.py에 있다."""
    fake = FakeClaude(*replies, tokens=tokens)
    monkeypatch.setattr(llm, "claude_reply", fake)
    return fake
