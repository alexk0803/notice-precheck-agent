"""접수 화면과 리포트 화면. 저장소 맨 위에서 `streamlit run app/streamlit_app.py`로 띄운다."""

import sys
from pathlib import Path

# streamlit run은 app/만 경로에 넣으므로 저장소 맨 위를 더해 agent와 app을 불러온다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st

from agent import check_bundle, make_llm
from agent.wording import original_lang, original_text
from app.view import (
    CHECK_LABEL,
    DOC_LABEL,
    METHOD_LABEL,
    MODE_LABEL,
    STATUS_COLOR,
    STATUS_LABEL,
    WORDING_DOCS,
    cards,
    edited_bundle,
    first_sample_index,
    headline,
    load_samples,
    period_text,
    quote_text,
    sample_label,
    side_source,
    value_text,
)

# 샘플은 개발용 묶음에서만 고른다. 가린 묶음(goldset/holdout/)은 읽지 않는다
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "goldset" / "dev"
RESPONSES_DIR = SAMPLE_DIR / "responses"


def forget_report():
    st.session_state.pop("report", None)
    st.session_state.pop("previous_verdict", None)


def intake(samples: dict[str, dict]) -> dict:
    """샘플을 고르고 문구와 할인율을 고친다. 검사할 묶음(고친 사본)을 돌려준다."""
    bundle_ids = list(samples)
    bundle_id = st.selectbox(
        "샘플 묶음",
        bundle_ids,
        index=first_sample_index(bundle_ids),
        format_func=lambda i: sample_label(samples[i]),
        key="sample",
        on_change=forget_report,
    )
    bundle = samples[bundle_id]

    st.subheader("문구")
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
            # 원문이 한국어가 아니면 한국어 대역을 함께 보인다
            if original_lang(bundle) != "ko":
                translation = bundle["wording"][doc]["ko"]
                st.caption("번역: " + translation.replace("\n", "  \n"))

    st.subheader("설정")
    settings = bundle["event_settings"]
    discounts = [
        st.number_input(
            f"{row['target']} / {row['sale_type']} 할인율(%)",
            min_value=0,
            max_value=100,
            value=row["discount_pct"],
            step=1,
            key=f"{bundle_id}:discount:{i}",
        )
        for i, row in enumerate(settings.get("sales", []))
    ]
    if period := settings.get("period"):
        st.text(f"기간: {period_text(period)}")
    return edited_bundle(bundle, wording, discounts)


def show_report(report, previous_verdict):
    line = headline(report.verdict, previous_verdict, report.findings)
    if report.verdict == "blocked":
        st.error(line)
    else:
        st.success(line)

    for finding in cards(report.findings):
        with st.container(border=True):
            color = STATUS_COLOR[finding.status]
            st.markdown(
                f":{color}-badge[{STATUS_LABEL[finding.status]}] "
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


st.set_page_config(page_title="출고 전 검수", layout="wide")
st.title("이벤트 공지 출고 전 검수")
# 어느 호출 방식과 모델로 검수하는지 늘 보인다
llm = make_llm(RESPONSES_DIR)
st.markdown(
    f":gray-badge[샘플 데이터] :blue-badge[{MODE_LABEL[llm.mode]} · {llm.model}]"
)

# 접수는 왼쪽, 리포트는 오른쪽. 고치고 다시 검수하는 동안 리포트가 같은 화면에 남는다
intake_column, report_column = st.columns(2, gap="large")
with intake_column:
    st.header("접수")
    edited = intake(st.cache_data(load_samples)(SAMPLE_DIR))
    if st.button("검수", type="primary"):
        previous = st.session_state.get("report")
        st.session_state.previous_verdict = previous.verdict if previous else None
        st.session_state.report = check_bundle(edited, make_llm(RESPONSES_DIR))

with report_column:
    st.header("리포트")
    if "report" in st.session_state:
        show_report(st.session_state.report, st.session_state.previous_verdict)
    else:
        st.caption("샘플을 고르고 검수를 누르면 여기에 리포트가 나와요.")
