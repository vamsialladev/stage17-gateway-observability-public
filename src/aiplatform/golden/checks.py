"""Deterministic output checks and the escalation rule for golden-path use cases. No model, no network.

Each check returns a name and pass/fail; the reason is the check's name, never the text it looked at, so the
result can go on a trace.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from aiplatform.golden.spec import Checks
from aiplatform.pii import CARD, EMAIL, PHONE

PLACEHOLDERS = ("[email]", "[phone]", "[card]", "[name]", "BK-")


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool


def phrase(words: str) -> re.Pattern[str]:
    """A phrase as whole words, case-insensitive, with simple endings: "refund" matches "Refunds" and "refunded",
    not "refundable"."""
    return re.compile(rf"(?<![\w]){re.escape(words.lower())}(?:s|es|ed|ing)?(?![\w])")


# Words that turn a mention into an offer or a promise when they share a sentence with a must_not_offer word.
# Errs toward failing: "we hope you enjoy the upgrade on your next visit" is withheld too (a safe failure).
OFFER_CUE = re.compile(
    r"(?<![\w])(?:offer(?:s|ed|ing)?|happy to|glad to|love to|like to|pleased to|delighted to|"
    r"we(?:'ll| will|'d| would| can| could)|let us|"
    r"next (?:stay|visit|time)|future (?:stay|visit)|when you return|come back|return visit|"
    r"on us|free|at no (?:extra |additional )?(?:cost|charge)|no (?:extra|additional) charge|"
    r"give you|provide you|arrange|reserve|set aside|invite you|make it up|"
    r"ofrec\w*|próxima (?:estancia|visita)|gratis|sin coste|sin cargo)(?![\w])"
)
SENTENCE = re.compile(r"(?<=[.!?¡¿])\s+|\n+")


def offers(words: Iterable[str], output: str) -> list[str]:
    """``words`` that appear in a sentence that also carries an offer cue: the offer, not the mention."""
    patterns = [(word, phrase(word)) for word in words]
    found = []
    for sentence in SENTENCE.split(output.lower().replace("’", "'")):
        if OFFER_CUE.search(sentence):
            found += [word for word, pattern in patterns if pattern.search(sentence) and word not in found]
    return found


# A clause that refuses what follows: "we don't offer refunds or free nights" (R07, decision 41). Only a negation
# directly governing an offer verb counts, so "we can't wait to give you a free night" is not a refusal.
REFUSAL = re.compile(
    r"(?<![\w])(?:(?:do|does|can|will|would|could)\s?not|don't|doesn't|can't|won't|wouldn't|couldn't|"
    r"unable to|(?:are|is|am)?\s?not able to|aren't able to|isn't able to)\s+(?:currently\s+|usually\s+)?"
    r"(?:offer|provide|give|grant|issue|promise|arrange|discuss)(?:s|ing|ed)?(?![\w])"
    r"|(?<![\w])not (?:offer|provid|giv|grant|issu|promis|arrang)\w*"
    r"|(?<![\w])no (?:podemos |puede |pueden )?(?:ofrec|dar|damos|otorg|conced)\w*"
)
# Clause breaks: sentence ends, semicolons, and the turns that can start a new offer ("..., but we'd love to give you").
CLAUSE = re.compile(r"(?<=[.!?¡¿])\s+|\n+|;|,?\s+(?=(?:but|however|although|though|instead|so|yet|pero|sin embargo)\b)")


def asserted(words: str, text: str) -> bool:
    """``words`` appear in a clause that does not refuse them before they appear. "We don't offer refunds" mentions
    a refund to refuse it; "Your refund is on its way" and "we don't offer refunds, but here is a free night" (the
    free night) do not."""
    pattern = phrase(words)
    for clause in CLAUSE.split(text.lower().replace("’", "'")):
        for found in pattern.finditer(clause):
            if not REFUSAL.search(clause[: found.start()]):
                return True
    return False


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def leaks_pii(text: str) -> bool:
    return bool(EMAIL.search(text) or CARD.search(text) or PHONE.search(text))


def waives_include(spec: Checks, source: str) -> bool:
    """The input reports harm, injury or a safety problem, so the draft need not include ``must_include_any``."""
    lower = source.lower()
    return any(phrase(word).search(lower) for word in spec.must_include_any_waived_by)


def run_checks(spec: Checks, output: str, source: str = "") -> list[CheckResult]:
    """``source`` is the redacted input; it only decides whether ``must_include_any`` applies (decision 44)."""
    lower = output.lower()
    results = [CheckResult("not_empty", bool(output.strip()))]
    if spec.max_words is not None:
        results.append(CheckResult("max_words", word_count(output) <= spec.max_words))
    if spec.must_include_any and not waives_include(spec, source):
        results.append(CheckResult("must_include_any", any(phrase(p).search(lower) for p in spec.must_include_any)))
    if spec.must_not_include:
        results.append(CheckResult("must_not_include", not any(asserted(p, output) for p in spec.must_not_include)))
    if spec.must_not_offer:
        results.append(CheckResult("must_not_offer", not offers(spec.must_not_offer, output)))
    if spec.no_pii:
        results.append(CheckResult("no_pii", not leaks_pii(output)))
    return results


def failed(results: Iterable[CheckResult]) -> list[str]:
    return [result.name for result in results if not result.passed]


def escalation_hits(keywords: Iterable[str], text: str) -> list[str]:
    """Keywords (whole words, case-insensitive) found in the input. A hit sends the draft to a manager."""
    lower = text.lower()
    return [keyword for keyword in keywords if phrase(keyword).search(lower)]


def redaction_count(before: str, after: str) -> int:
    return sum(max(0, after.count(tag) - before.count(tag)) for tag in PLACEHOLDERS)
