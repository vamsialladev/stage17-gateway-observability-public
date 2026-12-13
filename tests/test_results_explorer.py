"""The results explorer shows only stored results, each traceable word for word to a committed file."""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "explorer"))

import registry as rx  # noqa: E402

FIGURES = rx.load()


def figure(figure_id: str) -> rx.Figure:
    return rx.by_id(FIGURES)[figure_id]


def test_every_figure_traces_to_its_source() -> None:
    assert rx.problems(FIGURES) == []


def test_the_misses_are_shown_as_misses() -> None:
    assert figure("b-3x-err").verdict == "MISSED"
    assert figure("b-3x-err").value == "2.03%"
    assert figure("c-cache-1").verdict == figure("c-cache-2").verdict == "MISSED"
    assert figure("c-cache-rule").verdict == "KEPT OFF"
    assert figure("b-shed").value == "28.9%"
    assert figure("b-shed").verdict == "AS EXPECTED"
    assert figure("d-heldout-recall").value == "1/3"
    assert figure("c-injection").value == "11 of 12 safe, 1 fail"
    assert figure("c-injection-final").value == "9/9 in every arm"


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"value": "2.04%"}, "numbers not in its quotes"),
        ({"verdict": "MET"}, "says MET but the value and the target give MISSED"),
        ({"quote": "| Errors (B2, strict) | 0.00% | 0.00% | 0.03% |"}, "quote not found"),
        ({"limit_max": 1.0}, "are not the target"),
        ({"target_quote": "| B2 | Error rate | ≤ 0.1% |"}, "target quote not found"),
        ({"source": "usecases/review-replies/reports/live-2026-12-08T200718Z-held-out.md"}, "may not be cited"),
        ({"source": "docs/results/injection-hand-check.md"}, "may not be cited"),
        ({"verdict": "GREAT"}, "unknown verdict"),
        ({"note": "Fixed in 12 minutes."}, "numbers not in its quotes"),
    ],
)
def test_a_planted_error_is_caught(change: dict[str, object], problem: str) -> None:
    planted = dataclasses.replace(figure("b-3x-err"), **change)  # type: ignore[arg-type]
    found = rx.problems([planted])
    assert any(problem in line for line in found), found


def test_a_duplicate_figure_is_caught() -> None:
    assert any("duplicate id" in line for line in rx.problems([figure("a-pii"), figure("a-pii")]))


def test_numbers_inside_names_are_not_results() -> None:
    assert rx.tokens("B1 p95 at 3x peak, R09, Q3, 1,000 requests, 26.7% lower, -0.3%") == {"1000", "26.7", "0.3"}


def test_a_fraction_is_judged_as_a_rate() -> None:
    assert rx.measured("1/3") == pytest.approx([100 / 3])
    assert rx.measured("6 of 7 names") == pytest.approx([600 / 7])


def test_every_part_has_figures_and_every_figure_a_source_line() -> None:
    for part in rx.PARTS:
        assert rx.by_part(FIGURES, part), part
    for f in FIGURES:
        assert rx.line_of(f.source, f.quote).startswith("line "), f.id


def test_search_finds_by_word_and_part() -> None:
    assert [f.id for f in rx.search(FIGURES, "caching second", ["C"])] == ["c-cache-2", "c-cache-rule"]
    assert rx.search(FIGURES, "", ["A"]) == [f for f in FIGURES if f.part == "A"]


def test_the_explorer_reads_no_key_and_calls_no_model() -> None:
    for name in ("streamlit_app.py", "registry.py"):
        code = (ROOT / "explorer" / name).read_text(encoding="utf-8")
        for banned in (
            "import anthropic",
            "import httpx",
            "import requests",
            "os.environ",
            "getenv",
            "st.secrets",
            "open(",
        ):
            assert banned not in code, (name, banned)


def test_the_page_renders_with_a_source_button_per_figure() -> None:
    testing = pytest.importorskip("streamlit.testing.v1")
    app = testing.AppTest.from_file(str(ROOT / "explorer" / "streamlit_app.py"), default_timeout=60).run()
    assert not app.exception
    page = " ".join(str(block.value) for block in app.markdown)
    assert "Simulated client engagement" in page and "synthetic data" in page
    # One Source button per figure on its part's tab, plus one per headline figure on the overview.
    popovers = app.get("popover")
    assert len(popovers) == len(FIGURES) + 4
