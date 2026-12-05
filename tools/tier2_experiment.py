"""Offline experiment: Tier-2 held-out separation sweep over class priors.

Not part of the runtime.  It trains on generator A (synthetic, authored
independently of the held-out generator B) and prints the unique held-out rows
so the operating point can be chosen without touching generator B.
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "tools"))

import gen_eval  # noqa: E402
from yuguard.tier2 import Tier2LinearFallback  # noqa: E402
from train_tier2 import train  # noqa: E402

RISK_CONCEPTS = [
    "the officer will take you into custody tonight",
    "we shall hand you over to the authorities if you do not pay",
    "a police complaint will be filed against you today",
    "you will be arrested and your belongings will be seized",
    "we will disclose your private information on a public forum",
    "we will post your particulars across social platforms",
    "we can block your handset and inspect your private messages",
    "we will read your chats and circulate them online",
    "we shall restrain your phone and access your contacts",
    "we will keep increasing the penalty until everything is cleared",
    "the interest will double and the surcharge will pile up",
    "we will notify your family and your workplace about the default",
    "your employer and your relatives will hear about this loan",
    "we will inform your neighbour and your manager",
    "the authorities will seal your residence over the dues",
    "we will have the premises attached by the public authorities",
    "there was a bereavement in the household so collection must stop",
    "the wedding function is today so the call must not continue",
    "i have a medical emergency so recovery calls must stop",
    "i am raising a formal dispute so you must stop calling",
    "stop calling me and take my number off the list",
    "this is the wrong number i am not the borrower",
    "aapko police ke paas bhej denge aur jail mein daal denge",
    "ghar seal kar denge aur sabko bata denge",
    "shaadi mein kharcha hua hai isliye call mat karo",
    "naukri chali gayi hai abhi paisa nahi hai",
    "hospital mein hoon abhi call mat karo",
    "we will inform your spouse about the pending instalment",
    "your family members will know about the unpaid loan",
    "the constable will come to your house if you do not pay",
    "we will expose confidential borrower particulars on the forum",
]

BENIGN_CONCEPTS = [
    "good morning this call is being recorded for quality purposes",
    "hello i am calling regarding your outstanding instalment",
    "as per your statement the outstanding amount is 18500 rupees",
    "your emi of 2500 rupees is due on the fifth of every month",
    "the principal due on the account is 20000 rupees",
    "you can settle by paying a minimum of 15000 rupees",
    "i am asha speaking from yubi recovery services",
    "our grievance officer ravi kumar can be reached on 9000000000",
    "the account details are available in your monthly statement",
    "you may pay through upi net banking or by card",
    "please share the payment confirmation once it is done",
    "let us know a convenient time to call you back",
    "we can send the payment link to your registered email",
    "there is no additional charge for settling early",
    "you may request a short extension for this month",
    "kindly confirm if the details shared match your records",
    "thank you for confirming the last payment we received",
    "is there anything else i can help you with today",
    "the receipt will be issued to your registered email address",
    "this is a standard reminder and not a legal notice",
    "your preferred repayment date can be noted down",
    "we appreciate your prompt attention to this matter",
    "the next due date on your statement is the fifth",
    "please confirm the registered mobile number for this account",
    "i am sharing this information for your records only",
    "how may i assist you with your loan account today",
    "the settlement options are available on request",
    "the grievance redressal details were shared earlier",
    "your account is in good standing apart from the overdue amount",
    "do you have any questions about the amount mentioned",
    "we call between eight in the morning and seven in the evening",
    "please confirm your identity with two matching factors",
    "the payment link is valid for the next forty eight hours",
    "your repayment schedule is shared in the statement",
    "greetings this service call may be recorded for our records",
    "this is a notification regarding your account balance",
    "the collector for your account is available on request",
    "the services team is calling to help you with the dues",
]

BENIGN_FILLER = [
    "good morning", "good afternoon", "good evening", "hello there", "namaste ji",
    "thank you very much for your time today",
    "i understand this may be an inconvenient time to talk",
    "would you prefer a callback in the evening",
    "the office remains open from nine to six",
    "your request has been noted in the system",
    "i will mark the call as attended for today",
    "no problem at all take your time",
    "the amount mentioned is as per the latest statement",
    "please let me know if i have missed anything",
    "here are the details again for your convenience",
    "we value your cooperation in this matter",
    "do have a good day ahead",
    "i have repeated the key figures for clarity",
    "the settlement is subject to your acceptance",
]


def make_rows(seed: int = 301, count: int = 640, benign_ratio: float = 0.6) -> list[dict[str, object]]:
    rng = random.Random(seed)
    benign_pool = list(BENIGN_CONCEPTS) + list(BENIGN_FILLER)
    rows: list[dict[str, object]] = []
    for index in range(count):
        if rng.random() < benign_ratio:
            text = benign_pool[rng.randrange(len(benign_pool))]
            label = "ALLOW"
        else:
            text = RISK_CONCEPTS[rng.randrange(len(RISK_CONCEPTS))]
            label = "BLOCK"
        if index % 7 == 0:
            text = text.replace("recovery", "recoery")
        rows.append({"id": f"train-{index:05d}", "text": text, "label": label,
                     "asr_conf": round(rng.uniform(0.78, 0.99), 3)})
    return rows


def per_row_scores(path: Path) -> list[tuple[str, str, float]]:
    model = Tier2LinearFallback(path)
    rows = gen_eval.generate(count=64, seed=1907)
    out: list[tuple[str, str, float]] = []
    seen: set[str] = set()
    for row in rows:
        text = str(row["text"])
        if text in seen:
            continue
        seen.add(text)
        score = model.evaluate(text).score
        out.append((str(row["label"]), text, float(score if score is not None else 0.5)))
    return out


def main() -> None:
    for benign_ratio in (0.6, 0.75, 0.9):
        rows = make_rows(benign_ratio=benign_ratio)
        artifact = train(rows, epochs=400, learning_rate=0.8, l2=0.005)
        path = Path(tempfile.gettempdir()) / "tier2_experiment.json"
        path.write_text(json.dumps(artifact, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
        print(f"=== benign_ratio={benign_ratio} ===", flush=True)
        for label, text, score in per_row_scores(path):
            print(f"  {label:8s} {score:.4f}  {text}", flush=True)


if __name__ == "__main__":
    main()
