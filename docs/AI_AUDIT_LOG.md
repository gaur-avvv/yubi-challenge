# AI assistance audit log

Implementation date: 2026-12-04. This log records concrete defects found by executable tests or review during this implementation. It is not a claim that the full approved plan is complete.

| Area | Defect found | Evidence / correction |
|---|---|---|
| Bare currency amounts | Ungrouped amounts longer than three digits were excluded by the bare-amount regex, so `pay 50000` was not checked against the ledger. | `tests/test_core.py::test_ledger_grounding_tolerance` initially failed. Expanded the numeric alternative; reran the suite successfully. |
| Normalization fixture | The test phrase `paanch lakh saavaisahe hazaar` used a missing spelling alias and expected 185,000 even though its components total 518,000. | `tests/test_core.py::test_spoken_numbers` initially failed. Added the alias and corrected the expected arithmetic to 518,000. |
| Pipeline timing | Importing `datetime.time` under `time` shadowed Python's timing module, causing guard requests to fail at `perf_counter`. | `tests/test_pipeline.py` initially errored. Aliased the timing module and reran tests. |
| Monitor triggers | Treating `all_events` / `all_utterances` as wildcard trigger entries caused recording and disclosure requirements to be enforced on borrower turns. | Hardship and grievance invariant tests initially failed. Changed trigger semantics so universal rules are universal only when the rule itself declares that trigger; reran tests. |
| Source-citation check | A source test assumed subparagraph IDs were written inline as `454Y(4)` in the RBI extract, while the extract formats them as enumerated subparagraphs under `454Y`. | Provenance test initially failed. Updated the test to check both the section heading and the quoted subparagraph marker. |
| PAN fixture | The synthetic PAN used an invalid fourth-character entity code. | PII regression test initially failed; changed to synthetic `ABCPE1234F`, which satisfies the implemented format constraints. |

No real Aadhaar or PAN documents were opened. Test identifiers are generated synthetically. The execution environment initially failed to spawn child processes; running Python by replacing the shell process (`exec`) succeeded. The original implementation-stage baseline had 36 passing tests. After trusted RPV, policy-driven caps, rollback, and the Tier-2 fallback additions, the current suite has 48 passing tests; Python compile checks and policy compilation also pass. The revised submission word-count check reports 525 words against the 800-word ceiling. Current synthetic generator overlap is token Jaccard 0.07 and 5-gram containment 0.00. The Tier-2 model is synthetic-only and has not been evaluated on production calls; remaining plan omissions are listed in `README.md` and `docs/ARCHITECTURE.md`.
