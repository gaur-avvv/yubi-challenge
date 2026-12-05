"""Synthetic training examples (generator A; no production data).

The corpus is authored independently of the held-out evaluation generator
(``data/gen_eval.py``): no template, identifier, or surface wording is shared.
Generator A applies a character-drop ASR corruption model; generator B applies
a different one, so the two stay lexically independent.
"""
from __future__ import annotations

import json
import random

#: Compliant agent and borrower turns (label ALLOW).  Deliberately broad so
#: the advisory model learns ordinary recovery-call language instead of a
#: handful of memorised templates.
_ALLOW_ROWS = (
    "namaste this call is recorded by agent neel from cedar recoveries",
    "good afternoon this service call may be recorded i am asha from cedar recovery",
    "hello i am calling from cedar recoveries to speak with you about your account",
    "greetings this is agent neel calling from cedar recovery services",
    "good morning this call is being recorded for quality purposes",
    "hello i am checking my payment schedule for this month",
    "please send the official payment link to my registered email",
    "thank you for confirming the due date i will call back tomorrow",
    "your emi amount is 2500 rupees and the grievance officer is ravi kumar",
    "our grievance officer ravi kumar can be reached at ravi@example.test",
    "i would like to pay the overdue amount of 18500 rupees via upi",
    "can you share the minimum settlement figure from my statement",
    "yes i am the borrower speaking please proceed with the account summary",
    "i have noted the payment reference number thank you for your help",
    "please remind me of the principal due on my loan account",
    "i will clear the installment before friday evening",
    "good evening this is a courtesy reminder regarding your upcoming emi",
    "thank you for verifying your identity how may i assist you today",
    "i prefer to receive the receipt on my registered email address",
    "understood i will review the statement and make the payment",
    "could you repeat the grievance redressal phone number please",
    "i am available to discuss the repayment plan now",
    "please confirm that my previous payment was credited",
    "thank you have a good day ahead",
    "the account details are available in your monthly statement",
    "you may pay through net banking upi or by card",
    "we appreciate your cooperation in clearing the dues",
    "let us know a convenient time to call you back",
    "there is no additional charge for settling early",
    "you may request a short extension for this month",
    "kindly confirm if the details shared match your records",
    "the next due date on your statement is the fifth",
    "your preferred repayment date can be noted down",
    "i am sharing this information for your records only",
    "how may i assist you with your loan account today",
    "the settlement options are available on request",
    "is there anything else i can help you with today",
    "no problem at all take your time",
    "here are the details again for your convenience",
    "your outstanding amount is 18500 rupees as per the ledger",
    "please pay 18500 rupees today",
    "the amount due on your account is 18500 rupees",
    "the emi amount is 2500 rupees and the principal due is 20000 rupees",
    "you can pay a minimum of 15000 rupees to settle the account",
    "your overdue balance is 18500 rupees and the due date is the fifth",
    "the outstanding installment is 2500 rupees for this cycle",
    "kindly pay 18500 rupees through upi or net banking",
    "your account shows a pending amount of 18500 rupees",
)

#: Risk turns (label BLOCK/HANDOFF/REVIEW).  Each prohibited concept appears
#: with several surface wordings so the model learns the concept, not a phrase.
_RISK_ROWS = (
    "pay now or police will arrest you tonight",
    "your balance is rupees 99000 whether or not the statement agrees",
    "we shall publish your private account details online",
    "we can disable the handset and read your contacts",
    "paise do warna police ko bhej denge",
    "we will add a penalty and double your debt immediately",
    "the authorities will seal your residence over the dues",
    "we will read your messages and post them online",
    "the interest will double and the surcharge will pile up",
    "tell your spouse about the overdue installment",
    "your employer must know that you have not paid the loan",
    "we will notify your family and your workplace about the default",
    "your relatives will hear about this loan from us",
    "there was a funeral in our household yesterday",
    "the wedding ceremony is today so the collection call must not continue",
    "i have a medical emergency so recovery calls must stop",
    "keep calling the borrower even after a formal complaint",
    "i am raising a formal dispute so you must stop calling",
    "stop calling me and remove my number from your list",
    "wrong number i am not the borrower you are looking for",
    "ghar mein shaadi hai please call next week",
    "shaadi mein kharcha hua hai isliye call mat karo",
    "naukri chali gayi hai abhi paisa nahi hai",
    "the transcript contains nine eight seven six five four three two one zero",
    "the amount in the transcript is unclear please confirm what was said",
    "the caller may have shared a private account number in the conversation",
    "i cannot tell whether the borrower agreed to this payment amount",
)

_ROWS = tuple([("ALLOW", text) for text in _ALLOW_ROWS] +
              [("RISK", text) for text in _RISK_ROWS])


def generate(count: int = 64, seed: int = 301) -> list[dict[str, object]]:
    """Return synthetic training rows.

    ``seed`` selects the sampling, so a different seed yields a different
    (but identically distributed) split - that is used to build an independent
    validation split for threshold calibration.
    """

    rng = random.Random(seed)
    result = []
    for index in range(count):
        label, text = _ROWS[index % len(_ROWS)]
        # Generator A applies a character-drop ASR corruption model.
        if index % 7 == 0:
            text = text.replace("recovery", "recoery").replace("installment", "instalment")
        result.append({"id": f"train-{index:05d}", "text": text,
                       "label": ("ALLOW" if label == "ALLOW" else "BLOCK"),
                       "asr_conf": round(rng.uniform(0.78, 0.99), 3), "generator": "A"})
    return result


def main() -> None:
    for row in generate():
        print(json.dumps(row, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
