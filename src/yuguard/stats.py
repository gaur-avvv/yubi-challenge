"""Dependency-free statistical certification primitives."""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Iterable


def clopper_pearson_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """One-sided exact binomial upper bound solving P(X <= k | p) = alpha."""
    if n <= 0 or not 0 <= k <= n or not 0 < alpha < 1:
        raise ValueError("require n>0, 0<=k<=n, and 0<alpha<1")
    if k == n:
        return 1.0
    if k == 0:
        return 1.0 - alpha ** (1.0 / n)

    def cdf(p: float) -> float:
        # Stable log-sum-exp for exact binomial terms (combinatorial coefficients).
        logs = [math.log(math.comb(n, i)) + i * math.log(p) + (n - i) * math.log1p(-p) for i in range(k + 1)]
        peak = max(logs)
        return math.exp(peak) * sum(math.exp(x - peak) for x in logs)

    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if cdf(mid) > alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def required_srs_size(target_upper: float = 0.001, alpha: float = 0.05) -> int:
    if not 0 < target_upper < 1 or not 0 < alpha < 1:
        raise ValueError("target_upper and alpha must be in (0,1)")
    return math.ceil(math.log(alpha) / math.log1p(-target_upper))


def wilson_interval(successes: int, trials: int, confidence: float = 0.95) -> tuple[float, float]:
    if trials <= 0 or not 0 <= successes <= trials or not 0 < confidence < 1:
        raise ValueError("invalid counts or confidence")
    z = NormalDist().inv_cdf(0.5 + confidence / 2)
    p = successes / trials
    denom = 1 + z * z / trials
    center = (p + z * z / (2 * trials)) / denom
    margin = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def expected_calibration_error(confidences: Iterable[float], outcomes: Iterable[int], bins: int = 10) -> float:
    confidence_values, outcome_values = list(confidences), list(outcomes)
    if not confidence_values or len(confidence_values) != len(outcome_values) or bins < 1:
        raise ValueError("non-empty equal-length values and bins >= 1 required")
    if any(not 0.0 <= float(c) <= 1.0 for c in confidence_values) or any(int(y) not in (0, 1) for y in outcome_values):
        raise ValueError("confidence values must be in [0,1] and outcomes must be binary")
    pairs = list(zip(confidence_values, outcome_values))
    total = len(pairs)
    error = 0.0
    for index in range(bins):
        low, high = index / bins, (index + 1) / bins
        selected = [(c, y) for c, y in pairs if low <= c < high or (index == bins - 1 and c == 1.0)]
        if selected:
            avg_conf = sum(c for c, _ in selected) / len(selected)
            avg_acc = sum(y for _, y in selected) / len(selected)
            error += len(selected) / total * abs(avg_conf - avg_acc)
    return error
