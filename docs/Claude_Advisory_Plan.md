# Night Watch: Multi-Agent Build Plan

**Deadline: 10 Dec 2026, 10:00 PM (Dhaka). No commits or redeploys after that.**

Source of truth, in `docs/`: `Night_Watch_Problem_Statement.pdf` (PS), `Night_Watch_Rule_Language.pdf` (RL), `Night_Watch_Night_0.json`. If this plan and the docs disagree, the docs win: report it to the human.

## 1. Rules for every agent

1. You are exactly one agent: A, B, C or D. Edit **only the files you own**.
2. Work on **one feature at a time**, in your listed order.
3. Before starting, pull `main` and read `APPROVALS.md`. Start only if every dependency is ticked.
4. **If a dependency is not ticked, STOP.** Reply `WAITING on <feature> (Agent X)`. Do not write, stub, patch, copy or "temporarily" replace another agent's work. Waiting is correct behaviour.
5. After a feature: run its tests, commit on branch `<agent>/<feature>`, report using the format below, and **STOP**. The human checks, merges to `main` and ticks `APPROVALS.md`.
6. Only the human edits `APPROVALS.md`.
7. `app/contracts.py` and `app/keywords.py` are frozen after F0. To change them, ask the human and wait.
8. Bug in someone else's module: report file, input, expected and actual. Do not fix it.
9. Fakes are allowed only inside your own test files, to isolate your own code.
10. Never hardcode Night 0 answers, accounts or rules. Never add fraud logic of your own. Never commit API keys.

Report format:
```
FEATURE: <id>
STATUS: READY_FOR_REVIEW | WAITING | BLOCKED
FILES:
RUN: <exact test command>
RESULT:
OPEN QUESTIONS:
```

Each agent uses its own clone or `git worktree`, never a shared folder.

## 2. Stack and ownership

Python 3.11, FastAPI, uvicorn with **one worker**, state in memory, pytest.

| Agent | Area | Owns |
|---|---|---|
| A | API, delivery, deploy | `app/main.py`, `app/validation.py`, `app/sequencer.py`, `app/contracts.py`, `app/keywords.py`, deploy files, `tests/a/` |
| B | Money and pipeline | `app/ledger.py`, `app/pipeline.py`, `tests/b/` |
| C | Facts and rule engine | `app/evaluator.py`, `app/facts.py`, `app/features.py`, `tests/c/` |
| D | Compiler and black-box tests | `app/compiler.py`, `tests/d/`, `tests/e2e/`, `README.md` |

## 3. Contracts (created in F0)

```python
# Event: a dict holding ONLY the fields PS lists for its type (A strips the rest).

@dataclass
class NightState:
    session_id: str
    config: dict
    accounts: set          # account ids
    balances: dict         # account_id -> available balance
    ruleset: dict | None   # compiled; None if SESSION_START failed to compile
    default: dict          # {"decision", "reason"}
    history: list          # processed events in seq order
    holds: dict            # seq -> {account_id, amount, credit_to, open}
    frozen: set
    hold_used: dict        # ts[:13] -> count
    confirmed_fraud: set   # payee account ids

@dataclass
class EvalResult:
    decision: str
    reason_codes: list
    matched_rules: list
    freeze: bool

# B, called by A once per event, in seq order
async def apply_event(state, event) -> tuple[int, dict]: ...
# D, called by B (prefetch is called by A)
async def compile_ruleset(raw: dict) -> dict: ...      # raises CompileError
def prefetch(raw: dict) -> None: ...
# C, called by B
def compute_facts(state, event) -> dict: ...           # all facts enabled rules read
def evaluate(ruleset, default, event, facts) -> EvalResult: ...
```

Compiled ruleset:
```json
{"rules":[{"id":"","priority":0,"enabled":true,"when":{},
  "then":{"decision":"","reason":"","freeze":false},"stop":false}]}
```

## 4. Features

### F0: Skeleton (A). Everyone else waits.
- Repo layout, `contracts.py`, `GET /health` returning `{"status":"ok"}`.
- `keywords.py`: every `event.*`, built-in and `f.*` name from RL §2, with `{N}` windows expanded.
- Empty module files with the signatures above raising `NotImplementedError`.
- `APPROVALS.md` with one unchecked box per feature.
- Deploy this skeleton now to catch hosting problems early.

**Done when:** public `/health` works and all modules import.

---

### A1: Validation (needs F0)
- Errors: `MALFORMED_JSON, MISSING_FIELD, INVALID_FIELD, UNKNOWN_TYPE, UNKNOWN_SESSION, UNKNOWN_ACCOUNT` (PS §7, §8.4).
- 15 event types; check every required field, enum, integer and timestamp (`YYYY-MM-DDTHH:MM:SS+06:00`).
- `memo` is optional. `first_seen` key is required but may be null. A bool or float is not an integer.
- Return the event with unlisted fields removed.

**Check:** one test per error code; extra fields are stripped.

### A2: Sequencer and idempotency (needs A1)
- Per session: `next_seq`, waiting events, stored `(raw payload, status, body)`, serialized processing.
- Hold later events. After 1500 ms (`gap_timeout_ms`) give up the missing seq. Restart the timer when `next_seq` advances.
- Duplicate: same response, including while the first is still waiting. Different payload: `409 PAYLOAD_MISMATCH`.
- Given-up seq arriving late: `409 STALE_SEQ`.
- A 400 stores nothing and does not consume the seq. A 422 is stored and does.
- Call `prefetch()` as soon as a `RULES_UPDATE` arrives.
- Sessions never block each other.

**Check (fake `apply_event`):** order 4,3; double duplicate; gap then stale; invalid then valid same seq; two sessions at once.

---

### B1: Ledger (needs F0)
- Money in (`SALARY_CREDIT`, `REMITTANCE_IN`) always credits, even if frozen.
- Approve debits, hold reserves, decline does nothing.
- Approved `INTERNAL` credits the receiver now; held credits only on `LEGIT`.
- Verdict on an open hold: `FRAUD` releases, `LEGIT` captures. Otherwise no money effect.
- Hold capacity per Dhaka clock hour of `ts`; never returned.

**Check:** release, capture, repeated verdict, internal hold, capacity across two hours.

### B2: Pipeline (needs B1)
- `SESSION_START`: set accounts, default, compile rules. `RULES_UPDATE`: replace rules.
- Compile failure: `422 {"error":"COMPILATION_FAILED"}`; keep the old rules, or none at start (default applies).
- Money steps in PS §10.2 order: money in, frozen, funds, rules, capacity, freeze, apply.
- Capacity exhausted: `APPROVE`, `["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` unchanged.
- Freeze only if final decision is `DECLINE` and a matched DECLINE rule has `freeze`.
- `FRAUD` verdict on an earlier processed transfer marks its payee, whatever its decision was.
- Append **every** processed event to history, after computing its facts.
- Money events need `balance_after` and `explanation`. `facts` only if the rule engine ran.
- Non-money: `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.

**Check (fake compiler and evaluator):** each pipeline step produces the exact body.

---

### C1: Evaluator (needs F0)
- Operators and condition forms per RL §1.3 and §1.4.
- Missing or wrong type is false for all except `is_missing`, including `neq` and `not_in`. `True` is not `1`.
- `contains_any`: NFC + lowercase.
- Order by `(priority, id)`; skip disabled; `stop` only on match; no match gives default.
- Names not in `keywords.py` are missing.
- Combining several matches goes in **one function**, `combine()`. See §6.

**Check:** missing with `neq` and `not`; bool vs number; empty lists; priority tie; stop.

### C2: Built-in facts (needs C1)
- All RL built-ins plus allowed `event.*` reads.
- `facts` contains every non-`event.*` keyword read by **any enabled rule**, even rules skipped by `stop`; null if missing.

**Check:** `avg_monthly_out = 0`, `first_seen_days`, geo missing on card payments, beneficiary minutes.

### C3: History features (needs C2)
- Every `f.*` in RL §2, ideally as a table: types, key, window, filter, includes current, aggregate.
- Window is `[t−W, t]`. Current event lacks the key: null.
- Empty: counts and sums 0; max, minutes and "last" values null.
- Declined events count. "Last" reads only the latest event.
- Check "current event counts" **row by row** against RL.

**Check:** one test per feature, plus window boundary and Night 0's four facts.

---

### D1: Compiler (needs F0)
- LLM API with JSON output; key from env var. Prompt includes the full keyword table, RL §1.7 and the RL §1.8 example.
- Compile only enabled rules; disabled ones keep id, priority, enabled.
- Anything not in the table becomes an `unknown.*` fact. **Never pick the nearest keyword.**
- Keep quoted strings exactly (case, spaces, Bangla) and value types.
- Validate the output shape; retry once; total time under 6 s; compile rules concurrently.
- Cache by rule text; share in-flight calls between `prefetch` and `compile_ruleset`.

**Check:** the two R-2 rules match the compiled JSON in RL.

### D2: Compiler hardening (needs D1)
- At least 20 paraphrased rules covering every operator, nesting, `not`, empty lists, undefined features.
- Separate look-alikes: `payers_60m` / `senders_to_cp_60m`, `out_sum_30m` / `out_sum_30m_inc`, the card counts and maxes.

**Check:** report pass rate and latency; human reviews failures.

---

### A3: Integration and Night 0 (needs A2, B2, C3, D1)
- Wire the real modules.
- `tests/a/replay.py <base_url>`: send Night 0 deliveries, with the out-of-order wave 4,3 sent under 100 ms apart; compare status and body, ignoring `explanation`.

**Check:** all 7 deliveries pass. Failures go to the module's owner.

### A4: Deploy (needs A3)
- HTTPS, one instance, one worker, API key set, no sleeping and no restarts for 48 hours.

**Check:** Night 0 replay passes against the public URL.

### D3: Black-box tests and README (needs A4, D2)
- Against the public URL: 30-request burst, several nights at once, duplicates, lost events, same account drain, every error code.
- Write README: architecture, run steps, env vars.
- Report bugs to owners. Do not fix other modules.

**Check:** all responses under 8 s, no cross-session leaks.

## 5. Order and time limits

| Stage | A | B | C | D |
|---|---|---|---|---|
| 0 | F0 | wait | wait | wait |
| 1 | A1 | B1 | C1 | D1 |
| 2 | A2 | B2 | C2 | D2 |
| 3 | wait | done | C3 | wait |
| 4 | A3, A4 | fixes in own files | fixes in own files | D3 |

Stages are a guide; the dependencies decide.

- **9:00 PM:** feature freeze, bug fixes only.
- **9:30 PM:** final deploy and Night 0 replay.
- **9:45 PM:** human submits URL, repo and video.

If an agent is badly stalled, only the **human** may reassign its work.

## 6. Human checklist
- [ ] Put the three docs in `docs/`.
- [ ] Read the Participant Guidelines.
- [ ] **Confirm how multiple matched rules combine** (not found in PS or RL). Default for C until then: `DECLINE > HOLD > APPROVE`; reasons from matched rules with the winning decision, in order, deduplicated; drop `NONE` if another reason exists.
- [ ] Review, merge and tick each feature quickly, since others are waiting.
- [ ] Record the explanation video before 9:30 PM.
- [ ] Keep the service and API quota alive until 12 Dec, 10 PM.

## 7. Kickoff prompt (paste into each agent)

> You are Agent <A/B/C/D>. Read plan.md and everything in docs/. Follow section 1 strictly. Do only your next unblocked feature, report in the given format, then stop. If you are blocked, say WAITING and do nothing else.
