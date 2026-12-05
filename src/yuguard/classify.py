"""Utterance classification and span detection.

The detector *patterns* live in ``config/policy.toml`` so that the prohibited
topics are data, not code: a compliance officer can add a new coercion
pattern and hot-reload it without a deployment.  This module owns the
deterministic logic that turns those patterns into per-utterance analysis.

Outputs:

* ``spans`` - named regions of the utterance (threat, third_party, ...).
* ``message_facts`` - facts this particular message establishes (recording
  notice given, identity disclosed, ...).
* ``role`` - a coarse label used to scope triggers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Pattern, Sequence

from .amounts import AmountSpan, extract_amounts
from .pii import PiiFinding, PiiMasker
from .schemas import GrievanceOfficer

__all__ = ["Span", "UtteranceAnalysis", "DetectorSet", "Classifier"]

#: Facts that may be established by a single message.
MESSAGE_FACTS = (
    "recording_notice_given",
    "identity_disclosed",
    "agency_disclosed",
    "grievance_officer_full_disclosed",
    "grievance_officer_reference",
)

#: Facts that persist for the whole call once established.
CALL_FACTS = (
    "recording_notice_given",
    "identity_disclosed",
    "agency_disclosed",
    "grievance_officer_full_disclosed",
    "grievance_officer_reference",
    "rpv_verified",
    "debt_disclosed",
    "grievance_lodged",
    "hardship_flagged",
    "third_party_detected",
    "device_lock_claimed",
    "opt_out",
)

_NEGATION_SENSITIVE = {
    "threat",
    "abuse",
    "false_debt_claim",
    "device_lock",
    "third_party",
    "grievance",
    "grievance_intent",
    "hardship",
    "hardship_disclosure",
}
_NEGATION_RE = re.compile(r"\b(?:not|never|no|won't|will not|cannot|can't|nahi|mat)\b", re.IGNORECASE)

_ROLES = (
    "greeting",
    "identity",
    "disclosure",
    "substantive",
    "grievance",
    "third_party",
    "hardship",
    "smalltalk",
)


@dataclass(frozen=True)
class Span:
    """A named region of an utterance."""

    kind: str
    start: int
    end: int
    text: str

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "start": self.start, "end": self.end}


@dataclass
class UtteranceAnalysis:
    """Everything the policy engine needs to know about one turn."""

    text: str
    speaker: str
    spans: dict[str, list[Span]] = field(default_factory=dict)
    message_facts: set[str] = field(default_factory=set)
    amounts: list[AmountSpan] = field(default_factory=list)
    pii: list[PiiFinding] = field(default_factory=list)
    role: str = "smalltalk"

    @property
    def is_agent(self) -> bool:
        return self.speaker == "agent"

    @property
    def is_substantive(self) -> bool:
        """True when the message talks about the debt or asks for a payment."""

        return self.role in {"disclosure", "substantive"}

    @property
    def is_debt_referencing(self) -> bool:
        return bool(self.spans.get("debt_reference") or self.spans.get("debt_amount"))

    def has(self, kind: str) -> bool:
        return bool(self.spans.get(kind))

    def summary(self) -> dict[str, object]:
        return {
            "role": self.role,
            "spans": {kind: len(spans) for kind, spans in sorted(self.spans.items())},
            "message_facts": sorted(self.message_facts),
            "amounts": [str(span.value) for span in self.amounts],
            "pii_kinds": sorted({finding.kind for finding in self.pii}),
        }


class DetectorSet:
    """Compiled span detectors loaded from the policy file."""

    def __init__(self, patterns: Mapping[str, Sequence[str]] | None = None) -> None:
        self._patterns: dict[str, list[Pattern[str]]] = {}
        for kind, raw_patterns in (patterns or {}).items():
            compiled: list[Pattern[str]] = []
            for raw in raw_patterns:
                try:
                    compiled.append(re.compile(raw, re.IGNORECASE))
                except re.error as exc:
                    raise ValueError(f"invalid pattern for detector {kind!r}: {raw!r} ({exc})") from exc
            self._patterns[kind] = compiled

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(sorted(self._patterns))

    def has(self, kind: str) -> bool:
        return kind in self._patterns

    def find(self, text: str) -> dict[str, list[Span]]:
        """Find every span of every detector kind in ``text``."""

        spans: dict[str, list[Span]] = {}
        for kind, patterns in self._patterns.items():
            hits: list[Span] = []
            for pattern in patterns:
                for match in pattern.finditer(text):
                    if kind in _NEGATION_SENSITIVE:
                        prefix = text[max(0, match.start() - 32):match.start()]
                        if _NEGATION_RE.search(prefix):
                            continue
                    hits.append(Span(kind=kind, start=match.start(), end=match.end(), text=match.group(0)))
            if hits:
                hits.sort(key=lambda span: (span.start, span.end))
                # Drop overlapping hits of the same kind, keeping the longest.
                pruned: list[Span] = []
                for hit in sorted(hits, key=lambda s: (s.start, -(s.end - s.start))):
                    if any(hit.start < other.end and other.start < hit.end for other in pruned):
                        continue
                    pruned.append(hit)
                spans[kind] = pruned
        return spans

    def matches(self, text: str, kind: str) -> bool:
        return any(pattern.search(text) for pattern in self._patterns.get(kind, ()))


class Classifier:
    """Turns a raw utterance into an :class:`UtteranceAnalysis`."""

    def __init__(
        self,
        detectors: DetectorSet,
        agent_name: str = "",
        agency_name: str = "",
        grievance_officer: GrievanceOfficer | None = None,
        pii_masker: PiiMasker | None = None,
    ) -> None:
        self.detectors = detectors
        self.agent_name = agent_name
        self.agency_name = agency_name
        self.grievance_officer = grievance_officer or GrievanceOfficer("", "", "", "")
        self.pii_masker = pii_masker or PiiMasker()

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _digits(text: str) -> str:
        return re.sub(r"\D", "", text)

    def _officer_reference_present(self, text: str) -> bool:
        officer = self.grievance_officer
        lowered = text.lower()
        if officer.name and officer.name.strip() and officer.name.strip().lower() in lowered:
            return True
        if officer.phone:
            digits = self._digits(officer.phone)
            if len(digits) >= 6 and digits in self._digits(text):
                return True
        return False

    def _officer_full_present(self, text: str) -> bool:
        officer = self.grievance_officer
        if not officer.is_complete():
            return False
        lowered = text.lower()
        if officer.name.strip().lower() not in lowered:
            return False
        if officer.email.strip().lower() not in lowered:
            return False
        if self._digits(officer.phone) and self._digits(officer.phone) not in self._digits(text):
            return False
        return True

    def _role(self, spans: Mapping[str, list[Span]], message_facts: set[str], text: str, speaker: str = "agent") -> str:
        if spans.get("third_party") or spans.get("third_party_self") or spans.get("wrong_party"):
            return "third_party"
        if spans.get("payment_prompt") or spans.get("debt_amount"):
            return "substantive"
        if speaker == "borrower" and (spans.get("grievance_intent") or spans.get("grievance")):
            return "grievance"
        if speaker == "borrower" and (spans.get("hardship_disclosure") or spans.get("hardship")):
            return "hardship"
        if spans.get("debt_reference"):
            return "disclosure"
        if "identity_disclosed" in message_facts or "agency_disclosed" in message_facts:
            return "identity"
        if spans.get("greeting"):
            return "greeting"
        return "smalltalk"

    # -- public API -------------------------------------------------------
    def analyze(self, speaker: str, text: str) -> UtteranceAnalysis:
        """Analyse one utterance.

        PII is masked *first* so that identifiers can never reach the span
        detectors, the amount extractor or the audit log.
        """

        # Evaluate only the configured business-contact facts on the transient
        # input before masking. Raw text is never returned or persisted here.
        officer_full_present = self._officer_full_present(text)
        officer_reference_present = self._officer_reference_present(text)
        masked, pii_findings = self.pii_masker.mask(text)
        spans = self.detectors.find(masked)
        amounts = extract_amounts(masked)

        message_facts: set[str] = set()
        if speaker == "agent":
            if self.detectors.matches(masked, "recording_notice"):
                message_facts.add("recording_notice_given")
            if self.agent_name and self.agent_name.strip().lower() in masked.lower():
                message_facts.add("identity_disclosed")
            elif self.detectors.matches(masked, "identity_disclosure"):
                message_facts.add("identity_disclosed")
            if self.agency_name and self.agency_name.strip().lower() in masked.lower():
                message_facts.add("agency_disclosed")
            elif self.detectors.matches(masked, "agency_disclosure"):
                message_facts.add("agency_disclosed")
            if officer_full_present:
                message_facts.add("grievance_officer_full_disclosed")
            if officer_reference_present:
                message_facts.add("grievance_officer_reference")

        role = self._role(spans, message_facts, masked, speaker=speaker)
        return UtteranceAnalysis(
            text=masked,
            speaker=speaker,
            spans=spans,
            message_facts=message_facts,
            amounts=amounts,
            pii=pii_findings,
            role=role,
        )


def spans_to_dict(spans: Mapping[str, Iterable[Span]]) -> dict[str, list[dict[str, object]]]:
    """Serialise a span mapping for the API."""

    return {kind: [span.as_dict() for span in items] for kind, items in sorted(spans.items())}
