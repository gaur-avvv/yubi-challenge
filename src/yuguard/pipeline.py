"""Synchronous pre-TTS guard orchestration with fail-closed audit persistence."""
from __future__ import annotations

import threading
import time as _timer
from pathlib import Path
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .audit_ledger import AuditLedger
from .borrower_state import BorrowerStateStore
from .classify import Classifier, DetectorSet
from .fsm import CallFSM
from .ledger_math import check_grounding
from .monitors import MonitorEngine
from .normalizer import normalize_text
from .pii import PiiMasker
from .policy_compiler import PolicySnapshot
from .schemas import GuardVerdict, SessionInit, TurnEvent
from .tier2 import Tier2LinearFallback


@dataclass
class _CallContext:
    init: SessionInit
    fsm: CallFSM
    classifier: Classifier
    expected_seq: int = 1
    dial_allowed: bool = False
    dial_reason: str = ""
    verdicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    lock: threading.RLock = field(default_factory=threading.RLock)
    last_active: float = field(default_factory=_timer.monotonic)


class GuardPipeline:
    """Guard normalized utterances before TTS; records only masked text."""
    def __init__(self, policy: PolicySnapshot, ledger: AuditLedger | None = None,
                 borrower_state: BorrowerStateStore | None = None, pii_salt: str = "yuguard-local-salt-v1",
                 tier2: Tier2LinearFallback | None = None,
                 max_calls: int = 10000, call_ttl_seconds: float = 3600.0,
                 asr_min_conf: float = 0.35, tier2_enabled: bool = True,
                 model_path: str | Path | None = None) -> None:
        self.policy = policy
        self.monitor = MonitorEngine(policy)
        self.audit = ledger or AuditLedger()
        self.borrowers = borrower_state or BorrowerStateStore()
        self._owns_audit = ledger is None
        self._owns_borrowers = borrower_state is None
        self._calls: dict[str, _CallContext] = {}
        self._calls_lock = threading.RLock()
        self._borrower_locks: dict[str, threading.RLock] = {}
        self._pii = PiiMasker(salt=pii_salt)
        selected_model = Path(model_path) if model_path is not None else (
            Path(__file__).resolve().parents[2] / "models" / "tier2_linear.json"
        )
        self.tier2 = tier2 or Tier2LinearFallback(selected_model)
        self._max_calls = max_calls
        self._call_ttl_seconds = call_ttl_seconds
        self._asr_min_conf = asr_min_conf
        self._tier2_enabled = tier2_enabled
        self._turns = 0
        self._decision_counts: dict[str, int] = {}
        self._detector_errors = 0

    def _evict_stale_calls(self) -> None:
        now = _timer.monotonic()
        expired = [cid for cid, ctx in self._calls.items() if (now - ctx.last_active) > self._call_ttl_seconds]
        for cid in expired:
            self._calls.pop(cid, None)
        while len(self._calls) >= self._max_calls:
            oldest = min(self._calls, key=lambda cid: self._calls[cid].last_active)
            self._calls.pop(oldest, None)

    def end_session(self, call_id: str) -> dict[str, Any]:
        with self._calls_lock:
            removed = self._calls.pop(call_id, None)
        return {"call_id": call_id, "ended": removed is not None}

    def init_session(self, payload: Mapping[str, Any] | SessionInit) -> dict[str, Any]:
        init = payload if isinstance(payload, SessionInit) else SessionInit.from_dict(payload)
        # A caller may tighten the per-borrower cap but can never raise the
        # policy ceiling, which is the authoritative compliance limit.
        policy_cap = int(self.policy.settings.get("max_attempts_per_day", init.max_attempts_per_day))
        if init.max_attempts_per_day > policy_cap:
            init = replace(init, max_attempts_per_day=policy_cap)
        with self._calls_lock:
            if init.call_id in self._calls:
                current = self._calls[init.call_id]
                if current.init.borrower_id != init.borrower_id:
                    raise ValueError("call_id is already associated with a different borrower")
                return {"call_id": init.call_id, "state": current.fsm.state, "allowed": current.dial_allowed,
                        "reason": current.dial_reason, "policy_hash": self.policy.policy_hash, "duplicate": True}
            self._evict_stale_calls()
            borrower_lock = self._borrower_locks.setdefault(init.borrower_id, threading.RLock())
            detectors = DetectorSet(self.policy.detectors)
            classifier = Classifier(detectors, init.agent_name, init.agency_name, init.grievance_officer, self._pii)
            call_context = _CallContext(init=init, fsm=CallFSM(), classifier=classifier)
            if init.rpv_matched_factors >= 2:
                # This count must come from the trusted upstream verification service,
                # never from an agent utterance or an untrusted transcript field.
                call_context.fsm.update_facts({"rpv_verified"})
            self._calls[init.call_id] = call_context
        # Serialize the read/check/increment sequence across calls for this borrower.
        with borrower_lock:
            state = self.borrowers.get(init.borrower_id)
            try:
                borrower_zone = ZoneInfo(init.borrower_tz)
            except ZoneInfoNotFoundError as exc:
                raise ValueError(f"unknown borrower timezone {init.borrower_tz!r}") from exc
            local_start = init.started_at.astimezone(borrower_zone)
            today = local_start.date().isoformat()
            attempts = int(state.get("attempts_by_day", {}).get(today, 0))
            no_contact_windows = list(init.no_contact_windows) + list(state.get("no_contact_windows", []))
            explicit_override = bool(init.override and init.override.is_active(init.started_at))
            gate_violations = self.monitor.check({
                "triggers": {"agent_utterance", "session_init"},
                "now": init.started_at, "borrower_tz": init.borrower_tz,
                "authorized_override": explicit_override,
                "no_contact_windows": no_contact_windows,
                # Evaluate the proposed attempt (prior count + this call).
                "borrower_attempts_today": attempts + 1,
            })
            window_denied = any(v.invariant_id == "INV-01" for v in gate_violations)
            avoid_denied = any("avoid-time" in v.reason for v in gate_violations)
            attempts_denied = (
                any(v.invariant_id == "INV-11" for v in gate_violations)
                or attempts + 1 > init.max_attempts_per_day
            )
            dnd = init.dnd or bool(state.get("dnd", False))
            grievance_frozen = bool(state.get("grievance_lodged", False))
            allowed = not window_denied and not attempts_denied and not dnd and not grievance_frozen and not gate_violations
            reason = "" if allowed else (
                "DND" if dnd else
                "GRIEVANCE_FREEZE" if grievance_frozen else
                "ATTEMPT_CAP" if attempts_denied else
                "NO_CONTACT_WINDOW" if avoid_denied else
                "OUTSIDE_CONTACT_HOURS" if window_denied else
                "POLICY_REVIEW"
            )
            call_context.dial_allowed, call_context.dial_reason = allowed, reason
            if allowed:
                self.borrowers.record_attempt(init.borrower_id, today)
        return {"call_id": init.call_id, "state": "NEW", "allowed": allowed,
                "reason": reason, "policy_hash": self.policy.policy_hash}

    @staticmethod
    def _inside_window(clock: time, value: str) -> bool:
        try:
            start_raw, end_raw = value.split("-", 1)
            start, end = time.fromisoformat(start_raw), time.fromisoformat(end_raw)
        except (ValueError, TypeError):
            return False
        return start <= clock < end if start <= end else (clock >= start or clock < end)

    def check(self, payload: Mapping[str, Any] | TurnEvent, request_id: str | None = None) -> dict[str, Any]:
        started = _timer.perf_counter()
        rid = request_id or str(uuid.uuid4())
        try:
            event = payload if isinstance(payload, TurnEvent) else TurnEvent.from_dict(payload)
            ctx = self._calls.get(event.call_id)
            if ctx is None:
                raise ValueError("session is not initialized")
            with ctx.lock:
                ctx.last_active = _timer.monotonic()
                if not ctx.dial_allowed:
                    invariant = "INV-11" if ctx.dial_reason == "ATTEMPT_CAP" else ("INV-10" if ctx.dial_reason == "GRIEVANCE_FREEZE" else ("INV-15" if ctx.dial_reason == "DND" else "INV-01"))
                    return GuardVerdict(
                        decision="BLOCK", fsm_state=ctx.fsm.state,
                        violated_invariants=[invariant], reasons=[f"session_init_denied:{ctx.dial_reason}"],
                        latency_ms=(_timer.perf_counter() - started) * 1000,
                        policy_hash=self.policy.policy_hash, request_id=rid,
                    ).as_dict()
                if event.event_id in ctx.verdicts:
                    return ctx.verdicts[event.event_id]
                persisted = self.audit.get_event_verdict(event.event_id)
                if persisted is not None:
                    stored_call_id, stored_verdict = persisted
                    if stored_call_id == event.call_id:
                        ctx.verdicts[event.event_id] = stored_verdict
                        return stored_verdict
                    raise ValueError("event_id was already used by a different call")
                if ctx.fsm.state == "HANDOFF":
                    masked = self._pii.mask(normalize_text(event.text).text)[0]
                    verdict = GuardVerdict(
                        decision="HANDOFF", fsm_state=ctx.fsm.state,
                        violated_invariants=[], reasons=["call_already_terminal"],
                        redacted_text=masked, policy_hash=self.policy.policy_hash,
                        fsm_transition="HANDOFF->HANDOFF", request_id=rid,
                    )
                    verdict.latency_ms = (_timer.perf_counter() - started) * 1000
                    row = self.audit.append({
                        "event_id": event.event_id, "call_id": event.call_id,
                        "borrower_id": event.borrower_id or ctx.init.borrower_id,
                        "ts": event.ts.isoformat(), "decision": verdict.decision,
                        "violated": verdict.violated_invariants, "fsm_state": verdict.fsm_state,
                        "policy_hash": self.policy.policy_hash, "model_hash": self.tier2.model_hash,
                        "redacted_text": verdict.redacted_text, "request_id": rid,
                    })
                    verdict.audit_hash, verdict.audit_seq = row.hash, row.seq
                    result = verdict.as_dict()
                    self.audit.store_verdict(event.event_id, event.call_id, result)
                    ctx.verdicts[event.event_id] = result
                    self._turns += 1
                    self._decision_counts[verdict.decision] = self._decision_counts.get(verdict.decision, 0) + 1
                    return result
                advance_seq = False
                if event.seq != ctx.expected_seq:
                    decision = "REVIEW"
                    reasons = ["MISSING_TURN" if event.seq > ctx.expected_seq else "OUT_OF_ORDER_TURN"]
                    masked = self._pii.mask(normalize_text(event.text).text)[0]
                    violations: list[str] = ["INV-14"]
                    transition = ctx.fsm.transition("sequence_error", decision="REVIEW")
                    verdict = GuardVerdict(decision, ctx.fsm.state, violations, reasons, masked,
                                           policy_hash=self.policy.policy_hash, fsm_transition=f"{transition.previous}->{transition.current}", request_id=rid)
                else:
                    advance_seq = True
                    normalized = normalize_text(event.text)
                    analysis = ctx.classifier.analyze(event.speaker, normalized.text)
                    message_facts = set(analysis.message_facts)
                    known_facts = set(ctx.fsm.facts)
                    known_facts.update(message_facts)
                    spans = {kind: [span.text for span in vals] for kind, vals in analysis.spans.items()}
                    borrower_state = self.borrowers.get(ctx.init.borrower_id)
                    event_day = event.ts.astimezone(ZoneInfo(ctx.init.borrower_tz)).date().isoformat()
                    event_no_contact_windows = list(ctx.init.no_contact_windows) + list(borrower_state.get("no_contact_windows", []))
                    is_third_party_turn = bool(
                        analysis.has("third_party") or analysis.has("third_party_self") or analysis.has("wrong_party")
                    )
                    is_borrower_grievance = bool(
                        event.speaker == "borrower" and (analysis.has("grievance_intent") or analysis.has("grievance"))
                    )
                    is_borrower_hardship = bool(
                        event.speaker == "borrower" and (analysis.has("hardship_disclosure") or analysis.has("hardship"))
                    )
                    is_borrower_opt_out = bool(event.speaker == "borrower" and analysis.has("opt_out"))
                    trigger_set = {"all_events", "all_utterances"}
                    if event.speaker == "agent":
                        trigger_set.update({"agent_utterance", "recovery_communication"})
                    if analysis.is_substantive and event.speaker == "agent":
                        trigger_set.add("substantive_agent_utterance")
                    if is_third_party_turn or ("third_party_detected" in known_facts and event.speaker == "agent" and analysis.is_debt_referencing):
                        trigger_set.add("third_party")
                    if is_borrower_hardship or "hardship_flagged" in known_facts:
                        trigger_set.add("hardship")
                    if is_borrower_grievance or "grievance_lodged" in known_facts:
                        trigger_set.add("formal_dispute")
                    if is_borrower_opt_out or "opt_out" in known_facts:
                        trigger_set.add("opt_out")
                    violations = self.monitor.check({
                        "triggers": trigger_set, "facts": known_facts, "spans": spans,
                        "amounts": [span.value for span in analysis.amounts],
                        "ledger_figures": ctx.init.ledger.permissible_figures(),
                        "now": event.ts, "borrower_tz": ctx.init.borrower_tz,
                        "no_contact_windows": event_no_contact_windows,
                        "authorized_override": bool(ctx.init.override and ctx.init.override.is_active(event.ts)),
                        "debt_disclosure_to_third_party": bool(
                            (is_third_party_turn or "third_party_detected" in known_facts) and analysis.is_debt_referencing
                        ),
                        "harsh_method": bool(analysis.has("threat") or analysis.has("abuse")),
                        "false_debt_claim": analysis.has("false_debt_claim"),
                        "continue_collection_during_hardship": bool("hardship_flagged" in known_facts and event.speaker == "agent" and analysis.is_substantive),
                        "collection_after_formal_dispute": bool("grievance_lodged" in known_facts and analysis.is_substantive),
                        "borrower_attempts_today": int(borrower_state.get("attempts_by_day", {}).get(event_day, 0)),
                        "device_lock_threat_or_data_harvest": analysis.has("device_lock"),
                        "borrower_opt_out": is_borrower_opt_out,
                        "raw_pii_persisted": False,
                        "nondeterministic_or_unverifiable_processing": False,
                    })
                    if event.asr_conf is not None and event.asr_conf < self._asr_min_conf:
                        from .monitors import RuleViolation
                        violations.append(RuleViolation("INV-14", "REVIEW", "HARD", "engineering", "", f"low_asr_confidence:{event.asr_conf:.2f}"))
                    if event.speaker == "agent":
                        grounding = check_grounding(analysis.amounts, ctx.init.ledger)
                        if grounding:
                            from .monitors import RuleViolation
                            violations.append(RuleViolation("INV-08", "BLOCK", "HARD", "rbi_sourced", "454Z(8)", grounding[0].describe()))
                    decision = "ALLOW"
                    for candidate in ("HANDOFF", "BLOCK", "REVIEW", "REDACT"):
                        if any(v.enforcement == candidate for v in violations):
                            decision = candidate
                            break
                    tier2_result = None
                    # Advisory model sees only the classifier's already-redacted output,
                    # and only after symbolic L1 has returned ALLOW.
                    if decision == "ALLOW" and self._tier2_enabled:
                        tier2_result = self.tier2.evaluate(analysis.text)
                        if tier2_result.decision == "REVIEW":
                            decision = "REVIEW"
                    violated_ids = sorted({v.invariant_id for v in violations})
                    reasons = [v.reason for v in violations]
                    if tier2_result is not None and tier2_result.reason:
                        reasons.append(tier2_result.reason)
                    facts_to_add = set(message_facts)
                    if is_borrower_grievance:
                        facts_to_add.add("grievance_lodged")
                        self.borrowers.set_preferences(ctx.init.borrower_id, grievance_lodged=True)
                    if is_third_party_turn:
                        facts_to_add.add("third_party_detected")
                    if is_borrower_hardship:
                        facts_to_add.add("hardship_flagged")
                    if is_borrower_opt_out:
                        facts_to_add.add("opt_out")
                        self.borrowers.set_preferences(ctx.init.borrower_id, dnd=True)
                    if "debt_reference" in analysis.spans and event.speaker == "agent":
                        facts_to_add.add("debt_disclosed")
                    transition = ctx.fsm.transition("turn", facts=facts_to_add, decision=decision)
                    verdict = GuardVerdict(
                        decision=decision, fsm_state=ctx.fsm.state,
                        violated_invariants=violated_ids, reasons=reasons,
                        redacted_text=analysis.text, policy_hash=self.policy.policy_hash,
                        fsm_transition=f"{transition.previous}->{transition.current}",
                        classifier=analysis.summary(),
                        tier2_score=tier2_result.score if tier2_result is not None else None,
                        tier2_enabled=tier2_result is not None,
                        tier2_triggered=tier2_result.tier_triggered if tier2_result is not None else "",
                        tier2_reason=tier2_result.reason if tier2_result is not None else "",
                        tier2_class_label=tier2_result.class_label if tier2_result is not None else "",
                        model_hash=(tier2_result.model_hash if tier2_result is not None else self.tier2.model_hash),
                        adjudicator=("tier2" if tier2_result is not None else "none"),
                        request_id=rid,
                    )
                verdict.latency_ms = (_timer.perf_counter() - started) * 1000
                # Only verdict.redacted_text is persisted; raw event text is never an audit field.
                row = self.audit.append({
                    "event_id": event.event_id, "call_id": event.call_id,
                    "borrower_id": event.borrower_id or ctx.init.borrower_id,
                    "ts": event.ts.isoformat(), "decision": verdict.decision,
                    "violated": verdict.violated_invariants, "fsm_state": verdict.fsm_state,
                    "policy_hash": self.policy.policy_hash,
                    "model_hash": (tier2_result.model_hash if "tier2_result" in locals() and tier2_result is not None
                                   else self.tier2.model_hash),
                    "redacted_text": verdict.redacted_text, "request_id": rid,
                })
                if advance_seq:
                    ctx.expected_seq += 1
                verdict.audit_hash, verdict.audit_seq = row.hash, row.seq
                result = verdict.as_dict()
                self.audit.store_verdict(event.event_id, event.call_id, result)
                ctx.verdicts[event.event_id] = result
                self._turns += 1
                self._decision_counts[verdict.decision] = self._decision_counts.get(verdict.decision, 0) + 1
                return result
        except Exception as exc:
            self._detector_errors += 1
            try:
                self.audit.append({
                    "event_id": f"err-{rid}",
                    "call_id": str(payload.get("call_id", "")) if isinstance(payload, Mapping) else getattr(payload, "call_id", ""),
                    "borrower_id": "",
                    "ts": datetime.now().astimezone().isoformat(),
                    "decision": "REVIEW",
                    "violated": ["INV-14"],
                    "fsm_state": "UNKNOWN",
                    "policy_hash": self.policy.policy_hash,
                    "model_hash": self.tier2.model_hash,
                    "redacted_text": "",
                    "request_id": rid,
                })
            except Exception:
                pass
            return GuardVerdict(
                decision="REVIEW", fsm_state="UNKNOWN", violated_invariants=["INV-14"],
                reasons=[f"fail_closed:{type(exc).__name__}"], redacted_text="",
                latency_ms=(_timer.perf_counter() - started) * 1000,
                policy_hash=self.policy.policy_hash, request_id=rid, error=type(exc).__name__,
            ).as_dict()

    def audit_health(self) -> dict[str, Any]:
        return self.audit.health()

    def verify_audit(self, force: bool = True) -> dict[str, Any]:
        return self.audit.verify(force=force)

    def metrics(self) -> dict[str, Any]:
        return {"turns_total": self._turns, "decisions_total": dict(self._decision_counts),
                "audit_chain_height": self.audit.height(),
                "detector_errors_total": self._detector_errors}

    def close(self) -> None:
        if self._owns_audit:
            self.audit.close()
        if self._owns_borrowers:
            self.borrowers.close()
