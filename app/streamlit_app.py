"""접수 화면과 리포트 화면. 저장소 맨 위에서 `streamlit run app/streamlit_app.py`로 띄운다."""

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

# streamlit run은 app/만 경로에 넣으므로 저장소 맨 위를 더해 agent와 app을 불러온다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st

from app.fresh import forget_changed

# main에 합친 코드와 샘플 묶음은 Reboot 없이 다음 실행에서 새로 읽는다. 그래서 아래 import가 이 뒤에 온다
if forget_changed():
    st.cache_data.clear()

from agent import Report
from agent.wording import original_lang, original_text
from app.handling import Decision, Release, bundle_state, finding_key
from app.limits import (
    bad_bundle_limits,
    check_within_limits,
    demo_llm,
    show_calls_left,
    show_limit_notice,
    too_long,
)
from app.review_log import append_line, check_line, decision_line, unblock_line
from app.view import (
    CHECK_LABEL,
    CHOICE_HINT,
    CHOICE_LABEL,
    COMPARISON_COLUMNS,
    COMPARISON_ROWS,
    DOC_LABEL,
    FLOW_NOW,
    METHOD_LABEL,
    MODE_LABEL,
    SCOPE_NOTE,
    SETTING_FIELDS,
    STATUS_COLOR,
    STATUS_LABEL,
    WORDING_DOCS,
    bot_line,
    brief_line,
    cards,
    edited_bundle,
    expected_line,
    fix_line,
    flow_line,
    handled_lines,
    headline,
    item_line,
    load_expected,
    load_samples,
    period_text,
    quote_figure,
    quote_text,
    received_line,
    sample_caption,
    sample_option,
    sample_order,
    scope_lines,
    setting_row_name,
    setting_rows,
    side_source,
    state_label,
    target_line,
    usage_line,
    value_text,
)

# 샘플은 개발용 묶음에서만 고른다. 가린 묶음(goldset/holdout/)은 읽지 않는다
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "goldset" / "dev"
RESPONSES_DIR = SAMPLE_DIR / "responses"
KST = timezone(timedelta(hours=9), "KST")
STATE_ALERT = {"blocked": st.error, "releasable": st.success, "unblocked": st.info}


class Round(NamedTuple):
    """지난 검수 한 번. 그 리포트와 담당자가 거기에 한 처리, 검수한 시각을 함께 접어 둔다.

    이전 판정은 바로 앞 차례의 리포트 판정이다. 샘플을 바꾸면 차례를 모두 비운다.
    """

    report: Report
    decisions: dict
    release: Release | None
    at: datetime


def forget_handling():
    """처리와 해제는 지금 리포트를 가리키므로 리포트가 바뀌면 비운다. 처리 기록은 남긴다."""
    st.session_state.decisions = {}
    st.session_state.release = None
    st.session_state.refused = None


def forget_report():
    st.session_state.pop("report", None)
    st.session_state.pop("previous_verdict", None)
    st.session_state.pop("checked_at", None)
    st.session_state.pop("checked_bundle", None)
    st.session_state.rounds = []
    forget_handling()


def current_state():
    """지금 묶음 상태. 리포트가 없으면 None이다."""
    if "report" not in st.session_state:
        return None
    return bundle_state(
        st.session_state.report,
        st.session_state.decisions,
        st.session_state.release,
    )


def write_log(at: datetime, action: str, target: str, reason: str, who: str):
    st.session_state.log.append(
        {
            "시각(KST)": at.astimezone(KST).strftime("%m-%d %H:%M:%S"),
            "묶음": st.session_state.report.bundle_id,
            "처리": action,
            "대상": target,
            "사유": reason,
            "담당자": who,
        }
    )


def log_session() -> str:
    """검수 기록 파일(app/review_log.py)에서 같은 접속의 줄을 묶는 표지. 처음 부를 때 정한다.

    처리 버튼의 콜백은 스크립트보다 먼저 돌아서, 스크립트 맨 위가 아니라 쓰는 곳에서 정한다.
    """
    return st.session_state.setdefault("log_session", uuid4().hex[:8])


def decide(finding, card: str, choice: str):
    """근거 행의 처리 버튼. 고른 것만 적고, 고치는 일은 사람이 근거 보기 칸에서 한다."""
    reason = st.session_state[f"{card}:reason"].strip() if choice == "dismiss" else ""
    try:
        decision = Decision(choice, reason)
    except ValueError as error:
        st.session_state.refused = (card, str(error))
        return
    key = finding_key(finding)
    st.session_state.decisions[key] = decision
    st.session_state.refused = None
    if choice in CHOICE_HINT:
        # 문구나 설정을 고친다고 골랐으면 고칠 칸이 든 근거 보기를 편다
        st.session_state.evidence = True
    who = st.session_state.who.strip()
    at, target = datetime.now(KST), target_line(key)
    write_log(at, CHOICE_LABEL[choice], target, reason, who)
    bundle_id = st.session_state.report.bundle_id
    append_line(
        decision_line(at, log_session(), bundle_id, finding, decision, target, who)
    )


def unblock():
    """사유를 적고 차단을 푼다(FR-21)."""
    reason = st.session_state.release_reason.strip()
    try:
        release = Release(st.session_state.who.strip(), datetime.now(KST), reason)
    except ValueError as error:
        st.session_state.refused = ("release", str(error))
        return
    st.session_state.release = release
    st.session_state.refused = None
    write_log(release.at, "차단 해제", "묶음 전체", release.reason, release.who)
    bundle_id = st.session_state.report.bundle_id
    append_line(unblock_line(log_session(), bundle_id, release))


def show_refusal(where: str):
    if (refused := st.session_state.refused) and refused[0] == where:
        st.warning(refused[1])


def setting_input(field: str, label: str, value, key: str):
    """설정 칸 하나. 참거짓은 체크 상자, 일시는 날짜 칸, 글자는 글 칸, 수는 숫자 칸이다.
    할인율만 100을 넘지 않는다.

    일시는 날짜만 고치고 시각과 시간대는 그대로 둔다.
    """
    if isinstance(value, bool):
        return st.checkbox(label, value, key=key)
    if field.endswith("_date"):
        day = st.date_input(label, date.fromisoformat(value[:10]), key=key)
        return day.isoformat() + value[10:]
    if isinstance(value, str):
        return st.text_input(label, value, key=key)
    top = 100 if field == "discount_pct" else None
    return st.number_input(
        label, min_value=0, max_value=top, value=value, step=1, key=key
    )


def pick_sample(samples: dict[str, dict], expected: dict[str, dict]) -> str:
    """샘플 목록에서 묶음을 고른다. 고른 묶음 id를 돌려준다.

    목록은 높이를 정한 칸 안에서 스크롤하고(높이는 style.css가 화면에 맞춘다), 검수 버튼은 부르는 쪽이 바로 아래에 둔다.
    처음 고르는 샘플은 맨 위 줄이다.
    """
    bundle_ids = sample_order(list(samples))
    with st.container(height=420, border=False, key="queue"):
        return st.radio(
            "샘플 묶음",
            bundle_ids,
            index=0,
            format_func=lambda i: sample_option(samples[i]),
            captions=[sample_caption(samples[i], expected.get(i)) for i in bundle_ids],
            key="sample",
            on_change=forget_report,
            label_visibility="collapsed",
            width="stretch",
        )


def intake(bundle_id: str, bundle: dict) -> dict:
    """고른 묶음의 문구와 설정을 고친다. 검사할 묶음(고친 사본)을 돌려준다.

    근거 보기 칸 안에 문구와 설정을 나란히 둔다. 폰 폭에서는 위아래로 쌓인다.
    """
    wording_column, settings_column = st.columns(2, gap="medium")
    with wording_column:
        wording = intake_wording(bundle_id, bundle)
    with settings_column:
        edits = intake_settings(bundle_id, bundle)
    return edited_bundle(bundle, wording, edits)


def intake_wording(bundle_id: str, bundle: dict) -> dict:
    st.subheader("문구", anchor=False)
    wording = {}
    for doc in WORDING_DOCS:
        if doc in bundle["wording"]:
            # 키에 묶음 id를 넣어서 샘플을 바꾸면 고친 내용이 처음으로 돌아간다
            wording[doc] = st.text_area(
                DOC_LABEL[doc],
                original_text(bundle, doc),
                height="content",
                key=f"{bundle_id}:{doc}",
            )
            # 원문이 한국어가 아니면 한국어 대역을 함께 보인다. 고친 문구와는 맞지 않아 숨긴다
            if original_lang(bundle) != "ko" and wording[doc] == original_text(
                bundle, doc
            ):
                translation = bundle["wording"][doc]["ko"]
                st.caption("번역: " + translation.replace("\n", "  \n"))
    return wording


def intake_settings(bundle_id: str, bundle: dict) -> dict:
    st.subheader("설정", anchor=False)
    settings = bundle["event_settings"]
    edits = {
        field: [
            setting_input(
                field,
                f"{setting_row_name(bundle, row)} {label}",
                row[column],
                f"{bundle_id}:{field}:{i}",
            )
            for i, row in enumerate(setting_rows(settings, table))
        ]
        for field, (table, column, label) in SETTING_FIELDS.items()
    }
    if period := settings.get("period"):
        st.text(f"기간: {period_text(period)}")
    if items := bundle.get("item_info"):
        with st.expander(f"아이템 정보 {len(items)}개"):
            st.caption("검사가 설정과 대조하는 기준 값이에요. 여기서는 고칠 수 없어요.")
            for item in items:
                st.text(item_line(item))
    return edits


def show_handling(finding):
    """근거 행 아래의 처리(FR-18). 확인 불가는 행마다의 처리가 없고 묶음의 차단 해제로 푼다(5.2)."""
    if finding.status == "unverifiable":
        st.caption("확인 불가는 아래 차단 해제에서 사유를 적고 풀어요.")
        return
    key = finding_key(finding)
    card = "|".join((key[0], *key[1]))
    # 고른 처리는 늘 있는 칸에 적는다. 처리를 고른 뒤에야 이 자리에 글이 새로 생기면 아래 사유 칸과 버튼이
    # 다시 그려져서, Enter로 누른 버튼의 키보드 초점이 사라진다(#121)
    chosen = st.container()
    if decision := st.session_state.decisions.get(key):
        with chosen:
            if decision.choice == "dismiss":
                st.markdown(":gray-badge[오탐으로 기각함]")
                st.text(f"기각 사유: {decision.reason}")
            else:
                label, hint = (
                    CHOICE_LABEL[decision.choice],
                    CHOICE_HINT[decision.choice],
                )
                st.markdown(f":violet-badge[{label}] {hint}")
    st.text_input(
        "기각 사유", key=f"{card}:reason", placeholder="오탐으로 기각할 때 적어요"
    )
    for column, choice in zip(st.columns(3), CHOICE_LABEL):
        column.button(
            CHOICE_LABEL[choice],
            key=f"{card}:{choice}",
            on_click=decide,
            args=(finding, card, choice),
            width="stretch",
        )
    show_refusal(card)


def show_finding(number: int, finding):
    """근거 행 하나. 왼쪽 여백에 번호(문구 인용의 표시 번호와 같다), 오른쪽에 판정과 검사와 판정 방법,
    두 쪽의 출처와 값과 인용, 이유, 고칠 곳, 처리가 있다. 칸 키(card-*)는 style.css가 판정 색을 고를 때 쓴다."""
    with st.container(
        horizontal=True, wrap=False, key=f"card-{finding.status}-{number - 1}"
    ):
        st.markdown(f"`{number:02}`", width="content")
        with st.container():
            st.markdown(
                f":{STATUS_COLOR[finding.status]}-badge[{STATUS_LABEL[finding.status]}] "
                f"**{CHECK_LABEL.get(finding.check, finding.check)}** · "
                f"{METHOD_LABEL[finding.method]}"
            )
            for column, side in zip(st.columns(2), finding.sides):
                with column:
                    st.caption(side_source(side.ref))
                    st.markdown(f"**{value_text(side.ref, side.value)}**")
                    if quote := quote_text(side):
                        st.text(quote)
            st.text(f"이유: {finding.reason}")
            if finding.status != "unverifiable":
                st.text(fix_line(finding))
            show_handling(finding)


def show_report(report, previous_verdict, expected: dict | None, bundle: dict):
    """리포트. bundle은 이 리포트를 낸 묶음(검수할 때의 문구와 설정)이라 문구 인용이 그 원문을 쓴다."""
    state = current_state()
    numbered = cards(report.findings)
    # 칸 키(verdict, quote, findings, card-*, flow)는 style.css가 모양을 잡을 때 쓴다
    with st.container(key="verdict"):
        STATE_ALERT[state](headline(state, previous_verdict, report.findings))
        st.markdown(bot_line(state, previous_verdict, report.findings))
    st.caption(usage_line(report))
    if expected:
        # 기준 답안은 고치기 전 샘플의 답이라, 고친 묶음이면 그렇다고 적는다
        note = " (고치기 전 샘플의 답이에요)" if st.session_state.report_edited else ""
        st.caption(expected_line(expected) + note)
    if release := st.session_state.release:
        st.text(
            f"해제: {release.who} · {release.at:%m-%d %H:%M} KST · 사유: {release.reason}"
        )

    # 문구 인용: 근거 행이 가리키는 원문 줄에 교정 표시와 행 번호. 원문을 이스케이프한 HTML이다
    if figure := quote_figure(numbered, bundle):
        with st.container(key="quote"):
            st.markdown(figure, unsafe_allow_html=True)

    if numbered:
        # 근거 행은 상자 없이 줄로 나눈다. 첫 행 위의 먹줄과 끝의 결론 이중선은 style.css가 이 칸에 긋는다
        with st.container(key="findings"):
            for number, finding in enumerate(numbered, 1):
                show_finding(number, finding)

    matches = [f for f in report.findings if f.status == "match"]
    if matches:
        with st.expander(f"일치 {len(matches)}건"):
            for f in matches:
                left, right = f.sides
                st.text(
                    f"{CHECK_LABEL.get(f.check, f.check)} · "
                    f"{side_source(left.ref)} {value_text(left.ref, left.value)} = "
                    f"{side_source(right.ref)} {value_text(right.ref, right.value)}"
                )


def show_release():
    """봇의 말이 아니라 담당자가 하는 일이라 리포트 바로 아래에 따로 둔다."""
    # 담당자는 처리 버튼과 차단 해제가 기록에 남기는 이름이라 그 둘 가까이에 둔다
    st.text_input("담당자", "데모 담당자", key="who")
    if current_state() == "blocked":
        st.subheader("차단 해제", anchor=False)
        st.caption("누가, 언제, 어떤 사유로 풀었는지 처리 기록에 남아요.")
        st.text_input("해제 사유", key="release_reason")
        st.button("사유를 적고 해제", on_click=unblock)
        show_refusal("release")


def show_thread_head(event_name: str, state: str | None):
    """대화 머리: 고른 묶음의 행사 이름과 지금 상태. 상태 앞 네모 표지와 색은 style.css가 칸 키로 그린다."""
    with st.container(
        horizontal=True,
        vertical_alignment="bottom",
        gap="small",
        key=f"thread-{state or 'new'}",
    ):
        st.header(f"「{event_name}」", anchor=False, width="content")
        st.markdown(state_label(state), width="content")


def show_received(key: str, at: datetime, line: str):
    """접수 줄: 가운데에 시각과 접수한 말, 양옆으로 가는 줄(style.css)."""
    with st.container(
        horizontal=True,
        horizontal_alignment="center",
        vertical_alignment="center",
        wrap=False,
        key=key,
    ):
        st.caption(f"`{at:%H:%M}`", width="content")
        st.text(line, width="content")


def show_speaker(key: str, name: str, at: datetime | None = None):
    """말한 쪽 줄: 이름과 시각. 검수 봇 줄은 앞에 표지 그림을 style.css가 그린다."""
    with st.container(
        horizontal=True, vertical_alignment="center", gap="small", key=key
    ):
        st.markdown(f"**{name}**", width="content")
        if at:
            st.caption(f"`{at:%H:%M}`", width="content")


def show_rounds(event_name: str):
    """지난 검수는 접어 두어 지금 판정이 늘 대화 맨 위에 온다. 판정 줄과 근거 행 한 줄씩, 그때 한 처리만 남긴다."""
    if not (rounds := st.session_state.rounds):
        return
    with st.expander(f"지난 검수 {len(rounds)}회 보기"):
        previous = None
        for i, past in enumerate(rounds):
            again = previous is not None
            show_received(f"received-{i}", past.at, received_line(event_name, again))
            show_speaker(f"bot-{i}", "검수 봇", past.at)
            state = bundle_state(past.report, past.decisions, past.release)
            findings = past.report.findings
            st.markdown(f"**{headline(state, previous, findings)}**")
            for finding in cards(findings):
                st.markdown(brief_line(finding))
            if lines := handled_lines(past.decisions, past.release):
                show_speaker(f"person-{i}", "담당자")
                for line in lines:
                    st.text(line)
            previous = past.report.verdict


def show_log():
    st.subheader("처리 기록", anchor=False)
    if st.session_state.log:
        st.table(st.session_state.log, hide_index=True)
    else:
        st.caption("아직 처리한 것이 없어요. 기록은 이 접속 안에서만 남아요.")


st.set_page_config(page_title="출고 전 검수", layout="wide")
# 색과 글자 크기는 .streamlit/config.toml의 테마, 테마로 못 하는 것만 style.css에 둔다
st.html(Path(__file__).with_name("style.css"))
# 머리줄: 제목 옆에 샘플 데이터라는 것과 어느 호출 방식, 모델로 검수하는지 늘 보인다
llm = demo_llm(RESPONSES_DIR)
with st.container(
    key="top", horizontal=True, vertical_alignment="bottom", gap="medium"
):
    st.title("이벤트 공지 출고 전 검수", anchor=False, width="content")
    st.caption(f"샘플 데이터 · {MODE_LABEL[llm.mode]} · {llm.model}", width="content")
st.session_state.setdefault("log", [])
st.session_state.setdefault("rounds", [])
if "decisions" not in st.session_state:
    forget_handling()

check_tab, comparison_tab = st.tabs(["검수", "비교표"])
with check_tab:
    # 흐름 띠는 맨 위에 있지만 검수 버튼을 처리한 뒤에 그린다
    flow = st.container(key="flow")
    # 왼쪽 좁은 단은 샘플 목록과 검수 버튼, 오른쪽 넓은 단은 근거(문구와 설정)와 리포트이고 사이에 가는 세로줄을 둔다.
    # 고치고 다시 검수하는 동안 리포트가 같은 화면에 남는다
    intake_column, report_column = st.columns([0.32, 0.68], gap="large", divider=True)
    samples = st.cache_data(load_samples)(SAMPLE_DIR)
    expected = st.cache_data(load_expected)(SAMPLE_DIR)
    with intake_column:
        with st.container(
            horizontal=True,
            horizontal_alignment="distribute",
            vertical_alignment="bottom",
            key="queue-head",
        ):
            st.header("샘플 묶음", anchor=False, width="content")
            st.caption(f"{len(samples)}개", width="content")
        bundle_id = pick_sample(samples, expected)
        # 검수 버튼은 목록 바로 아래에 둔다. 노트북(1280×720)의 첫 화면에서도 스크롤 없이 보인다.
        # 버튼은 고친 묶음을 받아야 처리할 수 있어서 자리만 먼저 잡고, 근거 칸을 그린 뒤에 그린다.
        # 길이 초과 안내와 남은 실제 호출은 버튼 바로 아래(notes)에 나온다
        button_slot = st.container()
        notes = st.container()

    # 리포트는 검수 봇이 담당자에게 하는 말로 보인다. 담당자가 접수하면 봇이 판정과 고칠 곳을 답한다
    with report_column:
        # 대화 머리(행사 이름과 상태)는 맨 위에 있지만 검수 버튼을 처리한 뒤에 그린다
        head = st.container()
        # 근거 보기: 고른 묶음의 문구와 설정. 접혀 있고, 근거 행에서 문구나 설정을 고친다고 고르면 펴진다(decide)
        with st.expander("근거 보기 · 문구와 설정", key="evidence", on_change="rerun"):
            edited = intake(bundle_id, samples[bundle_id])
        report_area = st.container()

    with intake_column:
        if button_slot.button("검수", type="primary", width="stretch"):
            if refusal := bad_bundle_limits(RESPONSES_DIR) or too_long(edited):
                forget_report()
                notes.error(refusal)
            else:
                previous = st.session_state.get("report")
                if previous:
                    st.session_state.rounds.append(
                        Round(
                            previous,
                            st.session_state.decisions,
                            st.session_state.release,
                            st.session_state.checked_at,
                        )
                    )
                st.session_state.previous_verdict = (
                    previous.verdict if previous else None
                )
                st.session_state.checked_at = datetime.now(KST)
                st.session_state.checked_bundle = edited
                st.session_state.report = check_within_limits(edited, RESPONSES_DIR)
                st.session_state.report_edited = edited != samples[edited["bundle_id"]]
                forget_handling()
                # 검수 기록 파일에 한 줄 남긴다. 못 써도 화면은 이어 간다.
                # 묶음마다 이 접속에서 마지막으로 검수한 판을 따로 둔다. 리포트와 지난 차례는 샘플을
                # 바꾸거나 문구 길이 초과로 비지만, 기록의 recheck와 changed는 그 앞 검수와 견준다
                last_checked = st.session_state.setdefault("log_last_checked", {})
                append_line(
                    check_line(
                        st.session_state.report,
                        st.session_state.checked_at,
                        log_session(),
                        sample=samples[edited["bundle_id"]],
                        checked=edited,
                        before=last_checked.get(edited["bundle_id"]),
                    )
                )
                last_checked[edited["bundle_id"]] = edited
        with notes:
            show_calls_left(RESPONSES_DIR)

    with report_area:
        if "report" in st.session_state:
            report = st.session_state.report
            event_name = samples[report.bundle_id]["event_name"]
            show_rounds(event_name)
            # 지금 차례: 가운데 접수 줄, 검수 봇 줄, 그 아래 리포트. 말풍선과 아바타는 두지 않는다
            at = st.session_state.checked_at
            again = bool(st.session_state.rounds)
            show_received("received", at, received_line(event_name, again))
            show_speaker("bot", "검수 봇", at)
            show_limit_notice(report)
            show_report(
                report,
                st.session_state.previous_verdict,
                expected.get(report.bundle_id),
                st.session_state.checked_bundle,
            )
            show_release()
        else:
            st.caption("샘플을 고르고 검수를 누르면 여기에 리포트가 나와요.")
            # 빈 칸 대신 이 봇이 무엇을 무엇과 맞춰 보는지 적는다. 가짜 결과는 보이지 않는다.
            # 상자 없이 줄로 나누는 모양은 style.css가 칸 키(scope)로 잡는다
            with st.container(key="scope"):
                st.markdown("\n".join(scope_lines()))
                st.markdown(SCOPE_NOTE)
        show_log()

    state = current_state()
    with head:
        show_thread_head(samples[bundle_id]["event_name"], state)
    with flow:
        st.markdown(flow_line(state))
        st.caption(FLOW_NOW[state][1])

with comparison_tab:
    st.table(
        [
            {"방법": row} | dict.fromkeys(COMPARISON_COLUMNS, "미측정")
            for row in COMPARISON_ROWS
        ],
        hide_index=True,
    )
    st.caption(
        "수치는 12/12 마지막 평가 1회와 사람 비교에서 채워요. 그 전에는 미측정으로 둬요."
    )

# 화면 글이 한국어라 문서 언어를 ko로 둔다. Streamlit이 내는 index.html은 lang="en"이라 낭독기가
# 말소리 언어를 영어로 고른다(WCAG 3.1.1). 스크립트는 이 줄 하나이고 받은 글을 넣지 않는다(#121)
st.html(
    "<script>document.documentElement.lang = 'ko'</script>",
    unsafe_allow_javascript=True,
)
