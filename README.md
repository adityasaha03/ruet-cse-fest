# Night Watch — Stages 0–2

Deterministic banking rule service for RUET CSE Fest's Night Watch preliminary. This checkpoint implements the shared foundation and first two fraud milestones (ACCOUNT_TAKEOVER and MULE_ACTIVITY). One service, not five fraud classifiers; rule text controls decisions. Other fraud milestone features are reserved in the keyword registry, not yet implemented.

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
- `keywords.py`, `features.py`, `facts.py`, `evaluator.py`: exact allowlist (36 event paths, 8 built-ins, 49 named historical features including 40 implemented), generic history aggregates, strict operators, priority/stop.
- `pipeline.py`, `ledger.py`: incoming credit, freeze/funds early exits, holds, capacity, analyst verdicts, internal transfers, ledger and response history.

Run **one instance and one Uvicorn worker**. Memory state is not shared between workers and is not durable. Do not restart during a graded night. The Dockerfile is provided; public hosting is not configured here.

## Order 2 — Mule Activity

All 17 new historical features in the implementation plan (40/49 cumulative) are implemented through the shared feature registry and existing ledger pipeline. They distinguish account, customer and payee group keys; exact time windows; earlier-only versus inclusive aggregates; and new-payee and missing-value filters. English feature mapping checks these distinctions, and known undefined windows remain missing rather than mapping to nearby features. No custom fraud classifier or thresholds are added.

Run `python -m pytest -q tests/test_mule.py` for Order 2 tests. The full regression suite includes Order 0 and Order 1. See `PROGRESS.md` for actual results. The nine remaining card/memo features are reserved for their own milestones.

## Runtime rule compiler

The deterministic local parser handles the published practice texts and tested variations, including representative phrases for all 40 implemented historical features. Free-form English is not guaranteed to be completely covered by the local grammar. Unsupported expressions return the documented 422 when no fallback is configured. For wider coverage, configure an OpenAI-compatible endpoint before deployment (host environment variables, not committed secrets):

```
ENABLE_LLM_COMPILER=true
LLM_API_KEY=<your key>
LLM_MODEL=<provider model>
LLM_BASE_URL=https://api.openai.com/v1
```

Fallback is tested with mocked provider calls; real provider credentials, quotas, semantic accuracy and latency still require validation. Unknown official-table concepts are missing; known future features return null until their milestone is implemented. Never use this partial checkpoint for final competition submission.

## Explicit assumptions

- Multiple matches: most restrictive decision (DECLINE > HOLD > APPROVE), reasons of winning decision in evaluation order with duplicates removed; drop NONE if another reason exists. This is not specified explicitly in the supplied PDFs; isolate in `combine()` and confirm with organizers.
- Gap: one timeout skips a contiguous absent range up to the next pending event; late copies are stale. Raw parsed JSON identity includes ignored fields (object key order ignored).
- Public hosting, complete all-fraud feature support, real provider testing and participant guidelines are not completed in this checkpoint. See `PROGRESS.md` and the master implementation plan.
