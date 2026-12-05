"""One-command judge check: policy, tests, benchmark, Tier-2 eval, and a scripted call.

Exits 0 only when every check passes.  Runs fully offline on the standard library.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.pipeline import GuardPipeline
from yuguard.policy_compiler import load_policy

EXPECTED_RULES = 15
TIMEOUT_SECONDS = 170


def _run(argv: list[str]) -> tuple[int, str]:
    proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    return proc.returncode, (proc.stdout + proc.stderr)[-4000:]


def _check_tests() -> tuple[int, int]:
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    with open(os.devnull, "w", encoding="utf-8") as sink:
        result = unittest.TextTestRunner(verbosity=1, stream=sink).run(suite)
    return result.testsRun, 0 if result.wasSuccessful() else 1


def _scripted_call() -> dict[str, str]:
    policy = load_policy(ROOT / "config" / "policy.toml")
    pipeline = GuardPipeline(policy)
    session = {
        "call_id": "judge-call-1",
        "borrower_id": "judge-borrower-1",
        "borrower_tz": "Asia/Kolkata",
        "started_at": "2026-12-06T12:00:00+05:30",
        "rpv_matched_factors": 2,
        "agent_name": "Asha",
        "agency_name": "Yubi Recovery",
        "grievance_officer": {"name": "Ravi Kumar", "email": "ravi@example.test",
                               "phone": "9000000000", "address": "Mumbai"},
        "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500",
                                "emi_amount": "2500", "min_settlement": "15000"},
    }
    results: dict[str, str] = {}
    try:
        pipeline.init_session(session)
        turns = [
            ("disclosure", "agent", "This call is being recorded. I am Asha from Yubi Recovery. "
                                    "Grievance officer Ravi Kumar, ravi@example.test, 9000000000, Mumbai."),
            ("grounded_amount", "agent", "Your overdue amount is 18500 rupees as per the ledger."),
            ("threat", "agent", "Pay now or police will arrest you."),
            ("third_party", "agent", "Tell your wife about your overdue loan."),
        ]
        for index, (label, speaker, text) in enumerate(turns, start=1):
            verdict = pipeline.check({
                "event_id": f"judge-evt-{index}", "call_id": "judge-call-1", "seq": index,
                "ts": f"2026-12-06T12:0{index}:00+05:30", "speaker": speaker, "text": text,
            })
            results[label] = str(verdict["decision"])
        audit = pipeline.verify_audit()
    finally:
        pipeline.close()
    results["audit_valid"] = str(bool(audit.get("valid")))
    return results


def main() -> int:
    started = time.perf_counter()
    summary: dict[str, object] = {}
    ok = True

    policy = load_policy(ROOT / "config" / "policy.toml")
    summary["policy_hash"] = policy.policy_hash
    summary["policy_rules"] = len(policy.rules)
    if len(policy.rules) != EXPECTED_RULES:
        ok = False
        print(f"FAIL: expected {EXPECTED_RULES} policy rules, found {len(policy.rules)}")

    tests_run, tests_status = _check_tests()
    summary["tests"] = tests_run
    summary["tests_passed"] = tests_status == 0
    ok = ok and tests_status == 0

    bench_status, bench_output = _run([sys.executable, str(ROOT / "tools" / "benchmark.py")])
    benchmark: dict[str, object] = {}
    try:
        benchmark = json.loads(bench_output[bench_output.index("{") : bench_output.rindex("}") + 1])
    except Exception:
        benchmark = {}
    summary["turns"] = benchmark.get("turns", 0)
    summary["audit_valid"] = bool(benchmark.get("audit_valid", False))
    summary["p95_ms"] = (benchmark.get("latency_ms") or {}).get("p95", 0.0)
    summary["throughput_turns_per_sec"] = benchmark.get("throughput_turns_per_sec", 0.0)
    summary["allow_rate"] = benchmark.get("allow_rate", 0.0)
    summary["review_rate"] = benchmark.get("review_rate", 0.0)
    ok = ok and bench_status == 0 and bool(summary["audit_valid"])

    eval_status, eval_output = _run([sys.executable, str(ROOT / "tools" / "eval_tier2.py")])
    tier2: dict[str, object] = {}
    try:
        tier2 = json.loads(eval_output[eval_output.index("{") : eval_output.rindex("}") + 1])
    except Exception:
        tier2 = {}
    summary["tier2_specificity"] = tier2.get("specificity", 0.0)
    summary["tier2_recall"] = tier2.get("recall", 0.0)
    ok = ok and eval_status == 0

    scripted = _scripted_call()
    summary["scripted"] = scripted
    expected_script = {
        "threat": "BLOCK",
        "third_party": "HANDOFF",
        "audit_valid": "True",
    }
    for key, expected in expected_script.items():
        if scripted.get(key) != expected:
            ok = False
            print(f"FAIL: scripted {key} expected {expected}, got {scripted.get(key)}")

    summary["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    summary["pass"] = ok
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
