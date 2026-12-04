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

The package is split into `schemas`, `normalizer`, `pii`, `amounts`, `ledger_math`, `classify`, `policy_compiler`, `monitors`, `fsm`, `borrower_state`, `audit_ledger`, `stats`, and `pipeline`. The API adapter is isolated in `yuguard.api`; core modules do not import HTTP code. The default runtime uses only Python 3.12 standard-library modules.

## Policy compilation and monitor semantics

`config/policy.toml` contains 14 invariant entries and detector regexes. The compiler validates rule identifiers, predicate kinds, severities, enforcement decisions and provenance fields, then hashes canonical JSON. RBI-sourced rules require a paragraph citation; lender-policy and engineering rules require a rationale. The provenance test checks citations against the RBI extract. A policy is either compiled in full or rejected.

Monitor predicates are bounded and deterministic: `not_before`, `requires_all`, `within_window`, `contains_span`, `amount_in_set`, `count_at_most` and `always_false`. Evaluation is linear in the number of configured rules per event. Predicate errors yield a `REVIEW` violation rather than a permissive result.

## State and audit

Call facts are monotonic within a process and protected by a per-call re-entrant lock. Borrower attempts and contact preferences are stored in SQLite. Audit appends serialize through one writer lock; each row hash covers the prior hash and canonical row payload. Hourly Merkle roots are recomputed from the bucket's leaves and checked during verification. SQLite is configured for WAL and `synchronous=FULL`.

## Privacy boundary

The classifier masks PII before returning text to the pipeline. The pipeline passes only masked text to the audit ledger. Synthetic test fixtures verify Aadhaar masking and absence of the raw identifier from audit rows. This prototype does not claim a complete privacy threat model; operational identifiers and retention policy still require deployment-specific review.

## Explicit limits / next work

The current implementation is a single-process prototype. It does not yet implement startup chain refusal, persistent call/FSM state recovery, gap buffering, a complete right-party-verification workflow, policy snapshot hot-reload, L2 model, offline adjudicator, batch/event dossier/SSE/tamper-demo routes, full structured metrics, benchmark, or frozen commit. A 40-row hand-authored golden scenario corpus is present, but only schema/count validation runs; expected verdicts are not yet end-to-end evaluated. Independent synthetic train/eval generators, token-Jaccard and 5-gram overlap audit, word-count tool, and a basic GitHub Actions workflow are present; this does not replace external evaluation. The HTTP surface is intentionally smaller than the approved target. Those omissions are recorded here rather than hidden behind a production-readiness claim.
