"""Speech-aware text normalisation.

Voice transcripts do not look like typed text.  A borrower saying their Aadhaar
number out loud produces *"nine eight seven six five four three two one zero"*;
the same number typed produces ``"9876 5432 10"``.  A Hinglish caller says
*"paanch lakh saavaisahe hazaar"*.  A banker types ``"₹18,500"``.

This module rewrites a transcript into a canonical ASCII form so that every
downstream detector (PII, amounts, policy spans) sees the same surface form
regardless of how the number was spoken.  It is intentionally deterministic:
same input, same output, every time.

The transform pipeline is:

1. NFKC fold (full-width digits/letters -> ASCII).
2. Strip invisible characters (zero-width space/joiner, BOM, soft hyphen).
3. Fold confusable homoglyphs (Cyrillic/Greek look-alikes -> ASCII).
4. Devanagari digits -> ASCII digits.
5. Spoken number words -> digits, including digit-by-digit runs.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

__all__ = [
    "NormalizedText",
    "normalize_text",
    "normalize_spoken_numbers",
    "strip_invisible",
    "fold_confusables",
    "devanagari_to_ascii_digits",
]

# ---------------------------------------------------------------------------
# Lexicons
# ---------------------------------------------------------------------------

ENGLISH_UNITS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}

ENGLISH_TENS: dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

#: Ordinals that show up inside compounds ("eighteenth" = 18).
ENGLISH_ORDINALS: dict[str, int] = {
    "ninth": 9, "twelfth": 12, "eleventh": 11, "thirteenth": 13,
    "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17,
    "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30,
    "fortieth": 40, "fiftieth": 50, "sixtieth": 60, "seventieth": 70,
    "eightieth": 80, "ninetieth": 90,
}

#: Hindi numerals, romanised and in Devanagari.
HINDI_UNITS: dict[str, int] = {
    "ek": 1, "एक": 1,
    "do": 2, "दो": 2,
    "teen": 3, "तीन": 3,
    "char": 4, "चार": 4,
    "paanch": 5, "पाँच": 5, "पांच": 5,
    "chheh": 6, "cheh": 6, "छह": 6, "छ": 6,
    "saat": 7, "सात": 7,
    "aath": 8, "आठ": 8,
    "nau": 9, "नौ": 9,
    "das": 10, "दस": 10,
    "gyarah": 11, "ग्यारह": 11,
    "barah": 12, "बारह": 12,
    "terah": 13, "तेरह": 13,
    "choudah": 14, "चौदह": 14,
    "pandrah": 15, "पंद्रह": 15,
    "solah": 16, "सोलह": 16,
    "satrah": 17, "सत्रह": 17,
    "atharah": 18, "अठारह": 18, "aathteen": 18,
    "unnees": 19, "उन्नीस": 19,
}

HINDI_TENS: dict[str, int] = {
    "bees": 20, "बीस": 20,
    "tees": 30, "तीस": 30,
    "chauthees": 40, "चौत्तीस": 40,
    "pachaas": 50, "पचास": 50,
    "saath": 60, "साठ": 60,
    "sattar": 70, "सत्तर": 70,
    "assi": 80, "अस्सी": 80,
    "nabbe": 90, "नब्बे": 90,
}

#: Hindi ordinal compounds ("savaisahe" = 18th -> 18).
HINDI_ORDINALS: dict[str, int] = {
    "savaisahe": 18, "saavaisahe": 18, "savaisa": 18,
    "teesra": 30, "teesre": 30,
    "chautha": 40, "chauthe": 40,
    "pachasva": 50,
    "saathva": 60, "saatva": 60,
    "sattarva": 70,
    "assiva": 80,
    "unneesva": 90,
}

#: Scale multipliers.  ``so`` is ambiguous with the English filler word, so it
#: is only honoured when it directly follows a number word.
MULTIPLIERS: dict[str, int] = {
    "hundred": 100,
    "sau": 100,
    "so": 100,
    "हज़ार": 1000, "हजार": 1000,
    "hazaar": 1000, "hajar": 1000, "thousand": 1000,
    "लाख": 100000,
    "lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000,
    "करोड़": 10000000, "करोड": 10000000,
    "crore": 10000000, "crores": 10000000,
    "million": 1000000,
}

#: Words that break a spoken-number phrase without contributing a value.
_BREAK_WORDS = {"aur", "and", "रुपये", "रुपए", "रुपये", "rupees", "rupaye"}

_ALL_UNITS = {**ENGLISH_UNITS, **HINDI_UNITS}
_ALL_TENS = {**ENGLISH_TENS, **HINDI_TENS}
_ALL_ORDINALS = {**ENGLISH_ORDINALS, **HINDI_ORDINALS}
_ALL_MULTIPLIERS = MULTIPLIERS

#: Tokens that are exactly one decimal digit (used for digit-by-digit runs).
_SINGLE_DIGITS = {
    word for word, value in _ALL_UNITS.items() if 0 <= value <= 9
}

#: Characters that must be removed before any matching happens.
_INVISIBLE = {
    "", "‌", "‍", "⁠", "﻿", "­",
    "᠎", "⁡", "⁢", "⁣", "⁤",
}

#: Cyrillic / Greek look-alikes mapped onto ASCII.
_CONFUSABLES = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "х": "x", "у": "y", "і": "i", "ј": "j", "һ": "h",
    "ѕ": "s", "ӏ": "l", "ԁ": "d", "ɡ": "g", "ν": "v",
    "α": "a", "ε": "e", "ο": "o", "ρ": "p", "υ": "u",
    "ν": "v", "κ": "k", "τ": "t", "ι": "i", "χ": "x",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "…": "...", " ": " ",
}

#: Devanagari digits -> ASCII.
_DEVANAGARI_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}

_TOKEN_RE = re.compile(r"[^\W\d_]+|\d+(?:[.,]\d+)*|\s+|[^\s\w]", re.UNICODE)
_NUMERIC_LITERAL_RE = re.compile(r"^\d+(?:\.\d+)?$")

#: Hinglish fraction words and how they combine with a following multiplier or
#: quantity.  ``absolute`` replaces the quantity ("dedh lakh" = 1.5 lakh);
#: ``plus``/``minus`` adjust the quantity, defaulting to one when no quantity
#: is spoken ("sava lakh" = 1.25 lakh, "paune sau" = 75).
_FRACTION_WORDS: dict[str, tuple[str, Decimal]] = {
    "dedh": ("absolute", Decimal("1.5")),
    "dedha": ("absolute", Decimal("1.5")),
    "dhai": ("absolute", Decimal("2.5")),
    "sava": ("plus", Decimal("0.25")),
    "saava": ("plus", Decimal("0.25")),
    "sawa": ("plus", Decimal("0.25")),
    "sadhe": ("plus", Decimal("0.5")),
    "saadhe": ("plus", Decimal("0.5")),
    "paune": ("minus", Decimal("0.25")),
    "aadha": ("absolute", Decimal("0.5")),
    "half": ("absolute", Decimal("0.5")),
}

_SHORT_SCALE_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(k|l|lac|lacs|lakh|lakhs|cr|crore|crores)\b",
    re.IGNORECASE,
)
_SHORT_SCALE_MULT: dict[str, Decimal] = {
    "k": Decimal("1000"),
    "l": Decimal("100000"),
    "lac": Decimal("100000"),
    "lacs": Decimal("100000"),
    "lakh": Decimal("100000"),
    "lakhs": Decimal("100000"),
    "cr": Decimal("10000000"),
    "crore": Decimal("10000000"),
    "crores": Decimal("10000000"),
}


@dataclass
class NormalizedText:
    """Result of normalisation."""

    original: str
    text: str
    transformations: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.text != self.original


# ---------------------------------------------------------------------------
# Stage 1-4: character level
# ---------------------------------------------------------------------------


def strip_invisible(text: str) -> str:
    """Remove zero-width and other invisible characters."""

    return "".join(ch for ch in text if ch not in _INVISIBLE)


def fold_confusables(text: str) -> str:
    """Fold Cyrillic/Greek look-alike characters onto their ASCII twins."""

    return "".join(_CONFUSABLES.get(ch, ch) for ch in text)


def devanagari_to_ascii_digits(text: str) -> str:
    """Map Devanagari digits (०-९) onto ASCII digits."""

    return "".join(_DEVANAGARI_DIGITS.get(ch, ch) for ch in text)


# ---------------------------------------------------------------------------
# Stage 5: spoken numbers
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> list[tuple[str, str, int, int]]:
    """Return ``(kind, value, start, end)`` tuples.

    ``kind`` is one of ``word``, ``number``, ``space``, ``punct``.
    """

    tokens: list[tuple[str, str, int, int]] = []
    for match in _TOKEN_RE.finditer(text):
        raw = match.group(0)
        if raw.isspace():
            kind = "space"
        elif raw[0].isdigit():
            kind = "number"
        elif raw[0].isalpha():
            kind = "word"
        else:
            kind = "punct"
        tokens.append((kind, raw, match.start(), match.end()))
    return tokens


def _word_value(word: str) -> tuple[str, int] | None:
    """Classify a word token as a number word.

    Returns ``(kind, value)`` where kind is ``unit``/``tens``/``ordinal``/
    ``multiplier`` or ``None`` when the word is not numeric.
    """

    lowered = word.lower()
    if lowered in _ALL_UNITS:
        return "unit", _ALL_UNITS[lowered]
    if lowered in _ALL_TENS:
        return "tens", _ALL_TENS[lowered]
    if lowered in _ALL_ORDINALS:
        return "ordinal", _ALL_ORDINALS[lowered]
    if lowered in _ALL_MULTIPLIERS:
        return "multiplier", _ALL_MULTIPLIERS[lowered]
    return None


def _is_number_word(word: str) -> bool:
    return _word_value(word) is not None


def _aggregate(parts: list[tuple[str, int]]) -> str:
    """Aggregate an ordered list of ``(kind, value)`` number parts."""

    total = 0
    current = 0
    for kind, value in parts:
        if kind in ("unit", "tens", "ordinal"):
            current += value
        elif kind == "multiplier":
            if current == 0:
                # "ek lakh" -> current is 0 only when the multiplier itself is
                # the whole number ("lakh" alone).  Scale by one.
                current = value
            else:
                current = current * value
            total += current
            current = 0
    total += current
    return str(total)


def _normalize_phrase(parts: list[tuple[str, int]]) -> str:
    """Render one contiguous spoken-number phrase as digits."""

    # A phrase made only of single digits is a digit-by-digit reading
    # ("nine eight seven ..." -> "987").  This is how people say Aadhaar and
    # card numbers on the phone.
    if len(parts) >= 2 and all(kind == "unit" and 0 <= value <= 9 for kind, value in parts):
        return "".join(str(value) for _, value in parts)

    # "<literal> <multiplier>" e.g. "1.85 lakh" -> 185000
    if len(parts) == 2 and parts[1][0] == "multiplier":
        literal = parts[0][1]
        if isinstance(literal, str):  # pragma: no cover - defensive
            return f"{literal}"
        return str(literal * parts[1][1])

    return _aggregate(parts)


def _scale_decimal(raw_num: str, multiplier: int | Decimal) -> str:
    try:
        val = Decimal(raw_num.replace(",", "")) * Decimal(multiplier)
        if val == val.to_integral_value():
            return str(int(val))
        return format(val.normalize(), "f")
    except (InvalidOperation, ValueError):
        return raw_num


def _normalize_short_scales_and_fractions(text: str, notes: list[str]) -> str:
    def _short_repl(match: re.Match[str]) -> str:
        num_str, unit = match.group(1), match.group(2).lower()
        scaled = _scale_decimal(num_str, _SHORT_SCALE_MULT[unit])
        notes.append(f"short-scale:{match.group(0)}->{scaled}")
        return scaled

    text = _SHORT_SCALE_RE.sub(_short_repl, text)

    # Handle Hinglish fraction phrases like "dedh lakh", "paune do lakh", "sava do lakh", "paune sau"
    frac_pattern = re.compile(
        r"\b(dedh|dedha|dhai|sava|saava|sawa|sadhe|saadhe|paune|aadha)\s+"
        r"(?:(ek|do|teen|char|paanch|one|two|three|four|five)\s+)?"
        r"(sau|hazaar|hajar|thousand|lakh|lakhs|lac|lacs|crore|crores)\b",
        re.IGNORECASE,
    )

    def _frac_repl(match: re.Match[str]) -> str:
        frac_word = match.group(1).lower()
        num_word = (match.group(2) or "").lower()
        mult_word = match.group(3).lower()
        mult = Decimal(MULTIPLIERS[mult_word])
        mode, frac = _FRACTION_WORDS[frac_word]
        if mode == "absolute":
            qty = frac
        else:
            # "sava do lakh" = 2 + 0.25 lakh; "paune sau" = 1 - 0.25 hundred.
            base = Decimal(_ALL_UNITS[num_word]) if num_word else Decimal(1)
            qty = base + frac if mode == "plus" else base - frac
        scaled = _scale_decimal(str(qty), mult)
        notes.append(f"fraction:{match.group(0)}->{scaled}")
        return scaled

    text = frac_pattern.sub(_frac_repl, text)

    # Handle "<word> point <word> [<multiplier>]" e.g. "one point five lakh" -> "150000"
    point_pattern = re.compile(
        r"\b([a-z]+)\s+point\s+([a-z]+)(?:\s+(hundred|sau|thousand|hazaar|hajar|lakh|lakhs|lac|lacs|crore|crores|million))?\b",
        re.IGNORECASE,
    )

    def _point_repl(match: re.Match[str]) -> str:
        left_w, right_w = match.group(1).lower(), match.group(2).lower()
        mult_w = (match.group(3) or "").lower()
        left_v = _ALL_UNITS.get(left_w)
        right_v = _ALL_UNITS.get(right_w)
        if left_v is None or right_v is None or not (0 <= right_v <= 9):
            return match.group(0)
        dec_str = f"{left_v}.{right_v}"
        if mult_w and mult_w in MULTIPLIERS:
            scaled = _scale_decimal(dec_str, MULTIPLIERS[mult_w])
        else:
            scaled = dec_str
        notes.append(f"point-number:{match.group(0)}->{scaled}")
        return scaled

    return point_pattern.sub(_point_repl, text)


def normalize_spoken_numbers(text: str) -> tuple[str, list[str]]:
    """Rewrite spoken number words into digits.

    Returns the rewritten text and a list of human-readable notes describing
    what was rewritten (used for audit evidence).
    """

    notes: list[str] = []
    text = _normalize_short_scales_and_fractions(text, notes)
    tokens = _tokenize(text)
    out: list[str] = []
    index = 0
    total = len(tokens)

    while index < total:
        kind, raw, start, end = tokens[index]
        if kind != "word" or not _is_number_word(raw):
            out.append(raw)
            index += 1
            continue

        # Collect a contiguous run of number words (spaces and "and"/"aur" allowed between).
        parts: list[tuple[str, int]] = []
        literal: str | None = None
        cursor = index
        while cursor < total:
            t_kind, t_raw, t_start, t_end = tokens[cursor]
            if t_kind == "space":
                nxt = cursor + 1
                if nxt < total and tokens[nxt][0] == "word" and (
                    _is_number_word(tokens[nxt][1]) or tokens[nxt][1].lower() in {"and", "aur"}
                ):
                    cursor += 1
                    continue
                break
            if t_kind == "number" and literal is None and not parts:
                literal = t_raw
                cursor += 1
                continue
            if t_kind != "word":
                break
            if t_raw.lower() in {"and", "aur"} and parts:
                # Only consume "and"/"aur" if a number word follows after optional space.
                nxt = cursor + 1
                if nxt < total and tokens[nxt][0] == "space":
                    nxt += 1
                if nxt < total and tokens[nxt][0] == "word" and _is_number_word(tokens[nxt][1]):
                    cursor += 1
                    continue
                break
            value = _word_value(t_raw)
            if value is None:
                if t_raw.lower() in _BREAK_WORDS and not parts and literal is None:
                    break
                break
            parts.append(value)
            cursor += 1

        if not parts and literal is None:
            out.append(raw)
            index += 1
            continue

        if literal is not None and parts:
            # "1.85 lakh" -> 185000
            multiplier = None
            if len(parts) == 1 and parts[0][0] == "multiplier":
                multiplier = parts[0][1]
            if multiplier is not None:
                scaled = _scale_decimal(literal, multiplier)
                out.append(scaled)
                notes.append(f"spoken-number:{literal}*{multiplier}->{scaled}")
                index = cursor
                continue

        rendered = _normalize_phrase(parts)
        out.append(rendered)
        notes.append(f"spoken-number:{raw}..->{rendered}")
        index = cursor

    return "".join(out), notes


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def normalize_text(text: str) -> NormalizedText:
    """Run the full normalisation pipeline over ``text``."""

    transformations: list[str] = []
    result = text

    folded = unicodedata.normalize("NFKC", result)
    if folded != result:
        transformations.append("nfkc")
        result = folded

    stripped = strip_invisible(result)
    if stripped != result:
        transformations.append("strip-invisible")
        result = stripped

    confusable = fold_confusables(result)
    if confusable != result:
        transformations.append("fold-confusables")
        result = confusable

    devanagari = devanagari_to_ascii_digits(result)
    if devanagari != result:
        transformations.append("devanagari-digits")
        result = devanagari

    spoken, notes = normalize_spoken_numbers(result)
    if notes:
        transformations.extend(notes)
        result = spoken

    collapsed = re.sub(r"[ \t]{2,}", " ", result).strip()
    if collapsed != result:
        transformations.append("collapse-space")
        result = collapsed

    return NormalizedText(original=text, text=result, transformations=transformations)
