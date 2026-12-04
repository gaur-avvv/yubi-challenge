# YuGuard

YuGuard is an offline, standard-library runtime guard for recovery-call agent utterances. It normalizes speech-like number forms, masks sensitive identifiers, checks debt amounts against an account ledger, evaluates policy obligations, and appends a hash-chained audit record. The implementation is a core-first challenge prototype; see **Known limitations** before using it with real traffic.

## Requirements and quick checks

- Python 3.12+
- No runtime third-party packages and no network access required

Run the current regression suite from the repository root:

```text
python -m unittest discover -s tests -v
```

Compile all Python source and tests:

```text
python -m compileall -q src tests
```

The TOML policy is at `config/policy.toml`; RBI excerpts and source URLs are in `docs/rbi_source_extract.md`. The test suite uses synthetic identifiers only. Do not use real Aadhaar, PAN, payment-card or OTP data for testing.

## Local API

The API uses `http.server.ThreadingHTTPServer`. To start it from the repository root in PowerShell:

```powershell
python -c "import sys; sys.path.insert(0, 'src'); from yuguard.cli import main; raise SystemExit(main(['serve']))"
```

Default binding is loopback (`127.0.0.1:8000`). Set `YUGUARD_API_KEY` to enable bearer-token checks on `/v1/*`; set `YUGUARD_LEDGER` to choose the SQLite ledger path. CORS is disabled unless an origin is explicitly allow-listed. The currently implemented routes are `/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/guard/check`, `/v1/audit/verify`, and `/v1/metrics`.

## Core safety behavior

- Policy rules carry provenance (`rbi_sourced`, `lender_policy`, or `engineering`); policy compilation rejects missing or malformed provenance.
- Amount extraction uses `Decimal`; statements are checked against ledger values with a ₹1 tolerance.
- PII masking precedes classification output and audit persistence. Tests generate checksum-valid synthetic Aadhaar values.
- Call-local facts and borrower-level daily attempt counts are tracked. Contact windows use borrower-local time and the policy default is 08:00–19:00.
- Monitor errors and invalid event ordering fail closed to `REVIEW`.
- SQLite audit rows are chained with SHA-256; verification checks sequence, previous hashes and hourly Merkle roots.

## Known limitations

This is not a production deployment. The approved plan is only partially implemented: right-party verification is fail-closed but does not yet have a complete verification input flow; event sequencing is strict rather than buffered; exact verdict replay is persisted, but call/FSM and borrower-state recovery after restart is incomplete; the remaining planned API routes, hot reload, SSE, batch replay, persistent dossier, and broader evaluation harness are not present. A 40-row hand-authored scenario corpus is included and format-checked, but it is not yet wired into end-to-end expected-verdict evaluation. Independent synthetic train/eval generators and a lexical-overlap audit are included, but they do not constitute external or production evaluation. The statistical helpers are implemented and unit-tested, but this repository does not yet claim production traffic certification. Do not connect the prototype to real borrowers or use its outputs as legal advice.

See `docs/ARCHITECTURE.md` for the current module boundaries and gaps, and `docs/AI_AUDIT_LOG.md` for concrete defects found and corrected during implementation.
