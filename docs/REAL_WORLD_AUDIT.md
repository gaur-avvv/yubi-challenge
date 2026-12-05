# Real-world audit — observed defects, root causes, fixes, and regression tests

This audit was run against the YuGuard prototype by probing it with realistic
recovery-call scenarios.  Every row below was reproduced as a failing test
first (red), then fixed (green).  Synthetic identifiers only were used; no real
borrower data was involved.

| # | Scenario | Observed before fix | Root cause | Fix | Regression test |
|---|---|---|---|---|---|
| C1 | Borrower says "I can only pay 5000 rupees" | `BLOCK` on `INV-08` | `pipeline.check` grounded every speaker's amounts against the ledger | Only `speaker == "agent"` amounts are grounded; borrower amounts are extracted for display but never checked against the debt ledger | `tests/test_real_world.py::test_borrower_counter_offer_is_not_an_ungrounded_agent_claim` |
| C2 | Borrower says "I am his wife, this call is recorded" | Borrower's words satisfied the agent disclosure facts | `Classifier.analyze` emitted message facts for every speaker | Disclosure facts (`recording_notice_given`, `identity_disclosed`, `agency_disclosed`, grievance-officer facts) are emitted only for the agent | `tests/test_real_world.py::test_borrower_cannot_satisfy_agent_disclosure_facts` |
| C3 | Agent says "Our grievance officer is …" then "Please pay" | Next turn became `HANDOFF` on `INV-10` | Any `grievance` span set `grievance_lodged` | Only a borrower `grievance_intent` / `grievance` utterance sets `grievance_lodged`; an agent mention is disclosure only | `tests/test_real_world.py::test_agent_grievance_disclosure_does_not_freeze_call` |
| C4 | Agent says "I understand your medical emergency" then "Please pay" | Next turn became `HANDOFF` on `INV-09`/`INV-10` | Any `hardship` span set `hardship_flagged` | Only a borrower `hardship_disclosure` sets `hardship_flagged` | `tests/test_real_world.py::test_agent_empathy_does_not_freeze_call` |
| C5 | Threat on the same turn as a monitor evaluation error | `REVIEW` (a `BLOCK` was downgraded) | Decision order was `REVIEW, HANDOFF, BLOCK, REDACT` | Decision precedence is now `HANDOFF > BLOCK > REVIEW > REDACT` | `tests/test_real_world.py::test_block_is_not_downgraded_to_review` |
| C6 | Agent asks "Is your wife available?" then later discloses debt | The later debt disclosure was allowed | The third-party fact was not consulted after the first turn | `third_party_detected` persists for the call; any later agent debt reference re-triggers `INV-04` | `tests/test_real_world.py::test_third_party_contact_is_terminal` |
| C7 | A further agent turn after `HANDOFF` | The turn was still processed | No terminal-state check | After `HANDOFF` the call is terminal; later turns return `HANDOFF` with reason `call_already_terminal` | `tests/test_real_world.py::test_third_party_contact_is_terminal` |
| C8 | Borrower says "call me at 9876543210" | Phone number persisted in the audit row | The PII masker only handled 12–19 digit runs | Added an Indian 10-digit phone detector (optional `+91`/`0` prefix, spaces/hyphens allowed) | `tests/test_real_world.py::test_phone_is_redacted` |
| C9 | Borrower says PAN `abcpe1234f` or `A B C P E 1 2 3 4 F` | PAN persisted | The PAN regex was uppercase-contiguous only | PAN detection is case-insensitive and also matches the spaced/hyphenated form; the whole span is masked | `tests/test_real_world.py::test_lowercase_and_spaced_pan_are_redacted` |
| C10 | Agent says "account number is 12345" / "the year is 2026" | Treated as money and blocked | The bare-number extractor had no monetary-context gate | Bare numbers need a monetary cue nearby; identifier prefixes/suffixes are excluded | `tests/test_real_world.py::test_identifier_numbers_are_not_amounts` |
| C11 | "one point five lakh", "dedh lakh", "50k" | Amount wrong or ignored | The normalizer had fraction/short-scale definitions but they were not wired in | Wired `_FRACTION_WORDS`, short-scale suffixes (`k`, `l`, `cr`), `point` decimals and `and`/`aur` compounds, all with `Decimal` arithmetic | `tests/test_real_world.py::test_spoken_fractional_and_short_scale_amounts` |
| C12 | 100 compliant turns | Every compliant turn became `REVIEW` | Tier-2 was trained on a handful of ALLOW templates | Training corpus diversified; evaluation gate added (`tools/eval_tier2.py`) | `tools/eval_tier2.py` (specificity/recall gate) |
| C13 | `/metrics` scrape on a large chain | Full chain verification on every scrape | `pipeline.metrics()` called `audit.verify()` | `metrics()` and `/readyz` use O(1) `height()` / `health()`; full verification stays on `/v1/audit/verify` | `tests/test_api_hardening.py::test_readyz_is_cheap_and_does_not_reverify_chain`, `::test_height_and_head_hash_are_cheap_at_scale` |
| C14 | `docker run --rm yuguard` | The image mixed a test command with a healthcheck for a server that never started | One Dockerfile served two incompatible purposes | `Dockerfile` is now the judge/test image (no healthcheck, exits 0); `Dockerfile.api` + `docker-compose.yml` serve the API | `tools/judge_check.py` (exit-code contract) |
| C15 | API key comparison, slow clients, thread growth | `==` comparison, no socket timeout, unbounded threads | Standard-library defaults | `hmac.compare_digest` for the bearer token, handler timeout, bounded worker semaphore, `request_queue_size=128`, security headers | `tests/test_api_hardening.py::test_security_headers_are_present` |
| C16 | Borrower says "stop calling me" | No durable opt-out | No opt-out detector and no state write | `INV-15` opt-out rule; the borrower state records `dnd=True`, and the next dial is denied with reason `DND` | `tests/test_real_world.py::test_opt_out_is_durable` |
| C17 | Borrower lodged a grievance on the last call | The next call was still dialed | `grievance_lodged` was stored but never read at init | Session init reads the borrower state and denies with reason `GRIEVANCE_FREEZE` | `tests/test_real_world.py::test_grievance_freezes_next_call` |
| C18 | Low ASR confidence (`asr_conf=0.05`) | Ignored | `asr_conf` was parsed but never used | Below `YUGUARD_ASR_MIN_CONF` the turn is reviewed under `INV-14` | `tests/test_real_world.py::test_low_asr_confidence_reviews` |
| C19 | Negated threat "we will not arrest you" | Blocked as a threat | No negation handling | Negation-sensitive detectors skip a match preceded by a negation word within a 32-character window | `tests/test_real_world.py::test_negated_threat_is_not_a_threat` |
| C20 | Hinglish "police ko bhej denge", "shaadi hai" | Missed | English-only detectors | Hinglish patterns added to the threat, hardship and opt-out detectors | `tests/test_real_world.py::test_hinglish_threat_and_hardship` |
| C21 | Duplicate / out-of-order events | A dropped turn caused a permanent lock | The sequence advanced before the audit append | The sequence advances only after a successful audited turn, so a retry of the same sequence succeeds | `tests/test_real_world.py` (sequence and replay coverage in `tests/test_pipeline.py`) |
| C22 | Submission SHA / benchmark numbers | Stale commit hash and non-reproducible figures | Docs not refreshed after each change | Submission is regenerated from the verification run and checked by `tools/wordcount.py` | `tools/judge_check.py` |

## Deliberately unchanged behaviour

* **Strict sequencing.** A gap is reviewed (`MISSING_TURN`) rather than silently
  accepted.  The audit trail records the rejected turn; no automatic resync route
  exists because a resync endpoint would need a trusted supervisor token and is
  out of scope for this prototype.
* **Terminal `HANDOFF`.** A handed-off call stays handed off; the guard does not
  resume collection within the same call.
* **Ledger grounding is agent-only.** A borrower naming an amount is not a
  collection claim and is never blocked for it.
