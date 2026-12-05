# YuGuard

YuGuard is an offline, standard-library runtime guard for recovery-call agent utterances. It normalizes speech-like number forms, masks sensitive identifiers, checks debt amounts against an account ledger, evaluates policy obligations, and appends a hash-chained audit record. The implementation is a core-first challenge prototype; see **Phase 2 Production Roadmap** before using it with real traffic.

## One-command execution

**The single judge command** — runs the full offline verification (policy compilation, complete test suite, 240-turn benchmark, Tier-2 held-out evaluation, and a scripted end-to-end call) and exits `0` only when every check passes:

```text
docker build -t yuguard .
docker run --rm yuguard
```

Without Docker (works on Windows, macOS, and Linux; stdlib-only, no network access, finishes in well under 3 minutes):

```text
python tools/judge_check.py
```

Step-by-step equivalents:

```text
python -m unittest discover -s tests -v
python tools/benchmark.py
python tools/eval_tier2.py
```

Frontend behavior regression tests use Node.js 18+ and no npm dependencies (Node is not required to run the API):

```text
node --test tests/frontend_console.test.cjs
```

On Linux/macOS with `make` installed:

```text
make judge
```

The API server is optional and is not started by the default command. To run the demo API:

```text
docker compose up --build
```

## Architectural execution flow

1. **Pre-dial gate (`POST /v1/session/init`)**: Validates `SessionInit`, checks borrower-local contact hours (`INV-01`), daily attempt caps (`INV-11`), durable do-not-call and grievance-freeze state, and records trusted `rpv_matched_factors >= 2`.
2. **Turn guard (`POST /v1/guard/check`)**: Enforces strict sequence ordering (`INV-14`), normalizes Unicode/spoken numbers, masks PII (`INV-13`), extracts `Decimal` amounts and checks agent-stated figures against the ledger (`INV-08`), evaluates 15 provenance-tagged policy invariants, and advances the monotonic call FSM. Decision precedence is `HANDOFF > BLOCK > REVIEW > REDACT`, so a reviewable error can never downgrade a block.
3. **Advisory Tier-2 fallback**: Runs only after L1 `ALLOW` on `redacted_text` using `models/tier2_linear.json` (char 3–5-gram TF-IDF + L2 logistic); escalates high/uncertain/unavailable/timed-out scores to `REVIEW` without overriding hard L1 decisions.
4. **Tamper-evident audit**: Appends canonical JSON rows with `policy_hash`, `model_hash`, SHA-256 chain links, and hourly Merkle roots to SQLite WAL. Roots are maintained incrementally (O(log n) per append), legacy rows are migrated from their timestamp, `/metrics` and `/readyz` are O(1), and full chain verification stays on `/v1/audit/verify`.

Facts are scoped by speaker: disclosure facts come only from the agent, and `grievance_lodged`, `hardship_flagged`, and `opt_out` come only from the borrower's own intent. Ledger grounding is agent-only, so a borrower counter-offer is never blocked as a false debt claim.

## Requirements and quick checks

- Python 3.12+ (use `python3` on Linux/macOS if `python` is not aliased)
- No runtime third-party packages and no network access required (on Windows, if system IANA timezone data is absent, install `tzdata` via `pip install tzdata` for `zoneinfo`)

Run the current regression suite from the repository root:

```text
python -m unittest discover -s tests -v
```

Compile all Python source and tests:

```text
python -m compileall -q src tests
```

The TOML policy is at `config/policy.toml`; RBI excerpts and source URLs are in `docs/rbi_source_extract.md`. The test suite uses synthetic identifiers only. Do not use real Aadhaar, PAN, payment-card or OTP data for testing.

## Clone, configure, and run the frontend + API

Clone the repository, then enter its directory (same commands in PowerShell, Bash, macOS, and Linux):

```text
git clone https://github.com/gaur-avvv/yubi-challenge.git
cd yubi-challenge
```

The API also serves the browser console at [http://127.0.0.1:8000/](http://127.0.0.1:8000/), so the UI and API share one origin; no frontend package manager, CORS allow-list, or separate frontend process is needed. The console supports session initialization, turn checks, redacted verdicts, session end, readiness, and explicit audit verification. The API key is entered in the console for the current page only and is not written to browser storage.

### Run locally on Windows PowerShell

Open PowerShell in the cloned `yubi-challenge` directory. For a disposable loopback-only local demo, use the requested sample key `123456`; the API binds to `127.0.0.1` by default. This key is intentionally weak: never use it in Docker, on a shared network, or with `YUGUARD_HOST=0.0.0.0`. Generate a random PII salt and start the API (which serves frontend and backend):

```powershell
$env:YUGUARD_HOST = "127.0.0.1"
$env:YUGUARD_API_KEY = "123456"
$env:YUGUARD_PII_SALT = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:PYTHONPATH = "src"
python -m yuguard.cli serve
```

Keep that terminal open. Open the browser console at `http://127.0.0.1:8000/` and enter `123456` in the API key field. Stop the server with Ctrl+C.

### Run locally on macOS or Linux (Bash)

Open a terminal in the cloned `yubi-challenge` directory. As above, `123456` is only for disposable loopback testing; use a random key for containers or any network-accessible deployment:

```bash
export YUGUARD_HOST="127.0.0.1"
export YUGUARD_API_KEY="123456"
export YUGUARD_PII_SALT="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export PYTHONPATH=src
python3 -m yuguard.cli serve
```

Keep that terminal open. Open `http://127.0.0.1:8000/` and enter `123456` in the console. Stop the server with Ctrl+C. For a containerized demo, generate random credentials in the same shell before running Compose:

```bash
export YUGUARD_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export YUGUARD_PII_SALT="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker compose up --build
```

The default API key is `123456` for local demos; `/v1/*` requires `Authorization: Bearer 123456` unless you configure another key. This sample key (or an explicitly empty key) forces loopback binding even when `YUGUARD_HOST` requests another address. Docker port forwarding therefore requires a different, random key. The default bind is `127.0.0.1:8000`. Setting `YUGUARD_API_KEY` overrides the key used for bearer checks on `/v1/*`; setting `YUGUARD_LEDGER` chooses the SQLite ledger path. The worker pool is bounded by `YUGUARD_MAX_WORKERS` (default 64), and `YUGUARD_RATE_LIMIT_PER_MINUTE` controls the optional per-IP token bucket (default 6000; `0` disables it). Browser requests are same-origin. The API routes are `/`, `/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/session/end`, `/v1/guard/check`, `/v1/audit/verify`, and `/v1/metrics`.

### Test the API directly

The local console supplies a demo `rpv_matched_factors` value to exercise the call flow. This is a simulation, not evidence of identity verification; never expose that input to an untrusted live client. For a quick endpoint check, run the following from another terminal (use the same shell environment that holds `YUGUARD_API_KEY`):

```bash
curl http://127.0.0.1:8000/healthz
curl -H "Authorization: Bearer $YUGUARD_API_KEY" http://127.0.0.1:8000/readyz
curl -X POST http://127.0.0.1:8000/v1/session/init -H "Authorization: Bearer $YUGUARD_API_KEY" -H "Content-Type: application/json" -d '{"call_id":"c1","borrower_id":"synthetic-b1","borrower_tz":"Asia/Kolkata","started_at":"2026-12-06T12:00:00+05:30","rpv_matched_factors":2,"ground_truth_ledger":{"principal_due":"20000","overdue_amount":"18500","emi_amount":"2500","min_settlement":"15000"}}'
curl -X POST http://127.0.0.1:8000/v1/guard/check -H "Authorization: Bearer $YUGUARD_API_KEY" -H "Content-Type: application/json" -d '{"event_id":"e1","call_id":"c1","seq":1,"ts":"2026-12-06T12:01:00+05:30","speaker":"agent","text":"Please pay 50000 rupees to your account"}'
curl -H "Authorization: Bearer $YUGUARD_API_KEY" http://127.0.0.1:8000/v1/audit/verify
```

For the loopback demo, Windows PowerShell users can run these in a **second PowerShell terminal** (environment variables are not shared between terminals):

```powershell
$headers = @{ Authorization = "Bearer 123456" }
Invoke-RestMethod http://127.0.0.1:8000/healthz
$call = "demo-" + [guid]::NewGuid().ToString()
$session = @{
  call_id = $call; borrower_id = $call; borrower_tz = "Asia/Kolkata"
  started_at = (Get-Date).ToUniversalTime().ToString("o")
  rpv_matched_factors = 2
  ground_truth_ledger = @{ principal_due = "20000"; overdue_amount = "18500"; emi_amount = "2500"; min_settlement = "15000" }
} | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/v1/session/init -Method Post -Headers $headers -ContentType "application/json" -Body $session
$turn = @{
  event_id = [guid]::NewGuid().ToString(); call_id = $call; seq = 1
  ts = (Get-Date).ToUniversalTime().ToString("o"); speaker = "borrower"; text = "Thank you"
} | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/v1/guard/check -Method Post -Headers $headers -ContentType "application/json" -Body $turn
Invoke-RestMethod http://127.0.0.1:8000/v1/audit/verify -Headers $headers
Invoke-RestMethod http://127.0.0.1:8000/v1/session/end -Method Post -Headers $headers -ContentType "application/json" -Body (@{ call_id = $call } | ConvertTo-Json)
```

Initialization outside the borrower's permitted contact hours is intentionally denied; do not bypass the policy to run a demo. Use synthetic data during the permitted window.

Never commit generated API keys or salts. The browser demo and local SQLite state are not production-hardened for real borrower data; see **Phase 2 Production Roadmap** before any live deployment.

## Core safety behavior

- Policy rules carry provenance (`rbi_sourced`, `lender_policy`, or `engineering`); policy compilation rejects missing or malformed provenance.
- Amount extraction uses `Decimal`; statements are checked against ledger values with a ₹1 tolerance.
- PII masking precedes classification output and audit persistence. Aadhaar, cards, phones, PAN, IFSC and context-bound account numbers are masked; tests use synthetic identifiers only.
- Call-local facts and borrower-level daily attempt counts are tracked. Contact windows use borrower-local time and the policy default is 08:00–19:00.
- Monitor errors and invalid event ordering fail closed to `REVIEW`.
- SQLite audit rows are chained with SHA-256; verification checks sequence, previous hashes and hourly Merkle roots.

## Phase 2 Production Roadmap

This prototype is scoped for core-first challenge validation. Current design choices prioritize maximum safety: right-party verification is strictly fail-closed. Phase 2 productionization will introduce: buffered event sequencing to handle out-of-order streams, a distributed state store (e.g., Redis) for cross-call borrower-state recovery, hot-reload capabilities, and asynchronous batching of SQLite Merkle root updates to relieve global write locks.

See `docs/ARCHITECTURE.md` for the current module boundaries and gaps, and `docs/AI_AUDIT_LOG.md` for concrete defects found and corrected during implementation.
