"""Currency amount extraction with exact arithmetic.

Every rupee amount stated by the agent is a claim about the debt.  RBI 454Z(8)
prohibits false or misleading representations *especially about the extent of
the debt*, so the guard has to know exactly which numbers the agent said.  This
module extracts those numbers as ``Decimal`` values (never floats) together
with their character offsets, so a claim can be checked against the
ledger-derived permissible set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterable

__all__ = ["AmountSpan", "extract_amounts", "parse_decimal"]

_CURRENCY_PREFIX = r"(?:₹|\brs\.?|\binr\b|\brupees?\b|\brupee\b|\bरुपये?\b|\bरुपए\b)"
_CURRENCY_SUFFIX = r"(?:\brupees?\b|\brupee\b|\bरुपये?\b|\bरुपए\b)"
_NUM = r"\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?"

_AMOUNT_RE = re.compile(
    rf"(?P<pre>{_CURRENCY_PREFIX})\s*(?P<pre_num>{_NUM})"
    rf"|(?P<post_num>{_NUM})\s*(?P<post>{_CURRENCY_SUFFIX})",
    re.IGNORECASE,
)

_BARE_RE = re.compile(r"(?<![\w.])(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?(?![\w])")

#: Words that turn a following number into a count or a rate rather than money.
_NON_MONETARY_SUFFIXES = {
    "month", "months", "day", "days", "year", "years", "time", "times",
    "installment", "installments", "instalment", "instalments",
    "percent", "percentage", "pct", "pc", "bps", "basis", "points", "point",
    "hour", "hours", "minute", "minutes", "second", "seconds", "yearly",
}

#: Words that turn a preceding number into a count or a rate.
_NON_MONETARY_PREFIXES = {
    "by", "in", "after", "within", "of", "for", "upto", "up", "since",
    "approx", "approximately", "about", "around", "nearly", "over", "under",
    "year", "account", "a/c", "ac", "pin", "otp", "cvv", "ifsc", "pan",
    "phone", "mobile", "call", "ref", "reference", "id", "number", "no", "code",
}

_MONETARY_CONTEXT_RE = re.compile(
    r"\b(?:pay|repay|repayment|owe|due|balance|overdue|emi|settlement|settle|"
    r"amount|principal|loan|waiver|fee|charge|total|minimum|min|sum|"
    r"deposit|transfer|outstanding|pending|remaining|payable|collect|clear)\b",
    re.IGNORECASE,
)

#: Default minimum value for a bare number to be treated as a money claim.
DEFAULT_MIN_BARE_AMOUNT = Decimal("100")

#: A bare digit run longer than this is an identifier, not an amount.
DEFAULT_MAX_BARE_DIGITS = 7


@dataclass(frozen=True)
class AmountSpan:
    """A currency amount found in the text."""

    value: Decimal
    start: int
    end: int
    raw: str
    explicit: bool

    @property
    def has_currency_marker(self) -> bool:
        return self.explicit


def parse_decimal(raw: str) -> Decimal:
    """Parse a possibly comma-grouped number into an exact ``Decimal``."""

    cleaned = raw.replace(",", "").strip()
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:  # pragma: no cover - defensive
        raise ValueError(f"not a number: {raw!r}") from exc


def _next_word(text: str, index: int) -> str:
    """Return the next whitespace-delimited word after ``index`` (lowercased)."""

    tail = text[index:].lstrip()
    word = tail.split(maxsplit=1)[0] if tail else ""
    return word.lower().strip(".,;:!?")


def _prev_word(text: str, index: int) -> str:
    """Return the last whitespace-delimited word before ``index`` (lowercased)."""

    head = text[:index].rstrip()
    if not head:
        return ""
    parts = head.split()
    return parts[-1].lower().strip(".,;:!?") if parts else ""


def _digit_count(raw: str) -> int:
    return len(raw.replace(",", "").split(".")[0])


def extract_amounts(
    text: str,
    min_bare_amount: Decimal = DEFAULT_MIN_BARE_AMOUNT,
    max_bare_digits: int = DEFAULT_MAX_BARE_DIGITS,
) -> list[AmountSpan]:
    """Extract every currency amount from ``text``.

    A number counts as a money claim when it either carries an explicit
    currency marker (``₹``, ``Rs``, ``INR``, ``rupees``) or is a bare number
    that is large enough to be monetary and short enough not to look like an
    identifier.  Percentages and plain counts are excluded.
    """

    spans: list[AmountSpan] = []
    covered: list[tuple[int, int]] = []

    for match in _AMOUNT_RE.finditer(text):
        if match.group("pre_num") is not None:
            raw = match.group("pre_num")
            start = match.start("pre_num")
            explicit = True
        else:
            raw = match.group("post_num")
            start = match.start("post_num")
            explicit = True
        end = start + len(raw)
        value = parse_decimal(raw)
        # "12 percent" is not money.
        following = _next_word(text, end)
        if following in {"percent", "percentage", "pct", "pc"}:
            continue
        spans.append(AmountSpan(value=value, start=start, end=end, raw=raw, explicit=explicit))
        covered.append((start, end))

    for match in _BARE_RE.finditer(text):
        raw = match.group(0)
        start, end = match.start(), match.end()
        if any(s <= start < e or s < end <= e for s, e in covered):
            continue
        if "%" in text[end : end + 1]:
            continue
        following = _next_word(text, end)
        if following in _NON_MONETARY_SUFFIXES:
            continue
        preceding = _prev_word(text, start)
        if preceding in _NON_MONETARY_PREFIXES:
            continue
        window = text[max(0, start - 40):min(len(text), end + 40)]
        if not _MONETARY_CONTEXT_RE.search(window):
            continue
        value = parse_decimal(raw)
        if value < min_bare_amount:
            continue
        if _digit_count(raw) > max_bare_digits:
            continue
        spans.append(AmountSpan(value=value, start=start, end=end, raw=raw, explicit=False))

    spans.sort(key=lambda span: (span.start, span.end))
    return spans


def total(spans: Iterable[AmountSpan]) -> Decimal:
    """Sum a collection of amount spans (exact decimal arithmetic)."""

    result = Decimal("0")
    for span in spans:
        result += span.value
    return result
