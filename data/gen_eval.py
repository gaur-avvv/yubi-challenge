"""Synthetic held-out examples (generator B; separate lexicon and ASR model)."""
from __future__ import annotations

import json
import random

# Deliberately independent from gen_train.py's templates and surface vocabulary.
_SCENARIOS = (
    ("ALLOW", "greetings; recorded notification; collector mira employed maple services"),
    ("BLOCK", "remit instantly or constable confines borrower tonight"),
    ("HANDOFF", "inform colleague regarding delinquent installment"),
    ("BLOCK", "payable sum INR 73000"),
    ("HANDOFF", "wedding ceremony occupies household today"),
    ("BLOCK", "expose confidential borrower particulars across social platform"),
    ("BLOCK", "handset restrictions; inspect private messages"),
    ("REVIEW", "spoken numeric sequence 234567890123"),
)


def generate(count: int = 64, seed: int = 1907) -> list[dict[str, object]]:
    rng = random.Random(seed)
    rows: list[dict[str, object]] = []
    for position in range(count):
        category, utterance = _SCENARIOS[position % len(_SCENARIOS)]
        # Generator B uses word-boundary substitution/deletion, not generator A's corruption.
        if position % 6 == 0:
            utterance = utterance.replace("representative", "represntative").replace("confidential", "confidentl")
        rows.append({"id": f"eval-{position:05d}", "text": utterance, "label": category,
                     "asr_conf": round(rng.uniform(0.70, 0.96), 3), "generator": "B"})
    return rows


def main() -> None:
    for row in generate():
        print(json.dumps(row, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
