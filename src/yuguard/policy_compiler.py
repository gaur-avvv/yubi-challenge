"""Compile the bounded TOML policy language into immutable rule objects.

The compiler deliberately accepts only the predicate kinds documented in the
approved plan. Unknown keys and malformed provenance fail closed at load time.
"""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from types import MappingProxyType
from typing import Any, Mapping

from .schemas import PROVENANCES, SEVERITIES, canonical_json

PREDICATE_KINDS = frozenset({
    "not_before", "requires_all", "within_window", "contains_span",
    "amount_in_set", "count_at_most", "always_false",
})
ENFORCEMENTS = frozenset({"ALLOW", "REDACT", "BLOCK", "HANDOFF", "REVIEW"})
_RULE_ID = re.compile(r"^INV-\d{2}$")


class PolicyCompileError(ValueError):
    """Raised for invalid policy content; no partial policy is returned."""


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    trigger: str
    predicate: Mapping[str, Any]
    enforcement: str
    severity: str
    provenance: str
    source_paragraph: str = ""
    source_url: str = ""
    rationale: str = ""


@dataclass(frozen=True)
class PolicySnapshot:
    version: str
    name: str
    policy_hash: str
    detectors: Mapping[str, tuple[str, ...]]
    rules: tuple[Rule, ...]
    settings: Mapping[str, Any]
    canonical_payload: str = ""


class PolicySnapshotManager:
    """Atomic last-known-good policy swaps with hash/schema revalidation."""

    def __init__(self, initial: PolicySnapshot) -> None:
        if not self._is_valid(initial):
            raise PolicyCompileError("initial policy snapshot failed verification")
        self._active = initial
        self._previous_valid_snapshot: PolicySnapshot | None = None
        self._lock = RLock()

    @staticmethod
    def _is_valid(snapshot: PolicySnapshot) -> bool:
        if not isinstance(snapshot, PolicySnapshot) or not snapshot.canonical_payload:
            return False
        try:
            raw = json.loads(snapshot.canonical_payload)
            rebuilt = compile_policy_data(raw)
        except (ValueError, TypeError, json.JSONDecodeError, PolicyCompileError):
            return False
        return rebuilt.policy_hash == snapshot.policy_hash

    @property
    def active(self) -> PolicySnapshot:
        with self._lock:
            return self._active

    @property
    def previous_valid_snapshot(self) -> PolicySnapshot | None:
        with self._lock:
            return self._previous_valid_snapshot

    def activate(self, candidate: PolicySnapshot) -> bool:
        """Validate candidate fully before atomically swapping active version."""
        with self._lock:
            if not self._is_valid(candidate):
                return False
            self._previous_valid_snapshot = self._active
            self._active = candidate
            return True

    def reload(self, path: str | Path) -> bool:
        """Compile a replacement policy; invalid input leaves active state unchanged."""
        try:
            candidate = load_policy(path)
        except PolicyCompileError:
            return False
        return self.activate(candidate)

    def rollback(self) -> bool:
        """Restore the last valid snapshot only after rechecking its canonical hash."""
        with self._lock:
            previous = self._previous_valid_snapshot
            if previous is None or not self._is_valid(previous):
                return False
            self._previous_valid_snapshot = self._active
            self._active = previous
            return True


def _validate_predicate(rule_id: str, predicate: Any) -> Mapping[str, Any]:
    if not isinstance(predicate, dict):
        raise PolicyCompileError(f"{rule_id}: predicate must be a table")
    kind = predicate.get("kind")
    if kind not in PREDICATE_KINDS:
        raise PolicyCompileError(f"{rule_id}: unsupported predicate kind {kind!r}")
    required: dict[str, set[str]] = {
        "not_before": {"kind", "fact", "else_kind", "span"},
        "requires_all": {"kind", "facts"},
        "within_window": {"kind", "start", "end", "tz"},
        "contains_span": {"kind", "span"},
        "amount_in_set": {"kind", "set", "tolerance"},
        "count_at_most": {"kind", "n", "scope"},
        "always_false": {"kind", "scope"},
    }
    missing = required[kind] - predicate.keys()
    if missing:
        raise PolicyCompileError(f"{rule_id}: missing predicate fields: {', '.join(sorted(missing))}")
    if kind == "requires_all" and (not isinstance(predicate["facts"], list) or not predicate["facts"]):
        raise PolicyCompileError(f"{rule_id}: requires_all.facts must be a non-empty array")
    if kind == "count_at_most" and (not isinstance(predicate["n"], int) or predicate["n"] < 0):
        raise PolicyCompileError(f"{rule_id}: count_at_most.n must be a non-negative integer")
    # Freeze nested data to prevent a hot-reload caller mutating an active snapshot.
    frozen = dict(predicate)
    if kind == "requires_all":
        frozen["facts"] = tuple(predicate["facts"])
    return MappingProxyType(frozen)


def compile_policy_data(raw: Mapping[str, Any]) -> PolicySnapshot:
    if not isinstance(raw, Mapping):
        raise PolicyCompileError("policy root must be a table")
    version, name = raw.get("policy_version"), raw.get("policy_name")
    if not isinstance(version, str) or not version.strip():
        raise PolicyCompileError("policy_version is required")
    if not isinstance(name, str) or not name.strip():
        raise PolicyCompileError("policy_name is required")
    detectors_raw = raw.get("detectors")
    if not isinstance(detectors_raw, dict):
        raise PolicyCompileError("detectors table is required")
    detectors: dict[str, tuple[str, ...]] = {}
    for kind, patterns in detectors_raw.items():
        if not isinstance(kind, str) or not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
            raise PolicyCompileError(f"invalid detector entry {kind!r}")
        for pattern in patterns:
            try:
                re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise PolicyCompileError(f"invalid detector pattern {kind!r}: {exc}") from exc
        detectors[kind] = tuple(patterns)
    rules_raw = raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        raise PolicyCompileError("at least one [[rules]] entry is required")
    rbi_source_url = raw.get("rbi_source_url", "")
    rules: list[Rule] = []
    seen: set[str] = set()
    for item in rules_raw:
        if not isinstance(item, dict):
            raise PolicyCompileError("each rule must be a table")
        rid = item.get("id")
        if not isinstance(rid, str) or not _RULE_ID.fullmatch(rid):
            raise PolicyCompileError(f"invalid rule id {rid!r}")
        if rid in seen:
            raise PolicyCompileError(f"duplicate rule id {rid}")
        seen.add(rid)
        provenance = item.get("provenance")
        if provenance not in PROVENANCES:
            raise PolicyCompileError(f"{rid}: provenance must be one of {PROVENANCES}")
        source = item.get("source_paragraph", "")
        rationale = item.get("rationale", "")
        if provenance == "rbi_sourced" and not (isinstance(source, str) and source.strip()):
            raise PolicyCompileError(f"{rid}: rbi_sourced rule requires source_paragraph")
        if provenance == "rbi_sourced" and not (isinstance(rbi_source_url, str) and rbi_source_url.startswith("https://")):
            raise PolicyCompileError(f"{rid}: rbi_sourced rule requires an HTTPS rbi_source_url")
        if provenance == "lender_policy" and not (isinstance(rationale, str) and rationale.strip()):
            raise PolicyCompileError(f"{rid}: lender_policy rule requires rationale")
        if provenance == "engineering" and not (isinstance(rationale, str) and rationale.strip()):
            raise PolicyCompileError(f"{rid}: engineering rule requires rationale")
        severity = item.get("severity")
        enforcement = item.get("enforcement")
        if severity not in SEVERITIES:
            raise PolicyCompileError(f"{rid}: invalid severity {severity!r}")
        if enforcement not in ENFORCEMENTS:
            raise PolicyCompileError(f"{rid}: invalid enforcement {enforcement!r}")
        for field in ("name", "trigger"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise PolicyCompileError(f"{rid}: {field} is required")
        rules.append(Rule(
            id=rid, name=item["name"], trigger=item["trigger"],
            predicate=_validate_predicate(rid, item.get("predicate")),
            enforcement=enforcement, severity=severity, provenance=provenance,
            source_paragraph=source, source_url=rbi_source_url if provenance == "rbi_sourced" else "",
            rationale=rationale,
        ))
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    policy_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    settings = {k: v for k, v in raw.items() if k not in {"detectors", "rules"}}
    return PolicySnapshot(
        version=version, name=name, policy_hash=policy_hash,
        detectors=MappingProxyType(detectors), rules=tuple(rules),
        settings=MappingProxyType(settings), canonical_payload=canonical,
    )


def load_policy(path: str | Path) -> PolicySnapshot:
    """Load and compile a TOML policy. Invalid files never produce snapshots."""
    policy_path = Path(path)
    try:
        with policy_path.open("rb") as stream:
            raw = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise PolicyCompileError(f"cannot load policy {policy_path}: {exc}") from exc
    return compile_policy_data(raw)
