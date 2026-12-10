# Night Watch — Stages 0–6

Deterministic banking rule service for RUET CSE Fest's Night Watch preliminary. All five fraud milestones share one runtime rule engine, not five fraud classifiers; rule text controls decisions. All 49 historical features are implemented.

## Run locally

Tested with Python 3.13.5 in the development environment. The Dockerfile uses Python 3.13.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

In another terminal:

```bash
curl http://localhost:8000/health
python scripts/replay_night.py http://localhost:8000
python scripts/replay_night.py http://localhost:8000 --fixture tests/fixtures/synthetic_mule.json
python scripts/load_test.py http://localhost:8000
```

The replay uses the official seven-delivery practice fixture and sends wave 4,3 concurrently. The separate nine-delivery Mule Activity fixture is synthetic, and exercises out-of-order cross-account payee aggregation, rule replacement, fraud verdict and source-account freezing. The load test makes a fresh session with 30 withdrawals and checks the final balance.

## Architecture

- `validation.py`: strict JSON schema, errors, typed payload identity, extra-field normalization.
- `sequencer.py`: independent session actors, buffered delivery, gap timeout, shared futures, idempotent response cache and speculative compiler prefetch.
- `compiler.py`: local English-to-AST grammar, optional async OpenAI-compatible structured JSON fallback, validated AST, shared in-flight cache and bounded deadline. No transaction text is passed as instructions.
- `keywords.py`, `features.py`, `facts.py`, `evaluator.py`: exact allowlist (36 event paths, 8 built-ins, 49 implemented historical features), generic history aggregates, strict operators, priority/stop.
- `pipeline.py`, `ledger.py`: incoming credit, freeze/funds early exits, holds, capacity, analyst verdicts, internal transfers, ledger and response history.

Run **one instance and one Uvicorn worker**. Memory state is not shared between workers and is not durable. Do not restart during a graded night. The Docker image and its health/practice replay passed local CI; public hosting is not configured here.

## Order 2 — Mule Activity

All 17 new historical features in the implementation plan (40/49 cumulative) are implemented through the shared feature registry and existing ledger pipeline. They distinguish account, customer and payee group keys; exact time windows; earlier-only versus inclusive aggregates; and new-payee and missing-value filters. English feature mapping checks these distinctions, and known undefined windows remain missing rather than mapping to nearby features. No custom fraud classifier or thresholds are added.

Run `python -m pytest -q tests/test_mule.py` for Order 2 tests. The full regression suite includes Order 0 and Order 1. See `PROGRESS.md` for actual results. Card, historical memo and dormant scenario coverage are integrated via PRs #1–3.

## Runtime rule compiler

The deterministic local parser handles the published practice texts and tested variations, including representative phrases for the 49 historical features across the milestone test suites. Free-form English is not guaranteed to be completely covered by the local grammar. Unsupported expressions return the documented 422 when no fallback is configured. For wider coverage, configure an OpenAI-compatible endpoint before deployment (host environment variables, not committed secrets):

```
ENABLE_LLM_COMPILER=true
LLM_API_KEY=<your key>
LLM_MODEL=<provider model>
LLM_BASE_URL=https://api.openai.com/v1
```

Fallback is tested with mocked provider calls; real provider credentials, quotas, semantic accuracy and latency still require validation. Unknown official-table concepts remain missing; the strict registry gate requires all 49 implemented features.

## Explicit assumptions

- Multiple matches: most restrictive decision (DECLINE > HOLD > APPROVE), reasons of winning decision in evaluation order with duplicates removed; drop NONE if another reason exists. This is not specified explicitly in the supplied PDFs; isolate in `combine()` and confirm with organizers.
- Gap: one timeout skips a contiguous absent range up to the next pending event; late copies are stale. Raw parsed JSON identity includes ignored fields (object key order ignored).
- Public hosting, real provider testing and participant guidelines are not completed in this checkpoint. See `PROGRESS.md` and the master implementation plan.

## Hardening and verification

Run the strict feature-completeness gate and live replays:

```bash
NIGHT_WATCH_REQUIRE_COMPLETE_FEATURES=1 python -m pytest -q -rs
python scripts/replay_night.py --base-url http://localhost:8000
python scripts/replay_night.py --base-url http://localhost:8000 --fixture tests/fixtures/synthetic_mule.json
python scripts/load_test.py http://localhost:8000
```

Replay uses fresh session IDs by default, typed comparisons, per-delivery discrepancies and p50/p95/max latency. The load test also interleaves three sessions with duplicate deliveries. Application logs include session/sequence, decision, active version, queue and processing times without raw event or rule bodies; compiler failures and gap skips are logged. Compiler translations have a bounded LRU cache and provider deadline. See PROGRESS.md for measured CI results, which do not establish public hosting or real provider reliability.

## Redundant runtime compiler

Set ENABLE_LLM_COMPILER=true and configure LLM_PROVIDERS_JSON as a secret JSON array of ordered provider groups. Each group has provider (gemini, deepseek, groq or openai), model, keys (array of API credentials) and optional quota_scope. Omit quota_scope unless the group genuinely has an independently authorized quota. Default is shared per provider. Example shape (placeholders only):

```json
[{"provider":"gemini","model":"YOUR_GEMINI_MODEL","keys":["KEY_1","KEY_2"]},{"provider":"deepseek","model":"deepseek-flash","keys":["KEY_1","KEY_2"]}]
```

Alternatively use GEMINI_API_KEYS and DEEPSEEK_API_KEYS (comma-separated), GEMINI_MODEL and DEEPSEEK_MODEL; legacy single-provider variables remain supported. On 401/403 try another credential; on 429 skip the exhausted quota scope (respect Retry-After), and on outage/timeouts move to another provider. Multiple keys do not expand a shared quota. Five maximum attempts share the existing absolute request deadline and per-attempt ceiling of 2.4 seconds; validated successful ASTs are cached. All failed attempts retain the existing 422 semantics. The real-provider GitHub Actions job requires the repository secret LLM_PROVIDERS_JSON; it does not print keys. Use the same secret in the deployment environment. Do not use keys to circumvent service limits.

Healthy credentials within a provider group are selected round-robin for uncached fallback requests, with unavailable credentials skipped. A rate-limited shared quota remains blocked regardless of the number of keys. Up to 12 keys per group are supported. Never commit credentials or paste them into logs.
