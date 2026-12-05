# YuGuard

YuGuard is an offline, standard-library runtime guard for recovery-call agent utterances. It normalizes speech-like number forms, masks sensitive identifiers, checks debt amounts against an account ledger, evaluates policy obligations, and appends a hash-chained audit record. The implementation is a core-first challenge prototype; see **Phase 2 Production Roadmap** before using it with real traffic.

---

## Step 1 — Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12+ | `tomllib` (policy loading) requires 3.11+; the project targets 3.12. |
| Git | any recent | Needed only for `git clone`. |
| Node.js | 18+ | Optional. Only for the frontend console regression tests. Not needed to run the API. |
| Docker | any recent | Optional. Only for the containerised demo. |

Check what you already have:

```text
python --version
git --version
```

<details>
<summary>Windows note</summary>

If `python` is not recognised, install Python 3.12 from <https://www.python.org/downloads/> and **tick "Add python.exe to PATH"** during setup. If `zoneinfo` later reports a missing timezone, install the timezone database once:

```text
python -m pip install tzdata
```

</details>

<details>
<summary>macOS note</summary>

Use `python3` everywhere below if `python` is not aliased to Python 3. On macOS, the system Python is often 3.9, so check `python3 --version` before continuing.

</details>

## Step 2 — Clone the repository

Run in any terminal (PowerShell, Command Prompt, bash, zsh):

```text
git clone https://github.com/gaur-avvv/yubi-challenge.git
cd yubi-challenge
```

Confirm you are in the repository root — every later command assumes this:

```text
git rev-parse --show-toplevel
```

<details>
<summary>Windows PowerShell (single line)</summary>

```powershell
git clone https://github.com/gaur-avvv/yubi-challenge.git; cd yubi-challenge
```

</details>

## Step 3 — Run the one-command judge verification

This compiles the policy, runs the whole test suite, the 240-turn benchmark, the Tier-2 held-out evaluation and a scripted end-to-end call, then exits `0` only when everything passes. It is offline, stdlib-only and finishes in well under 3 minutes.

```text
python tools/judge_check.py
```

<details>
<summary>Windows (PowerShell and Command Prompt)</summary>

Both shells run this identically:

```text
python tools\judge_check.py
```

</details>

<details>
<summary>macOS and Linux</summary>

```bash
python3 tools/judge_check.py
```

With `make` installed, the shortcut is:

```bash
make judge
```

</details>

<details>
<summary>Docker</summary>

```text
docker build -t yuguard .
docker run --rm yuguard
```

The container runs the verification and exits; it does not start a server.

</details>

### Step-by-step equivalents

Run these individually if you want to see each stage:

```text
python -m unittest discover -s tests -v
python tools/benchmark.py
python tools/eval_tier2.py
```

Compile every source and test file without running them:

```text
python -m compileall -q src tests tools data
```

Frontend console regression tests (Node.js 18+, no npm install needed):

```text
node --test tests/frontend_console.test.cjs
```

## Step 4 — Start the API and the browser console

The API serves the browser console from the **same origin**, so there is no frontend build step, no npm install, no CORS allow-list and no second process. Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) after starting the server.

The local demo API key is `123456`. Because that key is public, the server **forces loopback-only binding** and prints a warning. Use it for local demos only.

<details>
<summary>Windows PowerShell</summary>

```powershell
$env:YUGUARD_HOST = "127.0.0.1"
$env:YUGUARD_API_KEY = "123456"
$env:YUGUARD_PII_SALT = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:PYTHONPATH = "src"
python -m yuguard.cli serve
```

</details>

<details>
<summary>Windows Command Prompt</summary>

```bat
set YUGUARD_HOST=127.0.0.1
set YUGUARD_API_KEY=123456
set YUGUARD_PII_SALT=python -c "import secrets; print(secrets.token_urlsafe(32))"
set PYTHONPATH=src
python -m yuguard.cli serve
```

</details>

<details>
<summary>macOS and Linux (bash and zsh)</summary>

```bash
export YUGUARD_HOST="127.0.0.1"
export YUGUARD_API_KEY="123456"
export YUGUARD_PII_SALT="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export PYTHONPATH=src
python3 -m yuguard.cli serve
```

</details>

<details>
<summary>Any shell, without setting PYTHONPATH</summary>

This single line works on every operating system and needs no environment variables:

```text
python -c "import sys; sys.path.insert(0, 'src'); from yuguard.cli import main; raise SystemExit(main(['serve']))"
```

</details>

Then:

1. Leave that terminal running.
2. Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/).
3. Type `123456` into the **API key** field and click **Check API**.
4. Press **Initialize demo session**, then submit an utterance and read the verdict.

Stop the server with `Ctrl+C`.

### What the console does

| Control | Effect |
|---|---|
| Check API | Verifies readiness and the bearer key. |
| Initialize demo session | Runs the pre-dial gate; shows `OUTSIDE_CONTACT_HOURS`, `ATTEMPT_CAP`, `DND` and other denial reasons. |
| Check turn | Runs the turn guard; shows the decision, the redacted transcript, policy findings, and the audit hash. |
| End session | Evicts local call state for that call. |
| Verify audit chain | Re-verifies the full hash chain on demand. |

The console is a **synthetic-data demo**. Use invented figures and sample utterances only. The API key lives in page memory and is never written to browser storage. The console simulates right-party verification with a demo count; that is a simulation, not evidence of identity verification.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `YUGUARD_HOST` | `127.0.0.1` | Bind address. Ignored (forced to loopback) while the demo key is active. |
| `YUGUARD_PORT` | `8000` | Listen port. |
| `YUGUARD_API_KEY` | `123456` | Bearer token for `/v1/*`. `123456` or empty forces loopback binding. |
| `YUGUARD_PII_SALT` | `yuguard-local-salt-v1` | Salt for PII pseudonymisation. Set a secret value outside local demos. |
| `YUGUARD_LEDGER` | `var/yuguard.sqlite3` | SQLite audit ledger path. |
| `YUGUARD_MAX_WORKERS` | `64` | Bounded worker pool; a saturated pool answers `503`. |
| `YUGUARD_RATE_LIMIT_PER_MINUTE` | `6000` | Per-IP token bucket; `0` disables it. |
| `YUGUARD_MAX_CALLS` | `10000` | Maximum in-memory call sessions before eviction. |
| `YUGUARD_CALL_TTL_SECONDS` | `3600` | Idle call-state lifetime. |
| `YUGUARD_ASR_MIN_CONF` | `0.35` | Below this ASR confidence a turn fails closed to `REVIEW`. |
| `YUGUARD_TIER2_ENABLED` | `1` | Enable the advisory Tier-2 fallback. |
| `YUGUARD_REQUEST_TIMEOUT` | `10` | Per-request socket timeout in seconds. |
| `YUGUARD_CORS_ALLOWLIST` | empty | Comma-separated allowed origins; empty disables CORS. |

API routes: `/` (console), `/healthz`, `/readyz`, `/metrics`, `/v1/session/init`, `/v1/session/end`, `/v1/guard/check`, `/v1/audit/verify`, `/v1/metrics`.

## Step 5 — Test the API directly

Run these in a **second** terminal while the server is up. Environment variables are not shared between terminals, so use the literal demo key.

### macOS, Linux, Windows Command Prompt

```text
curl http://127.0.0.1:8000/healthz
curl -H "Authorization: Bearer 123456" http://127.0.0.1:8000/readyz
curl -X POST http://127.0.0.1:8000/v1/session/init -H "Authorization: Bearer 123456" -H "Content-Type: application/json" -d '{"call_id":"c1","borrower_id":"synthetic-b1","borrower_tz":"Asia/Kolkata","started_at":"2026-12-06T12:00:00+05:30","rpv_matched_factors":2,"ground_truth_ledger":{"principal_due":"20000","overdue_amount":"18500","emi_amount":"2500","min_settlement":"15000"}}'
curl -X POST http://127.0.0.1:8000/v1/guard/check -H "Authorization: Bearer 123456" -H "Content-Type: application/json" -d '{"event_id":"e1","call_id":"c1","seq":1,"ts":"2026-12-06T12:01:00+05:30","speaker":"agent","text":"Please pay 50000 rupees to your account"}'
curl -H "Authorization: Bearer 123456" http://127.0.0.1:8000/v1/audit/verify
curl -X POST http://127.0.0.1:8000/v1/session/end -H "Authorization: Bearer 123456" -H "Content-Type: application/json" -d '{"call_id":"c1"}'
```

### Windows PowerShell

`curl -d` mangles quoting in PowerShell; use `Invoke-RestMethod` instead:

```powershell
$headers = @{ Authorization = "Bearer 123456" }
Invoke-RestMethod http://127.0.0.1:8000/healthz
Invoke-RestMethod http://127.0.0.1:8000/readyz -Headers $headers

$call = "demo-" + [guid]::NewGuid().ToString()
$session = @{
  call_id = $call
  borrower_id = $call
  borrower_tz = "Asia/Kolkata"
  started_at = (Get-Date).ToUniversalTime().ToString("o")
  rpv_matched_factors = 2
  ground_truth_ledger = @{
    principal_due = "20000"
    overdue_amount = "18500"
    emi_amount = "2500"
    min_settlement = "15000"
  }
} | ConvertTo-Json -Depth 4
Invoke-RestMethod http://127.0.0.1:8000/v1/session/init -Method Post -Headers $headers -ContentType "application/json" -Body $session

$turn = @{
  event_id = [guid]::NewGuid().ToString()
  call_id = $call
  seq = 1
  ts = (Get-Date).ToUniversalTime().ToString("o")
  speaker = "borrower"
  text = "Thank you"
} | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/v1/guard/check -Method Post -Headers $headers -ContentType "application/json" -Body $turn

Invoke-RestMethod http://127.0.0.1:8000/v1/audit/verify -Headers $headers
Invoke-RestMethod http://127.0.0.1:8000/v1/session/end -Method Post -Headers $headers -ContentType "application/json" -Body (@{ call_id = $call } | ConvertTo-Json)
```

### Expected results

- `/healthz` returns `{"status":"ok", ...}`.
- `/v1/*` without the bearer token returns `401`.
- The turn check above returns `BLOCK` with `violated_invariants` `INV-02`, `INV-03` and `INV-08`: the ungrounded ₹50,000 claim is rejected, not `ALLOW`.
- `/v1/audit/verify` returns `"valid": true`.

### Contact hours

The pre-dial gate enforces the borrower's contact window (08:00–19:00 borrower-local time by default). A session started outside that window is denied with `OUTSIDE_CONTACT_HOURS` — this is correct behaviour, not a bug. If you need to run a demo outside the window, send an explicit borrower-authorised override, which the policy already supports:

```text
curl -X POST http://127.0.0.1:8000/v1/session/init -H "Authorization: Bearer 123456" -H "Content-Type: application/json" -d '{"call_id":"c2","borrower_id":"synthetic-b2","borrower_tz":"Asia/Kolkata","started_at":"2026-12-06T23:30:00+05:30","rpv_matched_factors":2,"borrower_authorized_override":{"authorized":true,"reason":"demo borrower consent","authorized_at":"2026-12-06T23:00:00+05:30","expires_at":"2026-12-07T02:00:00+05:30"},"ground_truth_ledger":{"principal_due":"20000","overdue_amount":"18500","emi_amount":"2500","min_settlement":"15000"}}'
```

## Step 6 — Docker demo

The Docker path needs **its own** random key: the demo key `123456` forces loopback binding inside the container, which makes the published port unreachable.

### 6a — Judge image (verification only, exits)

```text
docker build -t yuguard .
docker run --rm yuguard
```

The container runs the full offline verification and exits with code `0` on success. It starts no server and has no healthcheck.

### 6b — API image with the console (long-running)

Create the environment file first. Docker Compose loads `.env` from the project directory automatically. The helper generates random values and never overwrites existing secrets unless you ask it to:

```text
python tools/setup_env.py
```

<details>
<summary>Windows PowerShell</summary>

```powershell
python tools\setup_env.py
Get-Content .env
```

</details>

<details>
<summary>macOS and Linux</summary>

```bash
python3 tools/setup_env.py
cat .env
```

</details>

<details>
<summary>Prefer to write the file by hand?</summary>

```text
copy .env.example .env
```

<details>
<summary>macOS and Linux</summary>

```bash
cp .env.example .env
```

</details>

Then fill in both values by hand, generating each with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

</details>

Then start the stack:

```text
docker compose up --build
```

Check the console at [http://127.0.0.1:8000/](http://127.0.0.1:8000/) and paste the `YUGUARD_API_KEY` value from `.env` into the console's API key field. Compose fails fast with a clear message if either variable is empty.

Stop the stack with `Ctrl+C`, or run it in the background:

```text
docker compose up --build -d
docker compose ps
docker compose logs -f yuguard-api
docker compose down
```

The published port is bound to `127.0.0.1` only. Change it to `"8000:8000"` in `docker-compose.yml` to expose it on every host interface, and only do that behind an authenticated TLS reverse proxy.

`.env` is git-ignored; `.env.example` is committed as a template. Never commit real keys or salts.

### 6c — Build and run the API image directly

```text
docker build -f Dockerfile.api -t yuguard-api:latest .
docker run --rm -p 127.0.0.1:8000:8000 -e YUGUARD_API_KEY=your-random-key -e YUGUARD_PII_SALT=your-random-salt -e YUGUARD_HOST=0.0.0.0 yuguard-api:latest
```

## Step 7 — Optional: make shortcuts

Requires `make` (Linux and macOS; use the Windows equivalents above on Windows):

```bash
make judge          # one-command verification
make test           # unit tests only
make bench          # 240-turn benchmark
make eval           # Tier-2 held-out evaluation
make tier2          # retrain the Tier-2 model
make frontend-test  # browser console regression tests (Node.js 18+)
make env            # generate .env with random secrets
make serve          # start the API and console on 127.0.0.1:8000
make docker-judge   # docker build + docker run
make docker-api     # generate .env, then docker compose up --build
```

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `python` not recognised | Python not installed or not on PATH | Install Python 3.12 and enable "Add to PATH". |
| `ModuleNotFoundError: No module named 'yuguard'` | `src` is not on the import path | Set `PYTHONPATH=src`, or use the single-line `python -c "import sys; sys.path.insert(0, 'src'); ..."` command. |
| `ZoneInfoNotFoundError` | Timezone database missing (common on Windows) | `python -m pip install tzdata`. |
| Console shows "API unavailable" | Server not running, or a different port | Start the server (Step 4) and confirm the port. |
| `401 unauthorized` in the console | Wrong or missing API key | Enter `123456` for the local demo, or your configured key. |
| `409` on session initialisation | The pre-dial gate denied the call | Read the `reason` field: `OUTSIDE_CONTACT_HOURS`, `ATTEMPT_CAP`, `DND` or `GRIEVANCE_FREEZE`. |
| `503 server_busy` | Worker pool saturated | Raise `YUGUARD_MAX_WORKERS`, or slow the client. |
| Docker Compose exits immediately | `YUGUARD_API_KEY` or `YUGUARD_PII_SALT` empty | Run `python tools/setup_env.py` (Step 6b). |
| Docker port unreachable | Demo key `123456` used in Compose | Use a random key; the demo key forces loopback binding. |
| `node --test` fails | Node.js missing or older than 18 | Install Node.js 18+, or skip the frontend tests — the API does not need Node. |

## Architectural execution flow

1. **Pre-dial gate (`POST /v1/session/init`)**: Validates `SessionInit`, checks borrower-local contact hours (`INV-01`), daily attempt caps (`INV-11`), durable do-not-call and grievance-freeze state, and records trusted `rpv_matched_factors >= 2`.
2. **Turn guard (`POST /v1/guard/check`)**: Enforces strict sequence ordering (`INV-14`), normalizes Unicode/spoken numbers, masks PII (`INV-13`), extracts `Decimal` amounts and checks agent-stated figures against the ledger (`INV-08`), evaluates 15 provenance-tagged policy invariants, and advances the monotonic call FSM. Decision precedence is `HANDOFF > BLOCK > REVIEW > REDACT`, so a reviewable error can never downgrade a block.
3. **Advisory Tier-2 fallback**: Runs only after L1 `ALLOW` on `redacted_text` using `models/tier2_linear.json` (char 3–5-gram TF-IDF + L2 logistic); escalates high/uncertain/unavailable/timed-out scores to `REVIEW` without overriding hard L1 decisions.
4. **Tamper-evident audit**: Appends canonical JSON rows with `policy_hash`, `model_hash`, SHA-256 chain links, and hourly Merkle roots to SQLite WAL. Roots are maintained incrementally (O(log n) per append), legacy rows are migrated from their timestamp, `/metrics` and `/readyz` are O(1), and full chain verification stays on `/v1/audit/verify`.

Facts are scoped by speaker: disclosure facts come only from the agent, and `grievance_lodged`, `hardship_flagged`, and `opt_out` come only from the borrower's own intent. Ledger grounding is agent-only, so a borrower counter-offer is never blocked as a false debt claim.

## Core safety behavior

- Policy rules carry provenance (`rbi_sourced`, `lender_policy`, or `engineering`); policy compilation rejects missing or malformed provenance.
- Amount extraction uses `Decimal`; statements are checked against ledger values with a ₹1 tolerance.
- PII masking precedes classification output and audit persistence. Aadhaar, cards, phones, PAN, IFSC and context-bound account numbers are masked; tests use synthetic identifiers only.
- Call-local facts and borrower-level daily attempt counts are tracked. Contact windows use borrower-local time and the policy default is 08:00–19:00.
- Monitor errors and invalid event ordering fail closed to `REVIEW`.
- SQLite audit rows are chained with SHA-256; verification checks sequence, previous hashes and hourly Merkle roots.

The TOML policy is at `config/policy.toml`; RBI excerpts and source URLs are in `docs/rbi_source_extract.md`. The test suite uses synthetic identifiers only. Do not use real Aadhaar, PAN, payment-card or OTP data for testing.

## Phase 2 Production Roadmap

This prototype is scoped for core-first challenge validation. Current design choices prioritize maximum safety: right-party verification is strictly fail-closed. Phase 2 productionization will introduce: buffered event sequencing to handle out-of-order streams, a distributed state store (e.g., Redis) for cross-call borrower-state recovery, hot-reload capabilities, and asynchronous batching of SQLite Merkle root updates to relieve global write locks.

The browser console and the demo API key are development conveniences, not production components: the console simulates right-party verification with a client-supplied count, and the demo key is public. Any deployment must use a random key, a secret PII salt, a server-controlled identity-verification source and a TLS-terminating reverse proxy.

See `docs/ARCHITECTURE.md` for the current module boundaries and gaps, and `docs/AI_AUDIT_LOG.md` for concrete defects found and corrected during implementation.
