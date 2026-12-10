# Night Watch progress — order 0 + order 1

## Checkpoint

- [x] Shared API, strict validation and exact errors; all 15 event types.
- [x] Isolated session state, async sequencer, gap timeout, idempotency, concurrent duplicates, deadlines, and cache-only rule prefetch.
- [x] Ledger, available balances, funds/freeze precedence, internal transfers, holds/capacity, analyst verdicts, confirmed fraud.
- [x] Generic safe AST evaluator, all operators, rule priority and stop, ruleset replacement and compilation-failure semantics.
- [x] Keyword allowlist: 36 event paths, 8 built-ins, 49 known historical feature names (23 implemented; 26 reserved for later stages).
- [x] Account takeover: first 23 features, representative English phrase compiler tests for all 23, sample nested AST and end-to-end scenarios.
- [x] Local HTTP practice replay and concurrent load test.
- [ ] Real external LLM provider test (requires a configured model/key); unrestricted English parser coverage not proven.
- [ ] Public HTTPS hosting and 48-hour reliability verification; Dockerfile supplied but container build not exercised.
- [ ] Order 2 Mule Activity (next), order 3 Card Testing, order 4 Social Engineering, order 5 Dormant Reactivation, mixed regression.
- [ ] Participant Guidelines and organizer clarification of multi-match aggregation.

The fraud milestones are implementation batches, not official fraud-specific marks. This checkpoint is not the full competition solution.

## Actual test evidence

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
