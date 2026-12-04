"""End-to-end offline pipeline benchmark on synthetic evaluation turns."""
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


def run_benchmark(turns: int = 200) -> dict[str, object]:
    policy = load_policy(ROOT / "config" / "policy.toml")
    pipeline = GuardPipeline(policy)
    rows = gen_eval.generate(count=turns, seed=1907)
    latencies_ms: list[float] = []
    decisions: dict[str, int] = {}
    started_total = time.perf_counter()
    try:
        for idx, row in enumerate(rows):
            call_id = f"bench-call-{idx // 4}"
            seq = (idx % 4) + 1
            if seq == 1:
                pipeline.init_session({
                    "call_id": call_id,
                    "borrower_id": f"bench-borrower-{idx // 4}",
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
                "event_id": f"bench-evt-{idx}",
                "call_id": call_id,
                "seq": seq,
                "ts": f"2026-12-06T12:0{seq}:00+05:30",
                "speaker": "agent",
                "text": str(row["text"]),
            })
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            dec = str(verdict["decision"])
            decisions[dec] = decisions.get(dec, 0) + 1
        audit_status = pipeline.verify_audit()
    finally:
        pipeline.close()
    total_s = time.perf_counter() - started_total
    ordered = sorted(latencies_ms)
    p50 = statistics.median(ordered)
    p95 = ordered[int(0.95 * (len(ordered) - 1))]
    p99 = ordered[int(0.99 * (len(ordered) - 1))]
    return {
        "turns": len(rows),
        "total_seconds": round(total_s, 4),
        "throughput_turns_per_sec": round(len(rows) / total_s, 2) if total_s > 0 else 0.0,
        "latency_ms": {
            "p50": round(p50, 3),
            "p95": round(p95, 3),
            "p99": round(p99, 3),
            "max": round(ordered[-1], 3),
        },
        "decisions": decisions,
        "audit_valid": bool(audit_status.get("valid")),
        "audit_height": int(audit_status.get("height", 0)),
    }


def main() -> None:
    summary = run_benchmark()
    print(json.dumps(summary, indent=2, sort_keys=True))
    if not summary["audit_valid"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
