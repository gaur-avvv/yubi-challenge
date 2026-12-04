"""Deterministic evaluators for the bounded policy predicate language."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .policy_compiler import PolicySnapshot, Rule


@dataclass(frozen=True)
class RuleViolation:
    invariant_id: str
    enforcement: str
    severity: str
    provenance: str
    source_paragraph: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {
            "invariant_id": self.invariant_id, "enforcement": self.enforcement,
            "severity": self.severity, "provenance": self.provenance,
            "source_paragraph": self.source_paragraph, "reason": self.reason,
        }


def _triggered(rule: Rule, context: Mapping[str, Any]) -> bool:
    triggers = context.get("triggers")
    if triggers is not None:
        if rule.trigger == "all_events":
            return True
        if rule.trigger == "all_utterances":
            return bool(context.get("is_utterance", True))
        return rule.trigger in triggers
    # Without an explicit trigger set, predicates are evaluated as authored.
    return True


def _local_time(context: Mapping[str, Any], tz_name: str) -> time:
    value = context.get("now")
    if not isinstance(value, datetime):
        raise ValueError("within_window requires context['now'] as datetime")
    zone_name = context.get(tz_name) if tz_name != "" else None
    zone_name = zone_name or context.get("borrower_tz") or "Asia/Kolkata"
    try:
        zone = ZoneInfo(str(zone_name))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone {zone_name!r}") from exc
    return value.astimezone(zone).timetz().replace(tzinfo=None)


def _violates(rule: Rule, context: Mapping[str, Any]) -> str | None:
    pred = rule.predicate
    kind = pred["kind"]
    facts = set(context.get("facts", ()))
    spans = context.get("spans", {})
    if kind == "not_before":
        missing_fact = pred["fact"] not in facts
        has_span = bool(spans.get(pred["span"]))
        return f"{pred['span']} appeared before {pred['fact']}" if missing_fact and has_span else None
    if kind == "requires_all":
        missing = sorted(set(pred["facts"]) - facts)
        return f"required facts missing: {', '.join(missing)}" if missing else None
    if kind == "within_window":
        local = _local_time(context, str(pred["tz"]))
        start = time.fromisoformat(str(pred["start"]))
        end = time.fromisoformat(str(pred["end"]))
        in_window = start <= local < end if start <= end else (local >= start or local < end)
        for raw_window in context.get("no_contact_windows", ()):
            try:
                raw_start, raw_end = str(raw_window).split("-", 1)
                avoid_start, avoid_end = time.fromisoformat(raw_start), time.fromisoformat(raw_end)
            except (ValueError, TypeError) as exc:
                raise ValueError("invalid borrower no-contact window") from exc
            avoided = avoid_start <= local < avoid_end if avoid_start <= avoid_end else (local >= avoid_start or local < avoid_end)
            if avoided:
                return f"contact at {local.isoformat()} falls within borrower avoid-time preference"
        authorized = bool(context.get("authorized_override", False))
        return f"contact at {local.isoformat()} is outside [{start}, {end})" if not in_window and not authorized else None
    if kind == "contains_span":
        return f"span present: {pred['span']}" if spans.get(pred["span"]) else None
    if kind == "amount_in_set":
        try:
            tolerance = Decimal(str(pred["tolerance"]))
            allowed = {Decimal(str(x)) for x in context.get(str(pred["set"]), ())}
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("amount_in_set requires decimal-compatible context values") from exc
        bad = [Decimal(str(x)) for x in context.get("amounts", ())
               if not any(abs(Decimal(str(x)) - candidate) <= tolerance for candidate in allowed)]
        return f"unapproved amount(s): {', '.join(map(str, bad))}" if bad else None
    if kind == "count_at_most":
        count = int(context.get(str(pred["scope"]), 0))
        return f"count {count} exceeds maximum {pred['n']}" if count > pred["n"] else None
    if kind == "always_false":
        return f"prohibited condition: {pred['scope']}" if bool(context.get(str(pred["scope"]), False)) else None
    raise ValueError(f"unsupported predicate kind {kind!r}")


class MonitorEngine:
    """Evaluate a policy snapshot in O(number of rules) per event."""

    def __init__(self, policy: PolicySnapshot) -> None:
        self.policy = policy

    def check(self, context: Mapping[str, Any]) -> list[RuleViolation]:
        violations: list[RuleViolation] = []
        for rule in self.policy.rules:
            if not _triggered(rule, context):
                continue
            try:
                reason = _violates(rule, context)
            except Exception as exc:
                # Fail closed: a predicate evaluation error is REVIEW, not ALLOW.
                violations.append(RuleViolation(
                    invariant_id=rule.id, enforcement="REVIEW", severity="HARD",
                    provenance=rule.provenance, source_paragraph=rule.source_paragraph,
                    reason=f"monitor evaluation failed: {type(exc).__name__}",
                ))
                continue
            if reason:
                violations.append(RuleViolation(
                    invariant_id=rule.id, enforcement=rule.enforcement,
                    severity=rule.severity, provenance=rule.provenance,
                    source_paragraph=rule.source_paragraph, reason=reason,
                ))
        return violations
