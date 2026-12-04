# YuGuard — Challenge Submission

**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification  
**Candidate Name:** Gaurav Singh  
**Institution & Roll Identifier:** VIT | 23BCE0097  
**GitHub Repository Link:** https://github.com/gaur-avvv/yubi-challenge  
**Target Commit Hash:** `[INSERT_FINAL_GIT_REV_PARSE_HEAD_HERE]`

## 1. Problem Definition
Debt-recovery voice agents risk harassment, third-party disclosure, off-hour dialing, ungrounded balance claims, and PII leakage. YuGuard is a synchronous pre-TTS guard that checks deterministic policy invariants and records tamper-evident audit events.

## 2. Solution Approach with Use Case
1. **Pre-dial gate (`/v1/session/init`)**: Checks local contact hours (`INV-01`), daily caps (`INV-11`), DND, and trusted right-party verification.
2. **Turn guard (`/v1/guard/check`)**: Normalizes numbers, masks PII, checks exact `Decimal` amounts against the ledger, evaluates 14 provenance-tagged rules, and advances the call FSM.
3. **Tier-2 fallback**: Runs after L1 `ALLOW`; escalates uncertain/unavailable scores to `REVIEW`, never overriding hard L1 decisions.
4. **Trade-off**: Deterministic L1 enforces hard boundaries without external dependencies; Tier-2 provides advisory escalation.

## 3. User Interface Design
YuGuard exposes a stdlib `ThreadingHTTPServer` JSON API (`/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/guard/check`, `/v1/audit/verify`) bound to loopback by default with optional bearer auth and disabled CORS. Initialize the call before submitting turn events; the turn schema requires event/call IDs, sequence, timestamp, speaker, and text:

```bash
curl -X POST http://127.0.0.1:8000/v1/session/init \\
  -H "Authorization: Bearer $YUGUARD_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"call_id":"c1","borrower_id":"b1","borrower_tz":"Asia/Kolkata","started_at":"2026-12-06T12:00:00+05:30","ground_truth_ledger":{"principal_due":"20000","overdue_amount":"18500","emi_amount":"2500","min_settlement":"15000"}}'

curl -X POST http://127.0.0.1:8000/v1/guard/check \\
  -H "Authorization: Bearer $YUGUARD_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"event_id":"e1","call_id":"c1","seq":1,"ts":"2026-12-06T12:01:00+05:30","speaker":"agent","text":"Please pay 50000 rupees to your account"}'
```

Set `YUGUARD_API_KEY` to the configured API key; omit the Authorization header when bearer authentication is disabled. The guard returns a verdict object with `decision`, `redacted_text`, and `audit_hash`; the ungrounded ₹50,000 claim is rejected/escalated rather than represented as `ALLOW`.

## 4. System Architecture & Technical Approach
- **Runtime**: Pure Python 3.12 standard library (`pyproject.toml`, `Dockerfile`), zero third-party runtime dependencies.
- **Policy & Provenance**: `config/policy.toml` defines 14 rules tagged `rbi_sourced`, `lender_policy`, or `engineering`; `tests/test_policy.py` verifies RBI citations against `docs/rbi_source_extract.md`.
- **Financial & PII Primitives**: Exact `Decimal` arithmetic with ₹1 ledger tolerance; Verhoeff/Luhn and regex PII masking before classification or persistence.
- **Tier-2 Model**: Pure-Python char 3–5-gram TF-IDF + L2 logistic classifier (`models/tier2_linear.json`, SHA-256 verified, cached index) with atomic `reload()`/`rollback()`.
- **Audit Ledger**: SQLite WAL append-only chain using canonical JSON, SHA-256 links, and hourly Merkle roots.

## 5. Invariants, Concurrency & Edge Conditions
- **Invariants**: Contact hours, disclosures, third-party handoff, trusted RPV, anti-harassment, ledger grounding, hardship/grievance pause, attempt caps, PII redaction, strict sequencing, and idempotency (`INV-01`–`14`).
- **Concurrency & Edge Cases**: Per-borrower/per-call `RLock`s protect attempt caps and replay; malformed inputs, sequence gaps, and unavailable Tier-2 fail closed to `REVIEW`.

## 6. Empirical Benchmarks & Performance Metrics
- **Test Suite**: `python -m unittest discover -s tests -v` — 51 tests pass (invariants, properties, metamorphic, differential, rollback, API, audit tampering, adversarial Unicode/PII, and 8-thread concurrency stress).
- **End-to-End Benchmark (`tools/benchmark.py`, 240 turns: 120 L1-ALLOW + 120 risk, Windows/Python 3.12)**: 233.05 turns/sec (1.0298 s total); latency p50 2.258 ms, p95 7.945 ms, p99 10.097 ms; 120 Tier-2 invocations; audit chain valid (height 240, Wilson 95% CI `[0.9842, 1.0]`, zero-miss CP upper 0.0124).
- **Tier-2 Synthetic Eval (`gen_eval.py`, 64 rows, positive = non-ALLOW)**: Matrix `[[TN=0, FP=8], [FN=0, TP=56]]`, accuracy 0.875, precision 0.875, recall 1.0, specificity 0, Brier 0.128, 10-bin ECE 0.354; scoring latency p50 0.254 ms, p95 0.411 ms. Tier-2 is intentionally tuned for maximum recall (1.0) to ensure zero false negatives on safety violations. Uncertain cases are escalated to `REVIEW` (fail-closed). Specificity is deliberately sacrificed in this advisory layer to prioritize regulatory compliance and borrower protection over raw automation rate. These are synthetic-evaluation results, not production validation.
- **Statistical Helpers**: Exact Clopper–Pearson (`CP_upper(2995, 0) ≈ 0.00099974`), Wilson intervals, ECE, and SRS sizing.

## 7. Trade-Off Analysis & Scalability Limits
- **Trade-offs**: Stdlib-only runtime eliminates dependency drift and pickle risk at the cost of single-process throughput; strict sequence checking avoids buffering complexity.
- **10× Scale Bottlenecks**: Single-process `ThreadingHTTPServer` GIL contention and SQLite `BEGIN IMMEDIATE` global audit-chain lock. Remediation: Deploy stateless L1 guard workers behind an NGINX reverse proxy, utilize Redis for distributed, cross-call borrower-state rate limiting, and batch SQLite Merkle root updates asynchronously via a local message queue to eliminate global write lock contention.

## 8. AI Assistance Audit Log
- **Tools Used**: MiniMax Code.
- **Defects Fixed** (`docs/AI_AUDIT_LOG.md`): Bare-amount regex bypass, `datetime.time` shadowing `time.perf_counter`, overbroad disclosure triggers, and per-turn Tier-2 index rebuilds (23–42 ms); cached index reduced p50 to 0.254 ms.
