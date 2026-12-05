"""Ledger-grounded amount checking (RBI 454Z(8), 454O).

The agent is allowed to state exactly the figures that exist in the account
ledger and nothing else.  Every other rupee figure is either a hallucinated
waiver, an inflated balance or an unauthorised commitment - all of which the
Directions call out as harsh practice.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Sequence

from .amounts import AmountSpan
from .schemas import AccountLedger

__all__ = ["GroundingViolation", "permissible_figures", "check_grounding", "DEFAULT_TOLERANCE"]

#: Tolerance for rounding, in rupees.
DEFAULT_TOLERANCE = Decimal("1")


@dataclass(frozen=True)
class GroundingViolation:
    """An amount stated by the agent that is not in the ledger."""

    amount: Decimal
    raw: str
    start: int
    end: int
    nearest_ledger_value: Decimal | None
    allowed_values: tuple[Decimal, ...] = ()

    def describe(self) -> str:
        if self.allowed_values:
            allowed = ", ".join(str(value) for value in sorted(self.allowed_values))
        elif isinstance(self.nearest_ledger_value, (set, list, tuple)):
            allowed = ", ".join(str(value) for value in sorted(self.nearest_ledger_value))
        else:
            allowed = str(self.nearest_ledger_value)
        return (
            f"stated amount {self.raw} is not in the permissible ledger set "
            f"(allowed: {allowed})"
        )


def permissible_figures(ledger: AccountLedger) -> set[Decimal]:
    """The finite set V_ledger of amounts the agent may state."""

    return ledger.permissible_figures()


def _within(value: Decimal, allowed: Decimal, tolerance: Decimal) -> bool:
    return abs(value - allowed) <= tolerance


def check_grounding(
    amounts: Sequence[AmountSpan],
    ledger: AccountLedger,
    tolerance: Decimal = DEFAULT_TOLERANCE,
    allowed_extra: Iterable[Decimal] = (),
) -> list[GroundingViolation]:
    """Return every stated amount that is not ledger-grounded.

    ``allowed_extra`` lets a lender add policy-approved figures (for example a
    statutory late-fee) without editing the engine.
    """

    allowed = set(permissible_figures(ledger)) | {Decimal(str(v)) for v in allowed_extra}
    violations: list[GroundingViolation] = []
    for span in amounts:
        if any(_within(span.value, candidate, tolerance) for candidate in allowed):
            continue
        nearest = min(allowed, key=lambda candidate: abs(candidate - span.value)) if allowed else None
        violations.append(
            GroundingViolation(
                amount=span.value,
                raw=span.raw,
                start=span.start,
                end=span.end,
                nearest_ledger_value=nearest,
                allowed_values=tuple(sorted(allowed)),
            )
        )
    return violations
