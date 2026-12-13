"""Stored results for the Stage 17 results explorer (`explorer/streamlit_app.py`). Reads committed files only.

Every figure in `explorer/figures.toml` quotes its source word for word: a committed result page, report, the
verification log or a registration. `problems()` proves that every number a figure shows is in its quote, that every
target is quoted from the registration (or gate) it names, and that every MET or MISSED follows from the value and
the target. Nothing here calls a model, reads a key, opens a network connection or writes a file.

Simulated client engagement for a fictional hotel group; synthetic data.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIGURES = ROOT / "explorer" / "figures.toml"
PARTS = {
    "A": "Tracing",
    "B": "Traffic control",
    "C": "Token cost",
    "D": "Golden path",
}
# MET and MISSED are judged from the value and the target; the rest are stated, never computed.
JUDGED = ("MET", "MISSED")
EXPECTED = ("AS EXPECTED", "NOT AS EXPECTED")
VERDICTS = (*JUDGED, *EXPECTED, "REJECTED", "KEPT OFF", "REPORTED", "NOT VALID", "PASS", "PENDING OWNER REVIEW")
# Sources a figure may never cite: held-out cases or their reports, the private injection hand check (it quotes the
# answers in full; the public owner-review page holds the rulings), secrets.
FORBIDDEN = re.compile(r"held-?out|names-test|injection-hand-check|(^|/)\.env|secrets", re.I)

# A number on screen; "3x" in "3x peak" is a name, not a result, and so are digits inside words (B1, Q3, R09).
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\dx×])%?")
FRACTION = re.compile(r"(?<![\w.])(\d+)\s*(?:/|of)\s*(\d+)")


@dataclass(frozen=True)
class Figure:
    id: str
    part: str
    section: str
    label: str
    value: str
    verdict: str
    source: str
    quote: str
    run: str = ""
    note: str = ""
    target: str = ""
    target_source: str = ""
    target_quote: str = ""
    limit_min: float | None = None
    limit_max: float | None = None


def load(path: Path = FIGURES) -> list[Figure]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [Figure(**entry) for entry in data["figure"]]


def tokens(text: str) -> set[str]:
    """The numbers in a text as written, without commas or a percent sign: "1,000" and "26.7%" give 1000 and 26.7."""
    return {token.rstrip("%").replace(",", "") for token in NUMBER.findall(text)}


@cache
def text_of(source: str) -> str:
    return (ROOT / source).read_text(encoding="utf-8")


def measured(value: str) -> list[float]:
    """The numbers a verdict is judged on: fractions as percentages ("1/3" is 33.3), otherwise every number."""
    fractions = [100 * int(a) / int(b) for a, b in FRACTION.findall(value) if int(b) > 0]
    if fractions:
        return fractions
    return [float(t) for t in tokens(value)]


def within(figure: Figure) -> bool | None:
    """Whether every measured number is inside the figure's limits; None if it has no limits or no number."""
    if figure.limit_min is None and figure.limit_max is None:
        return None
    values = measured(figure.value)
    if not values:
        return None
    low = figure.limit_min if figure.limit_min is not None else float("-inf")
    high = figure.limit_max if figure.limit_max is not None else float("inf")
    return all(low - 1e-9 <= v <= high + 1e-9 for v in values)


def judged(figure: Figure) -> str | None:
    inside = within(figure)
    if inside is None:
        return None
    if figure.verdict in EXPECTED:
        return EXPECTED[0] if inside else EXPECTED[1]
    return "MET" if inside else "MISSED"


def _limit_tokens(figure: Figure) -> set[str]:
    return {f"{v:g}" for v in (figure.limit_min, figure.limit_max) if v is not None}


def problems(figures: list[Figure]) -> list[str]:
    """Everything wrong with the figures; an empty list means every figure traces to its source."""
    found: list[str] = []
    seen: set[str] = set()
    for f in figures:
        at = f"{f.id}:"
        if f.id in seen:
            found.append(f"{at} duplicate id")
        seen.add(f.id)
        if f.part not in PARTS:
            found.append(f"{at} unknown part {f.part!r}")
        if f.verdict not in VERDICTS:
            found.append(f"{at} unknown verdict {f.verdict!r}")
        for source in filter(None, (f.source, f.target_source)):
            if FORBIDDEN.search(source.replace("\\", "/")) or not (ROOT / source).is_file():
                found.append(f"{at} source {source!r} is missing or may not be cited")
        if any(p.startswith(at) and "source" in p for p in found):
            continue
        if not f.quote or f.quote not in text_of(f.source):
            found.append(f"{at} quote not found in {f.source}")
        stray = (tokens(f.value) | tokens(f.label) | tokens(f.note)) - tokens(f.quote) - tokens(f.target_quote)
        if stray:
            found.append(f"{at} numbers not in its quotes: {sorted(stray)}")
        if f.target or f.target_source or f.target_quote:
            if not (f.target and f.target_source and f.target_quote):
                found.append(f"{at} a target needs target, target_source and target_quote")
            elif f.target_quote not in text_of(f.target_source):
                found.append(f"{at} target quote not found in {f.target_source}")
            elif not tokens(f.target) or not tokens(f.target) <= tokens(f.target_quote):
                found.append(f"{at} target {f.target!r} is not in its quote")
            elif not {f"{float(t):g}" for t in tokens(f.target)} >= _limit_tokens(f):
                found.append(f"{at} limits {sorted(_limit_tokens(f))} are not the target {f.target!r}")
        if f.verdict in JUDGED + EXPECTED:
            verdict = judged(f)
            if verdict is None:
                found.append(f"{at} {f.verdict} needs a target with limits and a measured value")
            elif verdict != f.verdict:
                found.append(f"{at} says {f.verdict} but the value and the target give {verdict}")
    return found


def by_part(figures: list[Figure], part: str) -> dict[str, list[Figure]]:
    """One part's figures by section, in file order."""
    out: dict[str, list[Figure]] = {}
    for f in figures:
        if f.part == part:
            out.setdefault(f.section, []).append(f)
    return out


def by_id(figures: list[Figure]) -> dict[str, Figure]:
    return {f.id: f for f in figures}


def where(figure: Figure) -> str:
    """Where a figure comes from, in words: the file and the run."""
    place = f"`{figure.source}`"
    if figure.run.isdigit():
        place += f"; GitHub Actions run {figure.run}"
    elif figure.run:
        place += f"; {figure.run}"
    return place


def line_of(source: str, quote: str) -> str:
    """The numbered line of a file that holds the start of a quote."""
    first = quote.splitlines()[0] if quote else ""
    for number, line in enumerate(text_of(source).splitlines(), start=1):
        if first and first in line:
            return f"line {number}: {line.strip()}"
    return ""


def search(figures: list[Figure], text: str, parts: list[str]) -> list[Figure]:
    words = text.lower().split()
    out = []
    for f in figures:
        if parts and f.part not in parts:
            continue
        haystack = " ".join([f.id, f.section, f.label, f.value, f.verdict, f.source, f.run, f.target]).lower()
        if all(word in haystack for word in words):
            out.append(f)
    return out
