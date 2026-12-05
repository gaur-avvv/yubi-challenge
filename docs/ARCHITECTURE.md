# YuGuard architecture (current implementation)

## Turn path

```text
TurnEvent
  → normalize spoken numbers / Unicode
  → detect and mask identifiers
  → classify spans, facts and currency amounts
  → evaluate compiled policy predicates + ledger grounding
  → choose ALLOW / REDACT / BLOCK / HANDOFF / REVIEW
  → update call FSM
  → append redacted audit row (SQLite WAL, SHA-256 chain, hourly Merkle root)
```

The package is split into `schemas`, `normalizer`, `pii`, `amounts`, `ledger_math`, `classify`, `policy_compiler`, `monitors`, `fsm`, `borrower_state`, `audit_ledger`, `stats`, `tier2`, and `pipeline`. The API adapter is isolated in `yuguard.api`; core modules do not import HTTP code. The default runtime uses only Python 3.12 standard-library modules.

## Speaker-scoped facts and decision precedence

Facts are scoped by role. Disclosure facts (`recording_notice_given`, `identity_disclosed`, `agency_disclosed`, `grievance_officer_full_disclosed`, `grievance_officer_reference`) are produced only by agent turns, so a borrower can never satisfy the agent's disclosure obligations. Likewise `grievance_lodged`, `hardship_flagged`, and `opt_out` are set only by the borrower's own intent; an agent mentioning a grievance officer or a medical emergency is disclosure or empathy, not a borrower fact.

Ledger grounding is agent-only: only amounts stated by the agent are checked against the permissible ledger set, so a borrower's counter-offer ("I can only pay 5000") is extracted for display but never blocked for grounding.

Decisions are resolved in the order `HANDOFF > BLOCK > REVIEW > REDACT`. A `REVIEW` (for example a monitor evaluation error) can therefore never downgrade a `BLOCK` or a `HANDOFF`. Tier-2 is advisory: it runs only after L1 returns `ALLOW` and can only escalate `ALLOW` to `REVIEW`.

## Terminal states and durable borrower state

`HANDOFF` is terminal for a call: later turns return `HANDOFF` with reason `call_already_terminal` and are still audited. Durable state lives in SQLite (`borrower_state`): daily attempt counts (pruned to a 7-day window), no-contact windows, `dnd` (set by an opt-out) and `grievance_lodged`. Session initialization reads that state and denies the dial with an explicit reason (`DND`, `GRIEVANCE_FREEZE`, `ATTEMPT_CAP`, `NO_CONTACT_WINDOW`, `OUTSIDE_CONTACT_HOURS`, `POLICY_REVIEW`).

In-process call state is bounded: `YUGUARD_MAX_CALLS` caps the number of live calls and `YUGUARD_CALL_TTL_SECONDS` evicts idle calls, so memory does not grow with traffic. `POST /v1/session/end` evicts a call deterministically.

## Policy compilation and monitor semantics

`config/policy.toml` contains 15 invariant entries and detector regexes. The compiler validates rule identifiers, predicate kinds, severities, enforcement decisions and provenance fields, then hashes canonical JSON. RBI-sourced rules require a paragraph citation; lender-policy and engineering rules require a rationale. The provenance test checks citations against the RBI extract. A policy is either compiled in full or rejected.

Monitor predicates are bounded and deterministic: `not_before`, `requires_all`, `within_window`, `contains_span`, `amount_in_set`, `count_at_most` and `always_false`. Evaluation is linear in the number of configured rules per event. Predicate errors yield a `REVIEW` violation rather than a permissive result.

## State and audit

Call facts are monotonic within a process and protected by a per-call re-entrant lock. Borrower attempts and contact preferences are stored in SQLite. Audit appends serialize through one writer lock; each row hash covers the prior hash and canonical row payload. Hourly Merkle roots are maintained with an in-memory frontier stack, so an append costs O(log n) hashes rather than re-reading the whole bucket. Rows written before the `hour_bucket` column existed are backfilled from their timestamp at startup without rewriting the hashed payload, and their roots are rebuilt lazily during verification. SQLite is configured for WAL, `synchronous=FULL` and a busy timeout.

Audit reads are split by cost: `height()` and `head_hash()` are O(1) and back `/metrics` and `/readyz`, while the full chain walk is reserved for `/v1/audit/verify`. The `hour_bucket` column is indexed, so Merkle refreshes touch one bucket rather than the whole table. Verification results are cached for 30 seconds and invalidated on append.

**Local-anchor limitation.** The chain is tamper-evident against an offline editor who cannot rewrite the whole ledger, but a local attacker with write access to the SQLite file can truncate the tail and recompute the chain. Production needs the head hash signed or exported to WORM storage; this prototype does not claim that.

## Privacy boundary

The classifier masks PII before returning text to the pipeline. The pipeline passes only masked text to the audit ledger. Synthetic test fixtures verify Aadhaar, PAN, IFSC, Indian phone and context-bound account-number masking, and absence of the raw identifier from audit rows. This prototype does not claim a complete privacy threat model; operational identifiers and retention policy still require deployment-specific review. `YUGUARD_PII_SALT` must be set to a secret value in production — the default salt is a local-development convenience only.

## API surface

`http.server.ThreadingHTTPServer` with a bounded worker semaphore, `hmac.compare_digest` bearer-token comparison, a request timeout, `nosniff`/`no-store` response headers, and loopback-only binding when no API key is configured. A saturated worker pool drains the bounded request and returns `503` without spawning a thread, and an optional per-IP token bucket (`YUGUARD_RATE_LIMIT_PER_MINUTE`) returns `429` with `Retry-After`. Routes: `/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/session/end`, `/v1/guard/check`, `/v1/audit/verify`, `/v1/metrics`.

Inbound contracts reject empty `event_id`/`call_id`/`text`, non-positive sequence numbers, negative or non-finite ledger values, booleans in numeric fields, and an attempt cap that is not a positive integer. The pipeline further clamps `max_attempts_per_day` to the policy ceiling, so a caller can tighten but never raise the compliance limit.

## Explicit limits / next work

The current implementation is a single-process prototype. It includes `PolicySnapshotManager` and `Tier2LinearFallback` with atomic `reload()`/`rollback()`, `tools/benchmark.py`, `tools/eval_tier2.py`, `tools/judge_check.py`, `Dockerfile` (judge/test image), `Dockerfile.api` plus `docker-compose.yml` (demo server), and 85 automated tests (including real-world scenarios, schema validation, adversarial Unicode/PII, concurrency, ledger migration and 10k-row audit-scale coverage). It does not yet implement startup chain refusal, persistent call/FSM state recovery across restarts, gap buffering or a trusted resync route, SSE, a persistent dossier, or production-corpus evaluation. A 40-row hand-authored golden scenario corpus is present and format-checked. Independent synthetic train/eval generators, token-Jaccard and 5-gram overlap audit, word-count tool, and GitHub Actions CI are present; this does not replace external evaluation. Those omissions are recorded here rather than hidden behind a production-readiness claim.
