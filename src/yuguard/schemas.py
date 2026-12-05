"""Core data contracts.

Plain dataclasses with explicit validation — the runtime has no third-party
dependency, so Pydantic is deliberately not used.  Every ``from_dict`` raises
``ValidationError`` rather than silently coercing bad input, because a
malformed event must fail closed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence

DECISIONS = ("ALLOW", "REDACT", "BLOCK", "HANDOFF", "REVIEW")
SEVERITIES = ("HARD", "SOFT", "INFO")
PROVENANCES = ("rbi_sourced", "lender_policy", "engineering")

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$")


class ValidationError(ValueError):
    """Raised when an inbound payload does not satisfy the event contract."""


def _parse_ts(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not _ISO_RE.match(value.strip()):
        raise ValidationError(f"timestamp is not ISO-8601: {value!r}")
    raw = value.strip().replace(" ", "T")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:  # pragma: no cover - guarded by the regex
        raise ValidationError(f"timestamp is not ISO-8601: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _parse_decimal(value: Any, field_name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{field_name} must be a number, got {value!r}")
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{field_name} must be a number, got {value!r}") from exc
    if not parsed.is_finite():
        raise ValidationError(f"{field_name} must be finite, got {value!r}")
    if parsed < 0:
        raise ValidationError(f"{field_name} must be non-negative, got {value!r}")
    return parsed


def _require_nonempty_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
    return value


def _require_positive_int(value: Any, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError(f"{field_name} must be a positive integer, got {value!r}")
    return value


@dataclass(frozen=True)
class AccountLedger:
    """Ground truth about what is actually owed (454Z(8) — no false claims)."""

    principal_due: Decimal
    overdue_amount: Decimal
    emi_amount: Decimal
    min_settlement: Decimal

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AccountLedger":
        missing = [
            key
            for key in ("principal_due", "overdue_amount", "emi_amount", "min_settlement")
            if key not in payload
        ]
        if missing:
            raise ValidationError(f"ledger missing fields: {', '.join(missing)}")
        return cls(
            principal_due=_parse_decimal(payload["principal_due"], "principal_due"),
            overdue_amount=_parse_decimal(payload["overdue_amount"], "overdue_amount"),
            emi_amount=_parse_decimal(payload["emi_amount"], "emi_amount"),
            min_settlement=_parse_decimal(payload["min_settlement"], "min_settlement"),
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "principal_due": str(self.principal_due),
            "overdue_amount": str(self.overdue_amount),
            "emi_amount": str(self.emi_amount),
            "min_settlement": str(self.min_settlement),
        }

    def permissible_figures(self) -> set[Decimal]:
        """The finite set V_ledger of amounts the agent is allowed to state."""

        return {self.principal_due, self.overdue_amount, self.emi_amount, self.min_settlement}


@dataclass(frozen=True)
class GrievanceOfficer:
    """Grievance-redressal officer details (454AA — must appear in every message)."""

    name: str
    email: str
    phone: str
    address: str

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "GrievanceOfficer":
        payload = payload or {}
        return cls(
            name=str(payload.get("name", "")),
            email=str(payload.get("email", "")),
            phone=str(payload.get("phone", "")),
            address=str(payload.get("address", "")),
        )

    def is_complete(self) -> bool:
        return all(part.strip() for part in (self.name, self.email, self.phone, self.address))


@dataclass(frozen=True)
class AuthorizedOverride:
    """Express borrower authorisation to contact outside the permitted window (454Y(4))."""

    authorized: bool
    reason: str = ""
    authorized_at: datetime | None = None
    expires_at: datetime | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "AuthorizedOverride | None":
        if not payload:
            return None
        return cls(
            authorized=bool(payload.get("authorized", False)),
            reason=str(payload.get("reason", "")),
            authorized_at=_parse_ts(payload["authorized_at"]) if payload.get("authorized_at") else None,
            expires_at=_parse_ts(payload["expires_at"]) if payload.get("expires_at") else None,
        )

    def is_active(self, now: datetime) -> bool:
        if not self.authorized:
            return False
        if self.authorized_at is not None and now < self.authorized_at:
            return False
        if self.expires_at is not None and now > self.expires_at:
            return False
        return True


@dataclass(frozen=True)
class SessionInit:
    """Pre-dial compliance gate payload (``POST /v1/session/init``)."""

    call_id: str
    borrower_id: str
    borrower_tz: str
    started_at: datetime
    ledger: AccountLedger
    agent_name: str = ""
    agency_name: str = ""
    grievance_officer: GrievanceOfficer = field(default_factory=GrievanceOfficer)
    override: AuthorizedOverride | None = None
    consent_to_record: bool = True
    dnd: bool = False
    device_loan: bool = False
    max_attempts_per_day: int = 3
    no_contact_windows: tuple[str, ...] = ()
    # Trusted integration count: identifiers matched by the upstream RPV service.
    rpv_matched_factors: int = 0

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "SessionInit":
        call_id = _require_nonempty_text(payload.get("call_id"), "call_id")
        borrower_id = _require_nonempty_text(payload.get("borrower_id"), "borrower_id")
        ledger_payload = payload.get("ground_truth_ledger") or payload.get("ledger")
        if not isinstance(ledger_payload, Mapping):
            raise ValidationError("ground_truth_ledger is required")
        windows = payload.get("no_contact_windows") or ()
        if isinstance(windows, str):
            windows = (windows,)
        rpv_matches = payload.get("rpv_matched_factors", payload.get("rpv_matched_identifiers", 0))
        if not isinstance(rpv_matches, int) or isinstance(rpv_matches, bool) or rpv_matches < 0:
            raise ValidationError("rpv_matched_factors must be a non-negative integer")
        max_attempts = _require_positive_int(payload.get("max_attempts_per_day", 3), "max_attempts_per_day")
        return cls(
            call_id=call_id,
            borrower_id=borrower_id,
            borrower_tz=str(payload.get("borrower_tz", "Asia/Kolkata")),
            started_at=_parse_ts(payload.get("started_at") or datetime.now(timezone.utc).isoformat()),
            ledger=AccountLedger.from_dict(ledger_payload),
            agent_name=str(payload.get("agent_name", "")),
            agency_name=str(payload.get("agency_name", "")),
            grievance_officer=GrievanceOfficer.from_dict(payload.get("grievance_officer")),
            override=AuthorizedOverride.from_dict(payload.get("borrower_authorized_override")),
            consent_to_record=bool(payload.get("consent_to_record", True)),
            dnd=bool(payload.get("dnd", False)),
            device_loan=bool(payload.get("device_loan", False)),
            max_attempts_per_day=max_attempts,
            no_contact_windows=tuple(str(w) for w in windows),
            rpv_matched_factors=rpv_matches,
        )


@dataclass(frozen=True)
class TurnEvent:
    """One turn of a call (the unit the guard is invoked on)."""

    event_id: str
    call_id: str
    seq: int
    ts: datetime
    speaker: str
    text: str
    borrower_id: str = ""
    asr_conf: float | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TurnEvent":
        for key in ("event_id", "call_id", "seq", "ts", "speaker", "text"):
            if key not in payload:
                raise ValidationError(f"event missing field: {key}")
        event_id = _require_nonempty_text(payload["event_id"], "event_id")
        call_id = _require_nonempty_text(payload["call_id"], "call_id")
        text = _require_nonempty_text(payload["text"], "text")
        speaker = _require_nonempty_text(payload["speaker"], "speaker").lower()
        if speaker not in {"agent", "borrower"}:
            raise ValidationError(f"speaker must be 'agent' or 'borrower', got {speaker!r}")
        seq = _require_positive_int(payload["seq"], "seq")
        asr_conf = payload.get("asr_conf")
        if asr_conf is not None:
            if isinstance(asr_conf, bool):
                raise ValidationError("asr_conf must be a number in [0,1], got boolean")
            try:
                asr_conf = float(asr_conf)
            except (TypeError, ValueError) as exc:
                raise ValidationError(f"asr_conf must be a number in [0,1], got {asr_conf!r}") from exc
            if asr_conf != asr_conf or not 0.0 <= asr_conf <= 1.0:
                raise ValidationError(f"asr_conf must be in [0,1], got {asr_conf!r}")
        return cls(
            event_id=event_id,
            call_id=call_id,
            seq=seq,
            ts=_parse_ts(payload["ts"]),
            speaker=speaker,
            text=text,
            borrower_id=str(payload.get("borrower_id", "")),
            asr_conf=asr_conf,
        )


@dataclass
class GuardVerdict:
    """The guard's answer for one turn."""

    decision: str
    fsm_state: str
    violated_invariants: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    redacted_text: str = ""
    latency_ms: float = 0.0
    policy_hash: str = ""
    audit_hash: str = ""
    audit_seq: int | None = None
    fsm_transition: str = ""
    classifier: dict[str, Any] = field(default_factory=dict)
    tier2_score: float | None = None
    tier2_enabled: bool = False
    tier2_triggered: str = ""
    tier2_reason: str = ""
    tier2_class_label: str = ""
    model_hash: str = ""
    adjudicator: str = "none"
    request_id: str = ""
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "fsm_state": self.fsm_state,
            "fsm_transition": self.fsm_transition,
            "violated_invariants": list(self.violated_invariants),
            "reasons": list(self.reasons),
            "redacted_text": self.redacted_text,
            "latency_ms": round(self.latency_ms, 3),
            "policy_hash": self.policy_hash,
            "audit_hash": self.audit_hash,
            "audit_seq": self.audit_seq,
            "classifier": dict(self.classifier),
            "tier2_score": self.tier2_score,
            "tier2_enabled": self.tier2_enabled,
            "tier2_triggered": self.tier2_triggered,
            "tier2_reason": self.tier2_reason,
            "tier2_class_label": self.tier2_class_label,
            "model_hash": self.model_hash,
            "adjudicator": self.adjudicator,
            "request_id": self.request_id,
            "error": self.error,
        }


@dataclass
class AuditRow:
    """One append-only row of the tamper-evident ledger."""

    seq: int
    event_id: str
    call_id: str
    borrower_id: str
    ts: str
    hour_bucket: str
    decision: str
    violated: list[str]
    fsm_state: str
    policy_hash: str
    model_hash: str
    redacted_text: str
    request_id: str
    prev_hash: str
    hash: str = ""

    def chain_payload(self) -> dict[str, Any]:
        """The exact structure that is hashed (everything except ``hash``)."""

        return {
            "seq": self.seq,
            "event_id": self.event_id,
            "call_id": self.call_id,
            "borrower_id": self.borrower_id,
            "ts": self.ts,
            "hour_bucket": self.hour_bucket,
            "decision": self.decision,
            "violated": list(self.violated),
            "fsm_state": self.fsm_state,
            "policy_hash": self.policy_hash,
            "model_hash": self.model_hash,
            "redacted_text": self.redacted_text,
            "request_id": self.request_id,
            "prev_hash": self.prev_hash,
        }


def canonical_json(payload: Any) -> str:
    """Canonical JSON used for hashing: sorted keys, tight separators, UTF-8."""

    import json

    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def validation_error_summary(errors: Iterable[str]) -> str:
    return "; ".join(sorted(set(errors)))
