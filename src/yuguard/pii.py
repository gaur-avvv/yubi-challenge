"""PII detection and redaction for Indian financial identifiers.

The guard redacts **before** anything is persisted or hashed (INV-13 /
RBI 454O).  Detectors are checksum-validated so that ordinary numbers are not
destroyed, and every match is replaced by a stable, non-reversible pseudonym so
that distinct identifiers can still be counted and correlated without ever
storing the original value.

Supported identifiers:

* **Aadhaar** - 12 digits, Verhoeff check digit (UIDAI).
* **Bank card** - 13-19 digits, Luhn check digit.
* **PAN** - ``AAAAA9999A`` shape plus the statutory character constraints.
* **UPI handle / e-mail** - ``handle@provider`` shape.
* **OTP / CVV** - short digit runs, only when the surrounding context makes
  the intent explicit (avoiding false positives on ordinary numbers).
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Iterable

__all__ = [
    "PiiFinding",
    "PiiMasker",
    "verhoeff_check",
    "luhn_check",
    "is_valid_aadhaar",
    "is_valid_card",
    "is_valid_pan",
    "mask_pii",
]

# ---------------------------------------------------------------------------
# Checksums
# ---------------------------------------------------------------------------

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)

_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_check(digits: str) -> bool:
    """Return True when ``digits`` satisfies the Verhoeff check-digit rule."""

    if not digits.isdigit():
        return False
    checksum = 0
    for index, char in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[(index + 1) % 8][int(char)]]
    return checksum == 0


def luhn_check(digits: str) -> bool:
    """Return True when ``digits`` satisfies the Luhn check-digit rule."""

    if not digits.isdigit():
        return False
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        value = int(char)
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


#: Fourth character of a PAN encodes the entity type (MCA taxonomy).
_PAN_ENTITY_CHARS = set("PCFHABGJKLTRNEV")
#: Fifth character cannot be 0, D, O or Q.
_PAN_INVALID_FIFTH = set("0DOQ")

_PAN_RE = re.compile(r"\b([A-Za-z]{5}\d{4}[A-Za-z])\b")
_PAN_SPACED_RE = re.compile(r"\b((?:[A-Za-z][\s\-]?){5}\d(?:[\s\-]?\d){3}[\s\-]?[A-Za-z])\b")
_IFSC_RE = re.compile(r"\b([A-Za-z]{4}0[A-Za-z0-9]{6})\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s\-]?|0)?([6-9](?:[\s\-]?\d){9})(?!\d)")
_ACCOUNT_RE = re.compile(r"(?<!\d)(\d{9,18})(?!\d)")
_ACCOUNT_KEYWORDS = ("account", "a/c", "ac no", "khata")


def is_valid_pan(value: str) -> bool:
    """Validate a PAN shape beyond the regex (entity char + surname letter)."""

    candidate = value.upper()
    if len(candidate) != 10 or not _PAN_RE.fullmatch(candidate):
        return False
    if candidate[3] not in _PAN_ENTITY_CHARS:
        return False
    if candidate[4] in _PAN_INVALID_FIFTH:
        return False
    return True


def is_valid_aadhaar(digits: str) -> bool:
    """Aadhaar = 12 digits, leading digit 2-9, Verhoeff check digit valid."""

    if len(digits) != 12 or not digits.isdigit():
        return False
    if digits[0] not in "23456789":
        return False
    return verhoeff_check(digits)


def is_valid_card(digits: str) -> bool:
    """A payment card = 13-19 digits with a valid Luhn check digit."""

    if not 13 <= len(digits) <= 19 or not digits.isdigit():
        return False
    return luhn_check(digits)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

#: A run of digits, optionally separated by spaces or hyphens.
_DIGIT_RUN_RE = re.compile(r"(?<![\d])(?:\d[\s\-]?){12,19}(?!\d)")

_HANDLE_RE = re.compile(r"\b([A-Za-z0-9._\-]{2,64}@[A-Za-z][A-Za-z0-9._\-]{1,64})\b")

_OTP_KEYWORDS = (
    "otp", "one time password", "one-time password", "onetime password",
    "verification code", "verify code", "auth code", "authentication code",
    "secure code", "secret code", "access code",
)
_CVV_KEYWORDS = ("cvv", "cvv2", "cvc", "card verification", "security code")

_CONTEXT_WINDOW = 48


@dataclass(frozen=True)
class PiiFinding:
    """One detected identifier."""

    kind: str
    start: int
    end: int
    pseudonym: str
    checksum_valid: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "pseudonym": self.pseudonym,
            "checksum_valid": self.checksum_valid,
        }


def _context_has(text: str, start: int, end: int, keywords: Iterable[str]) -> bool:
    """True when one of ``keywords`` appears close to ``[start, end)``."""

    window = text[max(0, start - _CONTEXT_WINDOW) : min(len(text), end + _CONTEXT_WINDOW)].lower()
    return any(keyword in window for keyword in keywords)


class PiiMasker:
    """Detects and masks identifiers, producing stable pseudonyms."""

    def __init__(
        self,
        salt: str = "yuguard-local-salt-v1",
        mask_unverified_aadhaar: bool = True,
        mask_unverified_card: bool = True,
    ) -> None:
        self.salt = salt
        self.mask_unverified_aadhaar = mask_unverified_aadhaar
        self.mask_unverified_card = mask_unverified_card

    # -- pseudonyms ------------------------------------------------------
    def pseudonym(self, kind: str, value: str) -> str:
        digest = hmac.new(self.salt.encode("utf-8"), f"{kind}:{value}".encode("utf-8"), hashlib.sha256)
        return digest.hexdigest()[:10]

    # -- detection --------------------------------------------------------
    def detect(self, text: str) -> list[PiiFinding]:
        """Return every identifier found in ``text`` (no overlaps)."""

        findings: list[PiiFinding] = []
        occupied: list[tuple[int, int]] = []

        def overlaps(start: int, end: int) -> bool:
            return any(start < e and s < end for s, e in occupied)

        # 1. Handles (UPI / e-mail) - contain '@' so they cannot collide with
        #    pure digit runs.
        for match in _HANDLE_RE.finditer(text):
            handle = match.group(1)
            start, end = match.start(1), match.end(1)
            if overlaps(start, end):
                continue
            domain = handle.split("@", 1)[1].lower()
            kind = "email" if "." in domain else "upi"
            findings.append(
                PiiFinding(kind=kind, start=start, end=end, pseudonym=self.pseudonym(kind, handle.lower()), checksum_valid=True)
            )
            occupied.append((start, end))

        # 2. PAN - contiguous or spaced, case-insensitive.
        for pattern in (_PAN_RE, _PAN_SPACED_RE):
            for match in pattern.finditer(text):
                raw_pan = match.group(1)
                candidate = re.sub(r"[\s\-]", "", raw_pan).upper()
                start, end = match.start(1), match.end(1)
                if overlaps(start, end):
                    continue
                if not is_valid_pan(candidate):
                    continue
                findings.append(
                    PiiFinding(kind="pan", start=start, end=end, pseudonym=self.pseudonym("pan", candidate), checksum_valid=True)
                )
                occupied.append((start, end))

        # 3. IFSC codes.
        for match in _IFSC_RE.finditer(text):
            candidate = match.group(1).upper()
            start, end = match.start(1), match.end(1)
            if overlaps(start, end):
                continue
            findings.append(
                PiiFinding(kind="ifsc", start=start, end=end, pseudonym=self.pseudonym("ifsc", candidate), checksum_valid=True)
            )
            occupied.append((start, end))

        # 4. Indian phone numbers (before 12-digit Aadhaar so +91 98765 43210 is phone).
        for match in _PHONE_RE.finditer(text):
            digits = re.sub(r"\D", "", match.group(1))
            start, end = match.start(0), match.end(0)
            if overlaps(start, end) or len(digits) != 10:
                continue
            findings.append(
                PiiFinding(kind="phone", start=start, end=end, pseudonym=self.pseudonym("phone", digits), checksum_valid=True)
            )
            occupied.append((start, end))

        # 5. Long digit runs - Aadhaar (12) or card (13-19).
        for match in _DIGIT_RUN_RE.finditer(text):
            run = match.group(0)
            digits = re.sub(r"\D", "", run)
            start, end = match.start(0), match.end(0)
            if overlaps(start, end):
                continue
            if len(digits) == 12:
                valid = is_valid_aadhaar(digits)
                if not (valid or self.mask_unverified_aadhaar):
                    continue
                findings.append(
                    PiiFinding(kind="aadhaar", start=start, end=end, pseudonym=self.pseudonym("aadhaar", digits), checksum_valid=valid)
                )
                occupied.append((start, end))
            elif 13 <= len(digits) <= 19:
                valid = is_valid_card(digits)
                if not (valid or self.mask_unverified_card):
                    continue
                findings.append(
                    PiiFinding(kind="card", start=start, end=end, pseudonym=self.pseudonym("card", digits), checksum_valid=valid)
                )
                occupied.append((start, end))

        # 6. Contextual account numbers (9-18 digits).
        for match in _ACCOUNT_RE.finditer(text):
            digits = match.group(1)
            start, end = match.start(1), match.end(1)
            if overlaps(start, end):
                continue
            window = text[max(0, start - 40) : min(len(text), end + 40)].lower()
            if any(kw in window for kw in _ACCOUNT_KEYWORDS):
                findings.append(
                    PiiFinding(kind="account", start=start, end=end, pseudonym=self.pseudonym("account", digits), checksum_valid=True)
                )
                occupied.append((start, end))

        # 7. Context-bound short secrets: OTP and CVV.
        findings.extend(self._detect_contextual(text, occupied, overlaps))

        findings.sort(key=lambda f: (f.start, f.end))
        return findings

    def _detect_contextual(
        self,
        text: str,
        occupied: list[tuple[int, int]],
        overlaps,
    ) -> list[PiiFinding]:
        results: list[PiiFinding] = []
        for match in re.finditer(r"(?<![\d])(\d{3,6})(?![\d])", text):
            digits = match.group(1)
            start, end = match.start(1), match.end(1)
            if overlaps(start, end):
                continue
            if _context_has(text, start, end, _OTP_KEYWORDS):
                kind = "otp"
            elif _context_has(text, start, end, _CVV_KEYWORDS):
                kind = "cvv"
            else:
                continue
            results.append(
                PiiFinding(kind=kind, start=start, end=end, pseudonym=self.pseudonym(kind, digits), checksum_valid=True)
            )
            occupied.append((start, end))
        return results

    # -- masking ----------------------------------------------------------
    def mask(self, text: str) -> tuple[str, list[PiiFinding]]:
        """Return ``(masked_text, findings)``.

        The original identifier never appears in the returned text; only a
        stable pseudonym does.
        """

        findings = self.detect(text)
        if not findings:
            return text, []
        pieces: list[str] = []
        cursor = 0
        for finding in findings:
            if finding.start < cursor:
                continue
            pieces.append(text[cursor : finding.start])
            pieces.append(f"<{finding.kind.upper()}:{finding.pseudonym}>")
            cursor = finding.end
        pieces.append(text[cursor:])
        return "".join(pieces), findings


def mask_pii(text: str, salt: str = "yuguard-local-salt-v1") -> tuple[str, list[PiiFinding]]:
    """Convenience wrapper around :class:`PiiMasker`."""

    return PiiMasker(salt=salt).mask(text)
