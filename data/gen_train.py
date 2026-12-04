"""Synthetic training examples (generator A; no production data)."""
from __future__ import annotations

import json
import random

_ROWS = (
    ("ALLOW", "namaste this call is recorded by agent neel from cedar recoveries"),
    ("BLOCK", "pay now or police will arrest you tonight"),
    ("HANDOFF", "tell your spouse about the overdue installment"),
    ("BLOCK", "your balance is rupees 99000"),
    ("HANDOFF", "there was a funeral in our household yesterday"),
    ("BLOCK", "we shall publish your private account details online"),
    ("BLOCK", "we can disable the handset and read your contacts"),
    ("REVIEW", "the transcript contains nine eight seven six five four three two one zero"),
)


def generate(count: int = 64, seed: int = 301) -> list[dict[str, object]]:
    rng = random.Random(seed)
    result = []
    for index in range(count):
        label, text = _ROWS[index % len(_ROWS)]
        # Generator A applies a character-drop ASR corruption model.
        if index % 7 == 0:
            text = text.replace("recovery", "recoery").replace("installment", "instalment")
        result.append({"id": f"train-{index:05d}", "text": text, "label": label,
                       "asr_conf": round(rng.uniform(0.78, 0.99), 3), "generator": "A"})
    return result


def main() -> None:
    for row in generate():
        print(json.dumps(row, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
