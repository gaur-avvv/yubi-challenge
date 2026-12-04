"""Pure-Python TF-IDF character n-gram logistic fallback.

Inference accepts already-redacted text only. The model is advisory: it cannot
override a symbolic violation and may only turn an L1 ALLOW into REVIEW.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from types import MappingProxyType
from typing import Any, Mapping

ALGORITHM = "tfidf-char-3-5-l2-logistic"
MAX_VOCABULARY = 4096
MAX_ARTIFACT_BYTES = 300_000


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _char_counts(text: str) -> Counter[str]:
    padded = f" {text.lower()} "
    counts: Counter[str] = Counter()
    for size in range(3, 6):
        for index in range(max(0, len(padded) - size + 1)):
            counts[padded[index:index + size]] += 1
    return counts


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-min(value, 709.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(value, -709.0))
    return z / (1.0 + z)


@dataclass(frozen=True)
class Tier2Result:
    decision: str
    score: float | None
    tier_triggered: str
    reason: str
    model_hash: str
    class_label: str
    latency_ms: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision, "score": self.score,
            "tier_triggered": self.tier_triggered, "reason": self.reason,
            "model_hash": self.model_hash, "class_label": self.class_label,
            "latency_ms": round(self.latency_ms, 3),
        }


@dataclass(frozen=True)
class _ModelSnapshot:
    vocabulary: tuple[str, ...]
    idf: tuple[float, ...]
    weights: tuple[float, ...]
    bias: float
    model_hash: str
    canonical_payload: str
    index: Mapping[str, int]


def _parse_artifact(path: str | Path) -> _ModelSnapshot:
    model_path = Path(path)
    content = model_path.read_bytes()
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ValueError("model artifact exceeds size limit")
    raw = json.loads(content.decode("utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("model artifact root must be an object")
    required = {"schema_version", "algorithm", "thresholds", "vocabulary", "idf", "weights", "bias", "model_hash"}
    if set(raw) != required:
        raise ValueError("model artifact schema mismatch")
    if raw["schema_version"] != 1 or raw["algorithm"] != ALGORITHM:
        raise ValueError("unsupported model schema or algorithm")
    thresholds = raw["thresholds"]
    if thresholds != {"allow_below": 0.35, "review_at_or_above": 0.70}:
        raise ValueError("model thresholds must be exactly 0.35 and 0.70")
    vocab, idf, weights = raw["vocabulary"], raw["idf"], raw["weights"]
    if (not isinstance(vocab, list) or not isinstance(idf, list) or not isinstance(weights, list)
            or len(vocab) > MAX_VOCABULARY or len(vocab) != len(idf) or len(vocab) != len(weights)
            or any(not isinstance(x, str) or not 3 <= len(x) <= 5 for x in vocab)
            or len(set(vocab)) != len(vocab)):
        raise ValueError("invalid model vocabulary or weight dimensions")
    if not all(isinstance(x, (int, float)) and math.isfinite(float(x)) for x in idf + weights):
        raise ValueError("model contains non-finite weights")
    if any(float(x) <= 0 for x in idf):
        raise ValueError("IDF values must be positive")
    bias = raw["bias"]
    if not isinstance(bias, (int, float)) or not math.isfinite(float(bias)):
        raise ValueError("model bias must be finite")
    supplied_hash = raw["model_hash"]
    if not isinstance(supplied_hash, str) or len(supplied_hash) != 64:
        raise ValueError("model_hash must be a SHA-256 hex digest")
    body = {key: raw[key] for key in raw if key != "model_hash"}
    canonical = _canonical(body)
    expected_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(supplied_hash, expected_hash):
        raise ValueError("model artifact hash mismatch")
    return _ModelSnapshot(tuple(vocab), tuple(float(x) for x in idf), tuple(float(x) for x in weights),
                          float(bias), supplied_hash, canonical,
                          MappingProxyType({feature: i for i, feature in enumerate(vocab)}))


def _snapshot_valid(snapshot: _ModelSnapshot | None) -> bool:
    if snapshot is None:
        return False
    try:
        body = json.loads(snapshot.canonical_payload)
        digest = hashlib.sha256(snapshot.canonical_payload.encode("utf-8")).hexdigest()
        raw_hash = snapshot.model_hash
        if not hmac.compare_digest(digest, raw_hash):
            return False
        # Reuse full schema validation rather than trusting cached object fields.
        rebuilt = dict(body)
        rebuilt["model_hash"] = raw_hash
        tmp_bytes = _canonical(rebuilt).encode("utf-8")
        parsed = _parse_bytes(tmp_bytes)
        return parsed.model_hash == snapshot.model_hash
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return False


def _parse_bytes(content: bytes) -> _ModelSnapshot:
    """Validate canonical bytes without creating a temporary artifact file."""
    raw = json.loads(content.decode("utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("model artifact root must be an object")
    required = {"schema_version", "algorithm", "thresholds", "vocabulary", "idf", "weights", "bias", "model_hash"}
    if set(raw) != required or raw["schema_version"] != 1 or raw["algorithm"] != ALGORITHM:
        raise ValueError("model schema mismatch")
    if raw["thresholds"] != {"allow_below": 0.35, "review_at_or_above": 0.70}:
        raise ValueError("threshold mismatch")
    vocab, idf, weights = raw["vocabulary"], raw["idf"], raw["weights"]
    if not isinstance(vocab, list) or not isinstance(idf, list) or not isinstance(weights, list):
        raise ValueError("model arrays are required")
    if len(vocab) > MAX_VOCABULARY or len(vocab) != len(idf) or len(vocab) != len(weights):
        raise ValueError("model dimensions invalid")
    if any(not isinstance(x, str) or not 3 <= len(x) <= 5 for x in vocab) or len(set(vocab)) != len(vocab):
        raise ValueError("model vocabulary invalid")
    if not all(isinstance(x, (int, float)) and math.isfinite(float(x)) for x in idf + weights):
        raise ValueError("model weights invalid")
    if any(float(x) <= 0 for x in idf):
        raise ValueError("model IDF invalid")
    if not isinstance(raw["bias"], (int, float)) or not math.isfinite(float(raw["bias"])):
        raise ValueError("model bias invalid")
    body = {key: raw[key] for key in raw if key != "model_hash"}
    canonical = _canonical(body)
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if not isinstance(raw["model_hash"], str) or not hmac.compare_digest(raw["model_hash"], expected):
        raise ValueError("model artifact hash mismatch")
    return _ModelSnapshot(tuple(vocab), tuple(float(x) for x in idf), tuple(float(x) for x in weights),
                          float(raw["bias"]), raw["model_hash"], canonical,
                          MappingProxyType({feature: i for i, feature in enumerate(vocab)}))


class Tier2LinearFallback:
    """L2-regularized char TF-IDF logistic inference with guarded snapshots."""

    def __init__(self, path: str | Path, timeout_ms: float = 50.0) -> None:
        self.path = Path(path)
        self.timeout_ms = max(0.0, float(timeout_ms))
        self._lock = RLock()
        self._active: _ModelSnapshot | None = None
        self._previous_valid_snapshot: _ModelSnapshot | None = None
        self._unavailable = "tier2_unavailable"
        self.reload(self.path, initial=True)

    @property
    def model_hash(self) -> str:
        with self._lock:
            return self._active.model_hash if self._active else ""

    @property
    def available(self) -> bool:
        with self._lock:
            return self._active is not None and _snapshot_valid(self._active)

    def reload(self, path: str | Path | None = None, *, initial: bool = False) -> bool:
        candidate_path = Path(path) if path is not None else self.path
        try:
            candidate = _parse_artifact(candidate_path)
        except Exception:
            with self._lock:
                self._unavailable = "tier2_unavailable"
            return False
        with self._lock:
            if not _snapshot_valid(candidate):
                self._unavailable = "tier2_unavailable"
                return False
            if self._active is not None:
                self._previous_valid_snapshot = self._active
            self._active = candidate
            self.path = candidate_path
            self._unavailable = ""
            return True

    def rollback(self) -> bool:
        with self._lock:
            previous = self._previous_valid_snapshot
            if previous is None or not _snapshot_valid(previous):
                return False
            self._previous_valid_snapshot = self._active
            self._active = previous
            self._unavailable = ""
            return True

    def _fail_closed(self, started: float) -> Tier2Result:
        return Tier2Result("REVIEW", None, "FAIL_CLOSED", "tier2_unavailable", self.model_hash, "unknown",
                           (time.perf_counter() - started) * 1000)

    def evaluate(self, redacted_text: str) -> Tier2Result:
        """Return advisory decision; any load, scoring, or timeout error reviews."""
        started = time.perf_counter()
        with self._lock:
            model = self._active
        # Active snapshots are schema/hash-validated before swap and immutable;
        # full revalidation is reserved for explicit availability/rollback checks.
        if not isinstance(redacted_text, str) or model is None:
            return self._fail_closed(started)
        try:
            counts = _char_counts(redacted_text)
            total = sum(counts.values())
            score_sum = model.bias
            norm_sq = 0.0
            index = model.index
            sparse: list[tuple[int, float]] = []
            if total:
                for feature, count in counts.items():
                    position = index.get(feature)
                    if position is not None:
                        value = (count / total) * model.idf[position]
                        sparse.append((position, value))
                        norm_sq += value * value
            norm = math.sqrt(norm_sq) or 1.0
            for position, value in sparse:
                score_sum += model.weights[position] * (value / norm)
            score = _sigmoid(score_sum)
        except Exception:
            return self._fail_closed(started)
        elapsed = (time.perf_counter() - started) * 1000
        if elapsed > self.timeout_ms:
            return self._fail_closed(started)
        label = "risk" if score >= 0.5 else "safe"
        if score >= 0.70:
            return Tier2Result("REVIEW", score, "HIGH_SCORE", "tier2_risk_alert", model.model_hash, label, elapsed)
        if score >= 0.35:
            return Tier2Result("REVIEW", score, "UNCERTAIN", "tier2_uncertain", model.model_hash, label, elapsed)
        return Tier2Result("ALLOW", score, "SCORED", "", model.model_hash, label, elapsed)
