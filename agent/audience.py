"""발송 인원 검사. 문구가 이 메시지를 N명에게 보낸다고 적은 인원을 발송 대상 요약의 인원과 코드로 맞춘다
(FR-11, 재현 2026-12-01). LLM은 쓰지 않는다.

12/11 사수 결정으로 최종 평가 범위에서 뺐다. 향후 확장. check_bundle은 부르지 않는다(agent/check.py의 CHECKS).
재현 점수를 더 올리지 못하고 가린 정상 묶음을 잘못 막을 위험만 있어서다. 단위 시험은 tests/test_audience.py다.

「当選された20名の方へ任命メッセージをお送りします」처럼 인원 바로 뒤에 へ·に와 메시지(メッセージ, トーク,
お知らせ 같은 것)를 보낸다는 말이 이어질 때만 읽는다. 대상 이름은 그 메시지다. 抽選で20名様に…をお届け처럼
경품을 보내는 말, 後日·別途·個別に(별도로)처럼 나중에나 따로 보내는 메시지, お送りしました·발송 완료처럼 이미
보낸 메시지, 約3000名처럼 어림으로 적은 인원, 인원이 둘 이상 적힌 줄, 그런 문장이 묶음에 둘 이상이면 이 메시지의
발송 인원인지 정할 수 없어 아무것도 내지 않는다. 발송 대상의 조건(当選者와 応募者全員)이 같은 뜻인지는 LLM의
글 뜻 대조 몫이라 하지 않는다.
"""

import re

from agent.llm import LlmClient
from agent.report import Finding, Side, mismatch_status
from agent.weekday import DOCS
from agent.wording import line_of, original_lang, original_text

CHECK = "audience_count"
FIELD = "audience_count"
# 보내는 것이 메시지인 말. 끝이 이것이어야 한다(限定アイテム, 報酬은 경품이다)
MESSAGE = {
    "ja": "メッセージ|トーク|メール|お知らせ|通知|レター|手紙",
    "ko": "메시지|토크|메일|알림|안내|편지",
}
# N명에게 메시지를 보낸다. 当選された20名の方へ任命メッセージをお送りします, 당첨된 20명에게 임명 메시지를 보내 드립니다.
# 대상 이름에는 조사(20名へのメッセージ의 の, 20명에게는의 는)를 넣지 않는다.
# 이미 보냈다는 말(お送りしました, 보내 드렸습니다, 발송 완료했습니다)은 이 문구와 따로 보낸 메시지를 알리는 것이라 읽지 않는다
SEND = {
    "ja": re.compile(
        r"(?<![\d.,])(?P<count>\d+)\s*(?:名|人)(?:の方々?|様|さま|の皆さま|の皆様|のみなさま)?"
        r"\s*(?:へ|に)(?:は|の)?[、，\s]*"
        rf"(?P<what>[^\s、。，！!？?「」『』を]{{0,20}}(?:{MESSAGE['ja']}))"
        r"を(?:お送り|お届け|送信|配信|送り|届け)(?!(?:いた|致)?し?ました|済)"
    ),
    "ko": re.compile(
        r"(?<![\d.,])(?P<count>\d+)\s*명(?:의\s*분들?|\s*분들?|님)?(?:에게|께)(?:는)?\s*"
        rf"(?P<what>[^\s,.!?「」『』][^,.!?「」『』\n]{{0,20}}?(?:{MESSAGE['ko']}))"
        r"(?:을|를)\s*(?:보내|발송|전송|전해|드립|드려)(?!\s*(?:드렸|했|하였|되었|됐|완료))"
    ),
}
# 줄 안의 인원. 둘 이상이면 어느 것이 발송 인원인지 정할 수 없다
HEADCOUNT = {
    "ja": re.compile(r"\d+\s*(?:名|人)"),
    "ko": re.compile(r"\d+\s*명"),
}
# 나중에나 따로 보내는 메시지. 이번 문구의 발송 대상이 아니다
LATER = re.compile(
    r"後日|後ほど|のちほど|追って|改めて|別途|個別|別に|추후|나중에|후일|별도|따로|개별"
)
# 인원 바로 앞의 어림말. 約3000名, 약 3000명은 발송 대상 요약의 인원과 같지 않아도 된다
ROUGH = re.compile(r"(?:約|およそ|おおよそ|最大|약|대략|최대)\s*$")


def check_audience_count(bundle: dict, llm: LlmClient) -> list[Finding]:
    summary = bundle.get("audience_summary")
    if summary is None:
        return []
    lang = original_lang(bundle)
    found = [
        (doc, match)
        for doc in DOCS
        if doc in bundle["wording"]
        for match in SEND[lang].finditer(original_text(bundle, doc))
    ]
    if len(found) != 1:
        return []
    doc, match = found[0]
    text = original_text(bundle, doc)
    line = line_of(text, match.start())
    if (
        LATER.search(line)
        or ROUGH.search(text[: match.start()])
        or len(HEADCOUNT[lang].findall(line)) != 1
    ):
        return []
    written, count = int(match["count"]), summary["count"]
    what = match["what"].strip()
    sides = (
        Side(f"{doc}[{what}].{FIELD}", written, match[0]),
        Side(f"audience_summary[{what}].{FIELD}", count, "audience_summary.count"),
    )
    if written == count:
        status = "match"
        reason = f"공지와 발송 대상 요약의 발송 인원이 모두 {count}명"
    else:
        status = mismatch_status(sides[0].ref)
        reason = f"공지의 발송 인원은 {written}명, 발송 대상 요약은 {count}명"
    return [Finding(CHECK, status, sides, reason, "code", "compare")]
