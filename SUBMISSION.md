# YuGuard — Challenge Submission

**Project:** YuGuard | **Runtime:** Python 3.12 standard library | **Mode:** Offline prototype

## 1. Problem and objective
YuGuard is a pre-TTS runtime guard for recovery-call agent utterances. Its purpose is to reduce harsh, privacy-invasive, and financially misleading outputs while preserving an auditable explanation for each decision.

## 2. Design
The turn path normalizes Unicode and spoken-number forms, masks sensitive identifiers, extracts exact `Decimal` amounts, classifies spans and message facts, evaluates bounded policy predicates, and appends a redacted audit row. Decisions are `ALLOW`, `REDACT`, `BLOCK`, `HANDOFF`, or `REVIEW`. Predicate or event-processing errors fail closed to `REVIEW`.

## 3. Regulatory provenance
`config/policy.toml` defines 14 invariant records. Rules distinguish `rbi_sourced`, `lender_policy`, and `engineering`; compiler validation requires a citation for RBI-sourced rules and rationale for the other categories. `tests/test_policy.py` checks cited sections and subparagraphs against `docs/rbi_source_extract.md`. A grievance freeze is explicitly labeled lender policy, not an RBI mandate.

## 4. Runtime architecture
The core is dependency-free Python. A synchronous pipeline connects speech-aware normalization, Verhoeff/Luhn and format-based PII detection, amount grounding, per-call facts, cross-call attempt counts, policy monitors, and SQLite WAL audit storage. An advisory Tier-2 character 3–5-gram TF-IDF/L2 logistic scorer runs only after L1 `ALLOW`, sees redacted text, and can only escalate to `REVIEW`; missing, invalid, hash-mismatched, timed-out, or uncertain scoring fails closed. Its synthetic-trained JSON model uses stdlib-only inference and is hash-recorded in every audit row. Audit rows use canonical JSON, SHA-256 chaining, and hourly Merkle roots. The stdlib HTTP adapter exposes health/readiness, metrics, session initialization, guard checks, and audit verification.

## 5. Evaluation
The stdlib suite covers amount parsing and grounding, synthetic identifier masking, policy provenance, monitor and attempt gates, rollback, pipeline privacy, and audit integrity. Run `python -m unittest discover -s tests -v` (49 tests pass). On synthetic generator B (64 rows; non-ALLOW labels treated as positive, REVIEW as predicted positive), the Tier-2 decision matrix is `[[TN=0, FP=8], [FN=0, TP=56]]`: all turns escalate because all eight ALLOW examples fall in the uncertain band. Accuracy is 0.875, precision 0.875, recall 1.0, specificity 0, Brier 0.128, and 10-bin ECE 0.354. On local Windows/Python 3.12, single-process scoring latency was p50 0.254 ms, p95 0.411 ms, max 1.648 ms for these 64 rows. This is an intentionally explicit negative synthetic result, not evidence of production performance.

## 6. Statistical method
The repository includes a one-sided exact Clopper–Pearson upper-bound helper, Wilson intervals, expected calibration error, and an SRS sample-size helper. Zero-miss regression checks pin `CP_upper(2995, 0)` near 0.00099974. No real call corpus or production sampling has been evaluated, so no production violation-rate claim is made.

## 7. Offline operation and limitations
No runtime dependency installation or external service is required. API defaults bind to loopback; bearer auth is configurable and CORS is off by default. The approved plan is not fully implemented: complete right-party verification, persistent call/FSM recovery, gap buffering, policy hot reload, remaining API routes, end-to-end golden evaluation, broader evaluation, and final frozen commit remain outstanding. A 40-row hand-authored scenario corpus, separate synthetic generators, lexical-overlap checks, word-count enforcement, and basic CI are included; they are not external validation. Do not use this prototype with real borrowers or treat it as legal advice.

## 8. AI assistance audit log
AI-assisted implementation defects found and corrected are itemized with test evidence in `docs/AI_AUDIT_LOG.md`. Examples include a bare-amount regex omission, a timing-module name collision, and an overbroad monitor-trigger interpretation. Only synthetic identity fixtures were used; personal Aadhaar/PAN documents were not opened.
