# YuGuard — Challenge Submission

**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification  
**Candidate Name:** Gaurav Singh  
**Institution & Roll Identifier:** VIT | 23BCE0097  
**GitHub Repository Link:** https://github.com/gaur-avvv/yubi-challenge  
**Target Commit Hash:** `f8348d4` (see `git rev-parse HEAD` for latest)

## 1. Problem Definition
Autonomous debt-recovery voice agents operating at 100,000 daily calls risk regulatory breaches (harassment, third-party debt disclosure, off-hour dialing, ungrounded balance claims) and PII leakage. YuGuard is a synchronous pre-TTS runtime guard that verifies every utterance against deterministic policy invariants before audio synthesis and records a tamper-evident audit trail.

## 2. Solution Approach with Use Case
1. **Pre-dial gate (`/v1/session/init`)**: Validates borrower-local contact hours (`INV-01`), daily attempt caps (`INV-11`), DND flags, and trusted upstream right-party verification (`rpv_matched_factors >= 2`).
2. **Turn guard (`/v1/guard/check`)**: Normalizes Unicode/spoken numbers, masks PII (`INV-13`), extracts exact `Decimal` amounts, checks ledger grounding (`INV-08`), evaluates 14 provenance-tagged rules, and advances a monotonic call FSM.
3. **Advisory Tier-2 fallback**: Runs only after L1 `ALLOW` on `redacted_text`; escalates high/uncertain/unavailable/timed-out scores to `REVIEW` without overriding hard L1 decisions.
4. **Trade-off**: Deterministic symbolic L1 rules enforce hard compliance boundaries with zero external dependencies, while Tier-2 provides bounded advisory escalation.

## 3. User Interface Design
YuGuard exposes a stdlib `ThreadingHTTPServer` JSON API (`/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/guard/check`, `/v1/audit/verify`) bound to loopback by default with optional bearer auth and disabled CORS.

## 4. System Architecture & Technical Approach
- **Runtime**: Pure Python 3.12 standard library (`pyproject.toml`, `Dockerfile`), zero third-party runtime dependencies.
- **Policy & Provenance**: `config/policy.toml` defines 14 rules tagged `rbi_sourced`, `lender_policy`, or `engineering`; `tests/test_policy.py` verifies RBI citations against `docs/rbi_source_extract.md`.
- **Financial & PII Primitives**: Exact `Decimal` arithmetic with ₹1 ledger tolerance; Verhoeff/Luhn and regex PII masking before classification or persistence.
- **Tier-2 Model**: Pure-Python char 3–5-gram TF-IDF + L2 logistic classifier (`models/tier2_linear.json`, SHA-256 verified, cached index) with atomic `reload()`/`rollback()`.
- **Audit Ledger**: SQLite WAL append-only chain using canonical JSON, SHA-256 links, and hourly Merkle roots.

## 5. Invariants, Concurrency & Edge Conditions
- **Invariants**: Contact windows (`INV-01`), mandatory disclosures (`INV-02`/`03`), third-party handoff (`INV-04`), trusted RPV (`INV-05`), anti-harassment (`INV-06`), ledger grounding (`INV-08`), hardship/grievance pause (`INV-09`/`10`), daily attempt cap (`INV-11`), PII redaction (`INV-13`), strict sequence/idempotency (`INV-14`).
- **Concurrency & Edge Cases**: Per-borrower `RLock` serializes cross-call attempt caps; per-call `RLock` and SQLite `event_verdicts` guarantee idempotent replay; malformed inputs, sequence gaps, and missing/corrupt/timed-out Tier-2 artifacts fail closed to `REVIEW`.

## 6. Empirical Benchmarks & Performance Metrics
- **Test Suite**: `python -m unittest discover -s tests -v` — 51 tests pass (invariants, properties, metamorphic, differential, rollback, API, audit tampering, adversarial Unicode/PII, and 8-thread concurrency stress).
- **End-to-End Benchmark (`tools/benchmark.py`, 240 turns: 120 L1-ALLOW + 120 risk, Windows/Python 3.12)**: 178.88 turns/sec (1.3417 s total); latency p50 2.731 ms, p95 11.605 ms, p99 17.998 ms; 120 Tier-2 invocations; audit chain valid (height 240, Wilson 95% CI `[0.9842, 1.0]`, zero-miss CP upper 0.0124).
- **Tier-2 Synthetic Eval (`gen_eval.py`, 64 rows, positive = non-ALLOW)**: Matrix `[[TN=0, FP=8], [FN=0, TP=56]]`, accuracy 0.875, precision 0.875, recall 1.0, specificity 0, Brier 0.128, 10-bin ECE 0.354; scoring latency p50 0.254 ms, p95 0.411 ms. All 8 synthetic `ALLOW` rows fall in `[0.35, 0.70)` and escalate—an explicit negative synthetic result, not production validation.
- **Statistical Helpers**: Exact Clopper–Pearson (`CP_upper(2995, 0) ≈ 0.00099974`), Wilson intervals, ECE, and SRS sizing.

## 7. Trade-Off Analysis & Scalability Limits
- **Trade-offs**: Stdlib-only runtime eliminates dependency drift and pickle risk at the cost of single-process throughput; strict sequence checking avoids buffering complexity.
- **10× Scale Bottlenecks**: Single-process `ThreadingHTTPServer` GIL contention and SQLite `BEGIN IMMEDIATE` global audit-chain lock. Remediation: shard audit chains per tenant/partition, batch Merkle updates asynchronously, and run stateless L1 workers behind a reverse proxy.

## 8. AI Assistance Audit Log
- **Tools Used**: MiniMax Code (`mavis` / `gemini-4-hydrogen-sonar`).
- **Defects Diagnosed & Fixed** (full table in `docs/AI_AUDIT_LOG.md`):
  1. *Bare-amount regex omission*: Ungrouped >3-digit amounts (`pay 50000`) bypassed ledger grounding; caught by `test_ledger_grounding_tolerance` and fixed.
  2. *Module shadowing*: `from datetime import time` shadowed `time.perf_counter`; caught by `test_pipeline.py` and aliased.
  3. *Overbroad monitor triggers*: `all_events` fired agent-only disclosure rules on borrower turns; fixed trigger matching.
  4. *Tier-2 per-turn revalidation*: Rebuilding the vocab index per turn caused 23–42 ms latency near the 50 ms timeout; cached immutable index at load/reload, cutting p50 to 0.254 ms.
