# Night Watch progress — orders 0–5 integrated (M6 branch in verification)

## Checkpoint

- [x] Shared API, strict validation and exact errors; all 15 event types.
- [x] Isolated session state, async sequencer, gap timeout, idempotency, concurrent duplicates, deadlines, and cache-only rule prefetch.
- [x] Ledger, available balances, funds/freeze precedence, internal transfers, holds/capacity, analyst verdicts, confirmed fraud.
- [x] Generic safe AST evaluator, all operators, rule priority and stop, ruleset replacement and compilation-failure semantics.
- [x] Keyword allowlist: 36 event paths, 8 built-ins, 49 historical feature names (all implemented).
- [x] Account takeover: first 23 features, representative English phrase compiler tests for all 23, sample nested AST and end-to-end scenarios.
- [x] Mule activity: 17 additional features, compiler phrase and ambiguity tests, cross-account history, ledger and verdict cases.
- [x] Local HTTP official practice replay, independent synthetic Mule Activity replay and concurrent load test.
- [ ] Real external LLM provider test (requires a configured model/key); unrestricted English parser coverage not proven.
- [ ] Public HTTPS hosting and 48-hour reliability verification; Dockerfile supplied but container build not exercised.
- [x] Orders 3–5 merged; strict 49-feature regression passed on main.
- [ ] M6 additional hardening and release verification.
- [ ] Participant Guidelines and organizer clarification of multi-match aggregation.

The fraud milestones are implementation batches, not official fraud-specific marks. This checkpoint is not the full competition solution.

## Previous order 0–1 test evidence

Environment: Python 3.13.5, locally installed dependency versions pinned in `requirements.txt`.

`python -m pytest -q`

```
........................................................................ [ 66%]
.....................................                                    [100%]
109 passed in 2.08s
```

Live Uvicorn: `uvicorn app.main:app --host 127.0.0.1 --port 8765 --workers 1`

`python scripts/replay_night.py http://127.0.0.1:8765`

```
seq=1: PASS 4.70 ms ACK
seq=2: PASS 1.42 ms ACK
seq=3: PASS 3.57 ms ACK
seq=4: PASS 29.24 ms ACK
seq=5: PASS 4.13 ms ACK
seq=6: PASS 2.09 ms HOLD
seq=7: PASS 1.13 ms ACK
7/7 deliveries matched
```

`python scripts/load_test.py http://127.0.0.1:8765`

```
30 requests, 10 APPROVE, 20 DECLINE, final balance 0, max latency 63.07 ms
```

These are local observations, not guaranteed internet/hosting latency or hidden grader scores. The practice fixture has only one money event; tests deliberately include independent synthetic rules and varied histories. Provider fallback tests use a mock; no API key was supplied, and no real model was contacted. Current parser coverage is finite; unknown phrasing may fail compilation or be mistranslated despite schema checks. Add broader semantic tests before final submission.

Assumptions: `combine()` currently uses the most restrictive matched decision with winning-decision reasons in order (deduplicated); the official documents do not explicitly settle aggregation. Gap expiry skips the contiguous missing range. Full raw parsed JSON is compared for duplicate identity. In-memory single-worker storage cannot survive a restart. No fraud thresholds or official sample responses are hardcoded in the production pipeline.

## Order 2 test evidence — current checkpoint

All 17 additional features were checked against RL §2 (pages 11, 12, 14 and 15). The same generalized banking pipeline remains in use. No production fraud-specific thresholds or sample answers were added. Added 75 independent tests covering all 17 compiler mappings, unsupported window/scope and inclusion, all 17 feature values and time boundaries, current eligibility and missing values, type-sensitive distinct counts, all four outgoing event types, cross-account/customer/payee/session isolation, duplicate and invalid attempts, declined and held history, rule updates, analyst FRAUD verdicts on approved and declined transfers, internal HOLD/LEGIT/FRAUD and repeat verdicts, frozen recipient incoming credits, insufficient funds, missing account, self-transfer and hour rollover across midnight. The original 109 tests remain unchanged.

`python -m pytest -q`

```
........................................................................ [ 39%]
........................................................................ [ 78%]
........................................                                 [100%]
184 passed in 2.21s
```

Live server: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8766 --workers 1`

Commands:

```
python scripts/replay_night.py http://127.0.0.1:8766
python scripts/replay_night.py http://127.0.0.1:8766 --fixture tests/fixtures/synthetic_mule.json
python scripts/load_test.py http://127.0.0.1:8766
```

Observed output (official practice, then synthetic Mule Activity, then load):

```
seq=1: PASS 13.52 ms ACK
seq=2: PASS 1.76 ms ACK
seq=3: PASS 9.74 ms ACK
seq=4: PASS 35.81 ms ACK
seq=5: PASS 5.88 ms ACK
seq=6: PASS 2.20 ms HOLD
seq=7: PASS 1.89 ms ACK
7/7 deliveries matched
seq=1: PASS 1.99 ms ACK
seq=2: PASS 3.97 ms DECLINE
seq=3: PASS 29.61 ms HOLD
seq=4: PASS 4.35 ms ACK
seq=5: PASS 1.56 ms DECLINE
seq=6: PASS 1.25 ms ACK
seq=7: PASS 1.22 ms ACK
seq=8: PASS 1.39 ms DECLINE
seq=9: PASS 1.19 ms ACK
9/9 deliveries matched
30 requests, 10 APPROVE, 20 DECLINE, final balance 0, max latency 56.16 ms
```

Order 2 gate: **40/49 historical features, all 184 tests passed, official 7/7 and synthetic 9/9, no regression on existing cases**. The synthetic fixture is our own test scenario, not an organizer-supplied night. These results verify the tested scope only. Real LLM provider validation, broad English paraphrase coverage, participant guidelines, conflict-aggregation clarification, public hosting and uptime remain outstanding. No changes were made to Order 3–5 feature implementations.

## Orders 3–5 integration checkpoint

Main commit `a787fad9fdc3cc69425c0aa24ade2ec571a83ba8`: GitHub Actions run [48562396240](https://github.com/adityasaha03/ruet-cse-fest/actions/runs/48562396240) recorded 280 passed, zero skipped, official replay 7/7, synthetic Mule replay 9/9, 30-request burst with 10 APPROVE and 20 DECLINE, final balance 0, max latency 53.19 ms. M6 verification pending on this branch.
