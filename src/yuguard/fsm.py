"""Per-call phase state machine with monotonic facts and explicit transitions."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import RLock
from typing import Iterable

PHASES = ("NEW", "IDENTIFIED", "VERIFIED", "DISCLOSURE", "ACTIVE", "GRIEVANCE", "HANDOFF", "TERMINATED_PRIVACY_SAFE", "CLOSED")


@dataclass(frozen=True)
class Transition:
    previous: str
    current: str
    event: str
    facts_added: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {"previous": self.previous, "current": self.current, "event": self.event, "facts_added": list(self.facts_added)}


@dataclass
class CallFSM:
    """Small deterministic call FSM; facts persist once established."""
    state: str = "NEW"
    facts: set[str] = field(default_factory=set)
    history: list[Transition] = field(default_factory=list)
    _lock: RLock = field(default_factory=RLock, repr=False, compare=False)

    def update_facts(self, facts: Iterable[str]) -> tuple[str, ...]:
        with self._lock:
            additions = tuple(sorted(set(facts) - self.facts))
            self.facts.update(additions)
            return additions

    def transition(self, event: str, *, facts: Iterable[str] = (), decision: str = "ALLOW") -> Transition:
        with self._lock:
            previous = self.state
            added = self.update_facts(facts)
            if "third_party_detected" in self.facts and decision in {"BLOCK", "HANDOFF"}:
                target = "TERMINATED_PRIVACY_SAFE"
            elif decision == "HANDOFF":
                target = "HANDOFF"
            elif decision == "BLOCK":
                target = previous
            elif event in {"call_end", "close"}:
                target = "CLOSED"
            elif "grievance_lodged" in self.facts:
                target = "GRIEVANCE"
            elif "rpv_verified" in self.facts:
                target = "ACTIVE" if "debt_disclosed" in self.facts else "VERIFIED"
            elif "identity_disclosed" in self.facts:
                target = "IDENTIFIED"
            else:
                target = previous
            if previous in {"HANDOFF", "CLOSED", "TERMINATED_PRIVACY_SAFE"}:
                target = previous
            self.state = target
            transition = Transition(previous, target, event, added)
            self.history.append(transition)
            return transition
