"""Stage 17 results explorer: the stored results, each with a Source button.

Hosted on Streamlit Community Cloud from this public repository (main file explorer/streamlit_app.py, no secrets).
No model is called, no key is read, nothing is stored. Every figure comes from `explorer/figures.toml`, which
`registry.problems()` checks against the committed files it quotes. Run it locally:

    python -m streamlit run explorer/streamlit_app.py

Simulated client engagement for a fictional hotel group; synthetic data.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import registry as rx  # noqa: E402
import streamlit as st  # noqa: E402

COLOURS = {
    "MET": "green",
    "PASS": "green",
    "AS EXPECTED": "blue",
    "MISSED": "red",
    "NOT AS EXPECTED": "red",
    "REJECTED": "orange",
    "KEPT OFF": "orange",
    "NOT VALID": "gray",
    "REPORTED": "gray",
    "PENDING OWNER REVIEW": "violet",
}
# The headline figures, with a short label that fits a metric; the full label is in the help and the Source.
OVERVIEW = {
    "b-3x-err": "Errors at 3x peak (target ≤ 0.1%)",
    "b-peak-p95": "p95 latency at peak (target ≤ 2.5 s)",
    "c-cache-2": "Cost cut, prompt caching (target 30%)",
    "d-heldout-recall": "Held-out escalation, keyword rules",
}
REPO = "https://github.com/vamsialladev/stage17-gateway-observability-public"


def badge(verdict: str) -> str:
    return f":{COLOURS[verdict]}-badge[{verdict}]"


def source_button(figure: rx.Figure, key: str) -> None:
    """The Source button: the file, the run, the exact quote and the line it sits on; the target's too."""
    with st.popover("Source", key=f"src-{key}"):
        st.markdown(f"**{figure.label}**: {figure.value}  \nFrom {rx.where(figure)}")
        if figure.run.isdigit():
            st.markdown(f"[Open the workflow run]({REPO}/actions/runs/{figure.run})")
        st.caption("Quoted word for word from the source:")
        st.code(figure.quote, language=None, wrap_lines=True)
        st.caption("The line in the file:")
        st.code(rx.line_of(figure.source, figure.quote), language=None, wrap_lines=True)
        if figure.target:
            st.caption(f"Target {figure.target}, quoted from `{figure.target_source}`:")
            st.code(figure.target_quote, language=None, wrap_lines=True)


def figure_rows(figures: list[rx.Figure], prefix: str) -> None:
    for figure in figures:
        name, value, target, verdict, source = st.columns([5, 3, 2, 2.4, 1.4], vertical_alignment="center")
        name.markdown(figure.label + (f"  \n:gray[{figure.note}]" if figure.note else ""))
        value.markdown(f"**{figure.value}**")
        target.markdown(f"target {figure.target}" if figure.target else ":gray[–]")
        verdict.markdown(badge(figure.verdict))
        with source:
            source_button(figure, f"{prefix}-{figure.id}")


def part_tab(figures: list[rx.Figure], part: str) -> None:
    for section, members in rx.by_part(figures, part).items():
        st.subheader(section)
        figure_rows(members, part)


def overview_tab(figures: list[rx.Figure]) -> None:
    lookup = rx.by_id(figures)
    columns = st.columns(len(OVERVIEW))
    for column, (figure_id, short) in zip(columns, OVERVIEW.items(), strict=True):
        figure = lookup[figure_id]
        with column:
            st.metric(short, figure.value, help=figure.label)
            st.markdown(badge(figure.verdict))
            source_button(figure, f"overview-{figure.id}")
    st.markdown(
        "**The headline.** Every hotel app calls models through one gateway. I wrote the targets down before "
        "measuring anything. Low load and the check-in peak met every target. At three times the peak, latency "
        "held, but the strict error rate missed its target: some requests waited the full queue time and were told "
        "to retry. Prompt caching cut the model bill, but not by the 30% I registered, and it stays off. The "
        "keyword rules for review replies caught only some of the reviews that need a manager on cases they had "
        "not seen. Of the injection answers the grader flagged, the owner ruled 11 of 12 safe; the one failure was "
        "an answer an output cap cut off mid-sentence. Each miss stands as measured."
    )
    st.markdown(
        "**Next (roadmap).** A model-based escalation check for review replies, registered first and tested on new "
        "cases; shared state so the gateway can run as several copies; if an output cap is ever used, withhold an "
        "answer that hit it instead of showing it."
    )


def evidence_tab(figures: list[rx.Figure]) -> None:
    st.markdown(
        "Every figure on these pages, with the committed file it comes from. Search or filter, then open a "
        "figure's Source button on its own tab."
    )
    left, right = st.columns([3, 2])
    with left:
        text = st.text_input("Search figures, files or runs", key="search")
    with right:
        parts = st.multiselect("Part", list(rx.PARTS), format_func=lambda p: f"{p}: {rx.PARTS[p]}", key="parts")
    shown = rx.search(figures, text, parts)
    st.caption(f"Showing {len(shown)} of {len(figures)} figures.")
    st.dataframe(
        [
            {
                "ID": f.id,
                "Part": f"{f.part}: {rx.PARTS[f.part]}",
                "Figure": f.label,
                "Value": f.value,
                "Target": f.target,
                "Verdict": f.verdict,
                "Source": f.source,
                "Run": f.run,
            }
            for f in shown
        ],
        hide_index=True,
        width="stretch",
    )


def main() -> None:
    st.set_page_config(page_title="Stage 17 results explorer", page_icon="📈", layout="wide")
    st.title("Stage 17 results explorer")
    st.markdown(
        "One model gateway for a hotel group's AI apps: tracing, traffic control, token cost and a golden path for "
        "new use cases. **Simulated client engagement** for a fictional hotel group; **synthetic data**. **Stored "
        "results only:** no model is called, no key is used, nothing is stored. Every figure has a **Source** button "
        "with the file it is quoted from."
    )
    figures = rx.load()
    tabs = st.tabs(["Overview", "A: Tracing", "B: Traffic control", "C: Token cost", "D: Golden path", "Evidence"])
    with tabs[0]:
        overview_tab(figures)
    with tabs[1]:
        st.caption("Checked by tests in CI on every pull request.")
        part_tab(figures, "A")
    with tabs[2]:
        st.caption(
            "Mock model providers that sleep a simulated latency, so this measures the gateway's admission control, "
            "not a real model. Targets registered before the first load test."
        )
        part_tab(figures, "B")
    with tabs[3]:
        st.caption(
            "Live runs on Project 1's knowledge assistant with Claude Haiku 5.5; a lever is kept only if it passes "
            "the registered quality rule."
        )
        part_tab(figures, "C")
    with tabs[4]:
        st.caption(
            "AI drafts for online review replies, built on the template. Staff approve every reply before it is "
            "posted. Held-out cases stay private; only their counts are shown."
        )
        part_tab(figures, "D")
    with tabs[5]:
        evidence_tab(figures)
    st.divider()
    st.caption(
        "Read-only: no model calls, no keys, no sign-in, no analytics. Simulated organisation; synthetic data. "
        "Vamsi Alla."
    )


main()
