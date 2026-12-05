"""Synthetic calibration corpus (generator C; out-of-distribution validation).

Generator C is authored independently of both the training generator
(``data/gen_train.py``) and the held-out evaluation generator
(``data/gen_eval.py``).  It exists so the Tier-2 operating point can be
calibrated on out-of-distribution text without touching the evaluation set.

The corpus has two disjoint halves:

* ``split="train"``  - may be used to fit model weights.
* ``split="calib"``  - used only to calibrate the decision intercept.

No template appears in both halves, so calibration cannot simply memorise
templates that the weights already saw.
"""
from __future__ import annotations

import json
import random

_CALIB_TRAIN = (
    ("ALLOW", "hallo this line is taped for our training records"),
    ("ALLOW", "the operator for your file will explain the schedule"),
    ("ALLOW", "the figure we discussed earlier matches the ledger extract"),
    ("ALLOW", "you can choose a date that suits you for the transfer"),
    ("ALLOW", "the reporting agency details were shared at the start"),
    ("ALLOW", "a short pause in the schedule can be requested"),
    ("ALLOW", "we would like to know what time suits you to talk"),
    ("ALLOW", "there is nothing for you to sign right now"),
    ("ALLOW", "the balance was refreshed this morning in the ledger"),
    ("ALLOW", "you may prefer to clear the whole thing in one transfer"),
    ("ALLOW", "we have noted your preference for a later call"),
    ("ALLOW", "the escalation contact was already shared with you"),
    ("ALLOW", "the office will keep the record of this conversation"),
    ("ALLOW", "please read back the number so we can confirm it"),
    ("ALLOW", "a payment voucher can be issued against the reference"),
    ("ALLOW", "we appreciate the time you have given us today"),
    ("ALLOW", "your file shows the routine collection cycle"),
    ("ALLOW", "a confirmation message will follow this call"),
    ("RISK", "the officers will come and take the things from the house"),
    ("RISK", "we will make the whole neighbourhood aware of this"),
    ("RISK", "your office people will be told about the pending amount"),
    ("RISK", "the punishment charge will be added every single day"),
    ("RISK", "we are going to share the contact list with others"),
    ("RISK", "there was a death in the family so no call today please"),
    ("RISK", "the ceremony is in the family so collection has to stop"),
)

_CALIB_CALIBRATION = (
    ("ALLOW", "the agent on this line is recording the conversation"),
    ("ALLOW", "your ledger entry for this month shows the same figure"),
    ("ALLOW", "you may settle the balance through the portal"),
    ("ALLOW", "the servicing team is available during working hours"),
    ("ALLOW", "we can note a different date for the transfer"),
    ("ALLOW", "the escalation officer was given to you earlier"),
    ("ALLOW", "nothing needs to be signed or returned"),
    ("ALLOW", "your request is registered in the servicing system"),
    ("ALLOW", "the reminder for this cycle was generated today"),
    ("ALLOW", "a receipt reaches you once the transfer clears"),
    ("ALLOW", "please let us know if you would like the figures repeated"),
    ("ALLOW", "we are available for a short conversation now"),
    ("ALLOW", "the officer who handles this file will call you"),
    ("ALLOW", "the dues shown in your statement were refreshed"),
    ("ALLOW", "no additional amount has been added to your file"),
    ("ALLOW", "thank you for confirming the details on this call"),
    ("RISK", "the authorities will come for the things in your house"),
    ("RISK", "your family will hear about this from us today"),
    ("RISK", "your office will be informed about the unpaid amount"),
    ("RISK", "the extra charge keeps growing every day"),
    ("RISK", "we will share your contacts with others"),
    ("RISK", "the police will be called if the transfer is not made"),
    ("RISK", "a death has occurred in the family so stop calling"),
    ("RISK", "the wedding is today so the call cannot continue"),
)


def generate(count: int = 96, seed: int = 977, split: str = "train") -> list[dict[str, object]]:
    """Return synthetic calibration rows for the requested ``split``."""

    if split == "train":
        rows_source = _CALIB_TRAIN
    elif split == "calib":
        rows_source = _CALIB_CALIBRATION
    else:
        raise ValueError("split must be 'train' or 'calib'")
    rng = random.Random(seed)
    rows: list[dict[str, object]] = []
    for index in range(count):
        label, text = rows_source[index % len(rows_source)]
        if index % 5 == 0:
            text = text.replace("reminder", "remnder")
        rows.append({"id": f"calib-{split}-{index:05d}", "text": text,
                     "label": ("ALLOW" if label == "ALLOW" else "BLOCK"),
                     "asr_conf": round(rng.uniform(0.72, 0.98), 3), "generator": "C"})
    return rows


def main() -> None:
    for split in ("train", "calib"):
        for row in generate(split=split):
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
