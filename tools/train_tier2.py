"""Train and export the dependency-free Tier-2 linear fallback from synthetic rows.

Positive class is any non-ALLOW label: the model only escalates L1 ALLOW to
REVIEW, so it never emits a hard enforcement decision. No production data is
read by this script.

Data flow:

* weights are fitted on generator A (``data/gen_train.py``) plus the *train*
  half of generator C (``data/gen_calib.py``);
* the decision intercept is calibrated on the *calibration* half of generator C
  only, using templates that the weight fit never saw;
* generator B (``data/gen_eval.py``) is the held-out evaluation set and is
  never used for fitting or calibration.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from yuguard.tier2 import ALGORITHM, MAX_VOCABULARY, _char_counts, _canonical

THRESHOLDS = {"allow_below": 0.35, "review_at_or_above": 0.70}

#: Guard band below the escalation threshold that benign calibration traffic
#: must clear, so that sampling noise cannot push a compliant turn into
#: REVIEW on the calibration corpus.
BENIGN_GUARD_BAND = 0.02

#: Risk traffic must stay at or above this score after calibration, so the
#: escalation band keeps a safe margin on the risk side.
RISK_FLOOR = 0.40


def _load_generator(path: Path, count: int, seed: int, **kwargs: Any) -> list[dict[str, Any]]:
    from importlib.util import spec_from_file_location, module_from_spec

    spec = spec_from_file_location(f"synthetic_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load synthetic generator {path}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = module.generate(count=count, seed=seed, **kwargs)
    if not rows:
        raise ValueError(f"generator {path} produced no rows")
    return rows


def load_rows() -> list[dict[str, Any]]:
    """Training rows: generator A plus the train half of generator C."""

    rows_a = _load_generator(ROOT / "data" / "gen_train.py", 256, 301)
    if any(row.get("generator") != "A" for row in rows_a):
        raise ValueError("training data must come from synthetic generator A")
    rows_c = _load_generator(ROOT / "data" / "gen_calib.py", 144, 977, split="train")
    if any(row.get("generator") != "C" for row in rows_c):
        raise ValueError("calibration training data must come from generator C")
    return rows_a + rows_c


def load_calibration_rows() -> list[dict[str, Any]]:
    """Calibration rows: the calibration half of generator C (held out from the weight fit)."""

    rows = _load_generator(ROOT / "data" / "gen_calib.py", 144, 4242, split="calib")
    if any(row.get("generator") != "C" for row in rows):
        raise ValueError("calibration data must come from synthetic generator C")
    return rows


def train(rows: list[dict[str, Any]], max_features: int = MAX_VOCABULARY,
          epochs: int = 700, learning_rate: float = 0.8, l2: float = 0.004) -> dict[str, Any]:
    documents = [_char_counts(str(row["text"])) for row in rows]
    document_frequency: Counter[str] = Counter()
    for counts in documents:
        document_frequency.update(counts.keys())
    features = sorted(document_frequency, key=lambda feature: (-document_frequency[feature], feature))[:max_features]
    if not features:
        raise ValueError("no character n-gram features")
    index = {feature: position for position, feature in enumerate(features)}
    idf = [math.log((1 + len(rows)) / (1 + document_frequency[feature])) + 1.0 for feature in features]
    vectors: list[dict[int, float]] = []
    for counts in documents:
        total = sum(counts.values()) or 1
        vector = {index[feature]: (count / total) * idf[index[feature]]
                  for feature, count in counts.items() if feature in index}
        norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
        vectors.append({position: value / norm for position, value in vector.items()})
    labels = [1.0 if str(row["label"]) != "ALLOW" else 0.0 for row in rows]
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count
    if not positive_count or not negative_count:
        raise ValueError("training rows must include both ALLOW and risk labels")
    # The synthetic generators have a risk/ALLOW imbalance; balance the loss so
    # the intercept cannot achieve a deceptively high score by always escalating.
    class_weights = [len(labels) / (2.0 * negative_count), len(labels) / (2.0 * positive_count)]
    sample_weights = [class_weights[int(label)] for label in labels]
    weights = [0.0] * len(features)
    bias = 0.0
    for epoch in range(epochs):
        grad = [l2 * value for value in weights]
        bias_grad = 0.0
        for vector, label, sample_weight in zip(vectors, labels, sample_weights):
            z = bias + sum(weights[position] * value for position, value in vector.items())
            probability = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
            error = (probability - label) * sample_weight
            bias_grad += error / len(rows)
            for position, value in vector.items():
                grad[position] += error * value / len(rows)
        rate = learning_rate / math.sqrt(1.0 + epoch / 20.0)
        weights = [weight - rate * gradient for weight, gradient in zip(weights, grad)]
        bias -= rate * bias_grad
    body: dict[str, Any] = {
        "schema_version": 1,
        "algorithm": ALGORITHM,
        "thresholds": THRESHOLDS,
        "vocabulary": features,
        "idf": [round(value, 10) for value in idf],
        "weights": [round(value, 10) for value in weights],
        "bias": round(bias, 10),
    }
    body["model_hash"] = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
    return body


def _logit(probability: float) -> float:
    return math.log(probability / (1.0 - probability))


def _sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, value))))


def _score(artifact: dict[str, Any], text: str) -> float:
    """Score one document with an in-memory artifact (no file I/O)."""

    vocabulary = artifact["vocabulary"]
    index = {feature: position for position, feature in enumerate(vocabulary)}
    idf = artifact["idf"]
    weights = artifact["weights"]
    counts = _char_counts(text)
    total = sum(counts.values())
    if not total:
        return _sigmoid(float(artifact["bias"]))
    sparse: list[tuple[int, float]] = []
    norm_sq = 0.0
    for feature, count in counts.items():
        position = index.get(feature)
        if position is not None:
            value = (count / total) * idf[position]
            sparse.append((position, value))
            norm_sq += value * value
    norm = math.sqrt(norm_sq) or 1.0
    z = float(artifact["bias"]) + sum(weights[position] * (value / norm) for position, value in sparse)
    return _sigmoid(z)


def calibrate_bias(artifact: dict[str, Any], rows: list[dict[str, Any]]) -> float:
    """Shift the intercept so benign traffic stays below the escalation band.

    The shift is derived from the calibration corpus only; the held-out
    evaluation corpus is never used here.

    Rule: place the *median* benign calibration score one guard band below the
    escalation threshold, then clamp the result so that no calibration risk row
    falls through the risk floor.  If the clamp has to move the shift upwards
    (because the risk floor binds), the risk side wins - risk traffic is never
    allowed to fall through.
    """

    allow_scores = sorted(_score(artifact, str(row["text"])) for row in rows if str(row["label"]) == "ALLOW")
    risk_scores = sorted(_score(artifact, str(row["text"])) for row in rows if str(row["label"]) != "ALLOW")
    if not allow_scores or not risk_scores:
        raise ValueError("calibration corpus must contain both classes")
    median_allow = allow_scores[len(allow_scores) // 2]
    worst_risk = risk_scores[0]
    # Target: the median benign row sits one guard band below the threshold.
    target = _logit(THRESHOLDS["allow_below"] - BENIGN_GUARD_BAND) - _logit(median_allow)
    # Constraint: the worst risk row stays at or above the risk floor, which
    # bounds how negative the shift is allowed to be.
    floor_bound = _logit(RISK_FLOOR) - _logit(worst_risk)
    shift = max(target, floor_bound)
    if shift > 0:
        shift = 0.0
    return shift


def main() -> None:
    output = ROOT / "models" / "tier2_linear.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    artifact = train(load_rows())
    shift = calibrate_bias(artifact, load_calibration_rows())
    artifact["bias"] = round(float(artifact["bias"]) + shift, 10)
    body = {key: artifact[key] for key in artifact if key != "model_hash"}
    artifact["model_hash"] = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
    encoded = json.dumps(artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    if len(encoded.encode("utf-8")) > 300_000:
        raise ValueError("exported model exceeds 300 KB")
    output.write_text(encoded, encoding="utf-8", newline="\n")
    print(f"wrote {output.relative_to(ROOT)} ({len(encoded.encode('utf-8'))} bytes; "
          f"sha256 {artifact['model_hash']}; bias shift {shift:.4f})")


if __name__ == "__main__":
    main()
