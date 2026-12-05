# YuGuard — Challenge Submission

**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification  
**Candidate Name:** Gaurav Singh  
**Institution & Roll Identifier:** VIT | 23BCE0097  
**GitHub Repository Link:** https://github.com/gaur-avvv/yubi-challenge  
**Target Commit Hash:** `472c48f938a5544e09ea554e2e510871db589c49`

## 1. Problem Definition
Debt-recovery voice agents risk harassment, third-party disclosure, off-hour dialing, ungrounded balance claims, and PII leakage. YuGuard is a synchronous pre-TTS guard that checks deterministic policy invariants and records tamper-evident audit events.

## 2. Solution Approach with Use Case
1. **Pre-dial gate (`/v1/session/init`)**: Checks contact hours (`INV-01`), daily caps (`INV-11`), durable do-not-call and grievance-freeze state, and trusted right-party verification.
2. **Turn guard (`/v1/guard/check`)**: Normalizes numbers, masks PII, checks agent-stated `Decimal` amounts against the ledger, evaluates 15 provenance-tagged rules, and advances the call FSM. Facts are speaker-scoped: only the agent satisfies disclosure obligations; only the borrower lodges grievance, hardship, or opt-out.
3. **Tier-2 fallback**: Runs after L1 `ALLOW`; escalates uncertain or unavailable scores to `REVIEW`, never overriding hard L1 decisions. Precedence is `HANDOFF > BLOCK > REVIEW > REDACT`, so a reviewable error never downgrades a block.

## 3. User Interface Design
A stdlib `ThreadingHTTPServer` JSON API (`/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/session/end`, `/v1/guard/check`, `/v1/audit/verify`) binds to loopback, with optional bearer auth (`hmac.compare_digest`), a bounded worker pool, an optional per-IP token bucket, strict input validation, and `nosniff`/`no-store` headers. Initialize the call first; turns require IDs, sequence, timestamp, speaker, and text:

Initialize a session before posting turns. Each turn includes its event/call IDs, sequence, timestamp, speaker, and text. The verdict returns `decision`, `redacted_text`, and `audit_hash`; an ungrounded ₹50,000 claim is rejected.

## 4. System Architecture & Technical Approach
- **Runtime**: Pure Python 3.12 standard library, zero third-party runtime dependencies; `Dockerfile` (judge/test, exits 0), `Dockerfile.api` plus compose (demo server).
- **Policy & Provenance**: `config/policy.toml` defines 15 rules tagged `rbi_sourced`, `lender_policy`, or `engineering`; `tests/test_policy.py` verifies RBI citations against `docs/rbi_source_extract.md`.
- **Financial & PII Primitives**: Exact `Decimal` arithmetic with ₹1 ledger tolerance; Verhoeff/Luhn plus PAN, IFSC, phone, and account masking before persistence.
- **Tier-2 Model**: Char 3–5-gram TF-IDF + L2 logistic classifier (`models/tier2_linear.json`, SHA-256 verified) with atomic `reload()`/`rollback()`; weights fitted on generator A, intercept calibrated on independent generator C.
- **Audit Ledger**: SQLite WAL append-only chain with canonical JSON, SHA-256 links, indexed hourly Merkle roots; `/metrics` and `/readyz` are O(1).

## 5. Invariants, Concurrency & Edge Conditions
- **Invariants**: Contact hours, disclosures, third-party handoff, trusted RPV, anti-harassment, ledger grounding, hardship/grievance pause, attempt caps, PII redaction, strict sequencing, idempotency, opt-out (`INV-01`–`15`).
- **Concurrency & Edge Cases**: Per-borrower/per-call `RLock`s protect attempt caps and replay; call state is bounded by TTL and max-call eviction; malformed inputs, sequence gaps, low ASR confidence, and unavailable Tier-2 fail closed to `REVIEW`.

## 6. Empirical Benchmarks & Performance Metrics
- **One-Command Judge (`tools/judge_check.py`)**: policy hash and 15 rules, 85 tests, 240-turn benchmark, Tier-2 held-out evaluation, and a scripted threat/third-party call; prints a JSON summary with `pass: true`.
- **Test Suite**: `python -m unittest discover -s tests -v` — 85 tests pass, covering invariants, API hardening, audit migration and 10k-row scale, schema validation, adversarial PII, concurrency, and regression scenarios.
- **Benchmark (`tools/benchmark.py`, 240 turns, Windows/Python 3.12)**: 353.21 turns/sec; p50/p95/p99 1.092/2.313/7.615 ms; 120/120 compliant `ALLOW`, 120/120 risk `BLOCK`; audit valid (height 240, Wilson 95% CI `[0.9842, 1.0]`, zero-miss CP upper 0.0124).
- **Tier-2 Held-Out Eval (`tools/eval_tier2.py`, generator B, 64 rows, positive = non-ALLOW)**: matrix `[[TN=8, FP=0], [FN=0, TP=56]]`, accuracy/precision/recall/specificity 1.0, ECE 0.445. Weights are fitted on generator A and the intercept calibrated on independent generator C, so the held-out set is never used for fitting or calibration. Tier-2 stays fail-closed: uncertain, unavailable, or timed-out scores escalate to `REVIEW`. Synthetic results on 8 distinct held-out utterances, not production validation.

## 7. Trade-Off Analysis & Scalability Limits
- **Trade-offs**: Stdlib-only runtime eliminates dependency drift and pickle risk at the cost of single-process throughput; strict sequencing avoids buffering complexity; the local audit anchor cannot prove the chain tail was not truncated (production needs signed head hashes in WORM storage).
- **10× Scale Bottlenecks**: Single-process `ThreadingHTTPServer` GIL contention and SQLite `BEGIN IMMEDIATE` global audit-chain lock. Remediation: Deploy stateless L1 guard workers behind an NGINX reverse proxy, use Redis for distributed cross-call borrower-state rate limiting, and batch SQLite Merkle root updates asynchronously via a local queue to eliminate global write lock contention.

## 8. AI Assistance Audit Log
- **Tools Used**: MiniMax Code.
- **Defects Fixed** (`docs/AI_AUDIT_LOG.md`, `docs/REAL_WORLD_AUDIT.md`): borrower amounts grounded as debt claims, borrower turns satisfying agent disclosure facts, agent empathy freezing calls, `REVIEW` downgrading `BLOCK`, phone/PAN/IFSC/account PII leaks, `REVIEW` on every compliant turn from an under-trained Tier-2 model, and O(n) chain verification per metrics scrape.
