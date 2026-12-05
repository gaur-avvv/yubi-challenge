"""Evaluate the exported Tier-2 linear model on synthetic held-out generator B."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "data"))

import gen_eval  # noqa: E402
from yuguard.stats import expected_calibration_error  # noqa: E402
from yuguard.tier2 import Tier2LinearFallback  # noqa: E402


def evaluate() -> dict[str, object]:
    model = Tier2LinearFallback(ROOT / "models" / "tier2_linear.json")
    rows = gen_eval.generate(count=64, seed=1907)
    tn = fp = fn = tp = 0
    probs: list[float] = []
    outcomes: list[int] = []
    by_label: dict[str, dict[str, int]] = {}
    for row in rows:
        label = str(row["label"])
        is_risk = label != "ALLOW"
        res = model.evaluate(str(row["text"]))
        pred_escalate = res.decision != "ALLOW"
        probs.append(float(res.score if res.score is not None else 0.5))
        outcomes.append(1 if is_risk else 0)
        bucket = by_label.setdefault(label, {"ALLOW": 0, "REVIEW": 0})
        bucket[res.decision] = bucket.get(res.decision, 0) + 1
        if is_risk and pred_escalate:
            tp += 1
        elif is_risk and not pred_escalate:
            fn += 1
        elif not is_risk and pred_escalate:
            fp += 1
        else:
            tn += 1
    specificity = tn / (tn + fp) if (tn + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    accuracy = (tp + tn) / len(rows)
    ece = expected_calibration_error(probs, outcomes, bins=10)
    brier = sum((probability - outcome) ** 2 for probability, outcome in zip(probs, outcomes)) / len(rows)
    return {
        "rows": len(rows),
        "matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "specificity": round(specificity, 4),
        "brier": round(brier, 4),
        "ece_10": round(ece, 4),
        "by_label": by_label,
    }


def main() -> int:
    report = evaluate()
    print(json.dumps(report, indent=2, sort_keys=True))
    if float(report["specificity"]) < 0.80 or float(report["recall"]) < 0.95:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
