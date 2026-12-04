"""Train and export the dependency-free Tier-2 linear fallback from synthetic rows.

Positive class is any non-ALLOW label: the model only escalates L1 ALLOW to
REVIEW, so it never emits a hard enforcement decision. No production data is
read by this script.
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


def load_rows() -> list[dict[str, Any]]:
    from importlib.util import spec_from_file_location, module_from_spec

    spec = spec_from_file_location("synthetic_train", ROOT / "data" / "gen_train.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load synthetic training generator")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = module.generate(count=256, seed=301)
    if not rows or any(row.get("generator") != "A" for row in rows):
        raise ValueError("training data must come from synthetic generator A")
    return rows


def train(rows: list[dict[str, Any]], max_features: int = MAX_VOCABULARY,
          epochs: int = 180, learning_rate: float = 0.35, l2: float = 0.02) -> dict[str, Any]:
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
    # The synthetic generator has a 7:1 risk/ALLOW ratio; balance the loss so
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


def main() -> None:
    output = ROOT / "models" / "tier2_linear.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    artifact = train(load_rows())
    encoded = json.dumps(artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    if len(encoded.encode("utf-8")) > 300_000:
        raise ValueError("exported model exceeds 300 KB")
    output.write_text(encoded, encoding="utf-8")
    print(f"wrote {output.relative_to(ROOT)} ({len(encoded.encode('utf-8'))} bytes; sha256 {artifact['model_hash']})")


if __name__ == "__main__":
    main()
