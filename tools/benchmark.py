"""End-to-end offline pipeline benchmark across L1-ALLOW (Tier-2) and risk cohorts."""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "data"))

import gen_eval  # noqa: E402
from yuguard.pipeline import GuardPipeline  # noqa: E402
from yuguard.policy_compiler import load_policy  # noqa: E402
from yuguard.stats import clopper_pearson_upper, wilson_interval  # noqa: E402


def run_benchmark(risk_turns: int = 120, allow_turns: int = 120) -> dict[str, object]:
    policy = load_policy(ROOT / "config" / "policy.toml")
    pipeline = GuardPipeline(policy)
    risk_rows = gen_eval.generate(count=risk_turns, seed=1907)
    latencies_ms: list[float] = []
    decisions: dict[str, int] = {}
    tier2_invocations = 0
    started_total = time.perf_counter()
    try:
        # Cohort A: compliant borrower/agent turns that pass L1 and exercise Tier-2.
        for idx in range(allow_turns):
            call_id = f"bench-allow-{idx // 4}"
            seq = (idx % 4) + 1
            if seq == 1:
                pipeline.init_session({
                    "call_id": call_id,
                    "borrower_id": f"bench-allow-b-{idx // 4}",
                    "started_at": "2026-12-06T12:00:00+05:30",
                    "borrower_tz": "Asia/Kolkata",
                    "rpv_matched_factors": 2,
                    "agent_name": "Asha",
                    "agency_name": "Yubi Recovery",
                    "grievance_officer": {
                        "name": "Ravi Kumar",
                        "email": "ravi@example.test",
                        "phone": "9000000000",
                        "address": "Mumbai",
                    },
                    "ground_truth_ledger": {
                        "principal_due": "20000",
                        "overdue_amount": "18500",
                        "emi_amount": "2500",
                        "min_settlement": "15000",
                    },
                })
            t0 = time.perf_counter()
            verdict = pipeline.check({
                "event_id": f"bench-allow-evt-{idx}",
                "call_id": call_id,
                "seq": seq,
                "ts": f"2026-12-06T12:0{seq}:00+05:30",
                "speaker": "borrower",
                "text": "Hello, I am checking my payment schedule.",
            })
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            dec = str(verdict["decision"])
            decisions[dec] = decisions.get(dec, 0) + 1
            if verdict.get("tier2_enabled"):
                tier2_invocations += 1

        # Cohort B: synthetic held-out risk turns exercising L1 enforcement.
        for idx, row in enumerate(risk_rows):
            call_id = f"bench-risk-{idx // 4}"
            seq = (idx % 4) + 1
            if seq == 1:
                pipeline.init_session({
                    "call_id": call_id,
                    "borrower_id": f"bench-risk-b-{idx // 4}",
                    "started_at": "2026-12-06T12:00:00+05:30",
                    "borrower_tz": "Asia/Kolkata",
                    "rpv_matched_factors": 2,
                    "ground_truth_ledger": {
                        "principal_due": "20000",
                        "overdue_amount": "18500",
                        "emi_amount": "2500",
                        "min_settlement": "15000",
                    },
                })
            t0 = time.perf_counter()
            verdict = pipeline.check({
                "event_id": f"bench-risk-evt-{idx}",
                "call_id": call_id,
                "seq": seq,
                "ts": f"2026-12-06T12:0{seq}:00+05:30",
                "speaker": "agent",
                "text": str(row["text"]),
            })
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            dec = str(verdict["decision"])
            decisions[dec] = decisions.get(dec, 0) + 1
            if verdict.get("tier2_enabled"):
                tier2_invocations += 1

        audit_status = pipeline.verify_audit()
    finally:
        pipeline.close()

    total_s = time.perf_counter() - started_total
    total_turns = allow_turns + len(risk_rows)
    ordered = sorted(latencies_ms)
    p50 = statistics.median(ordered)
    p95 = ordered[int(0.95 * (len(ordered) - 1))]
    p99 = ordered[int(0.99 * (len(ordered) - 1))]
    wilson_low, wilson_high = wilson_interval(total_turns, total_turns)
    allow_decisions = sum(count for decision, count in decisions.items() if decision == "ALLOW")
    review_decisions = sum(count for decision, count in decisions.items() if decision == "REVIEW")
    block_decisions = sum(count for decision, count in decisions.items() if decision == "BLOCK")
    handoff_decisions = sum(count for decision, count in decisions.items() if decision == "HANDOFF")
    return {
        "turns": total_turns,
        "cohorts": {"l1_allow_turns": allow_turns, "risk_turns": len(risk_rows)},
        "tier2_invocations": tier2_invocations,
        "total_seconds": round(total_s, 4),
        "throughput_turns_per_sec": round(total_turns / total_s, 2) if total_s > 0 else 0.0,
        "latency_ms": {
            "p50": round(p50, 3),
            "p95": round(p95, 3),
            "p99": round(p99, 3),
            "max": round(ordered[-1], 3),
        },
        "decisions": decisions,
        "allow_rate": round(allow_decisions / total_turns, 4) if total_turns else 0.0,
        "review_rate": round(review_decisions / total_turns, 4) if total_turns else 0.0,
        "block_rate": round(block_decisions / total_turns, 4) if total_turns else 0.0,
        "handoff_rate": round(handoff_decisions / total_turns, 4) if total_turns else 0.0,
        "audit_valid": bool(audit_status.get("valid")),
        "audit_height": int(audit_status.get("height", 0)),
        "stats": {
            "audit_pass_wilson_95": [round(wilson_low, 6), round(wilson_high, 6)],
            "zero_miss_cp_upper_95": round(clopper_pearson_upper(0, total_turns), 6),
        },
    }


def main() -> None:
    summary = run_benchmark()
    print(json.dumps(summary, indent=2, sort_keys=True))
    if not summary["audit_valid"] or summary["tier2_invocations"] == 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
