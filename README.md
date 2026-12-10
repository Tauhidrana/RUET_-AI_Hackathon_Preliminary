# Night Watch

Night Watch is the real-time fraud rule-engine HTTP API of Byte City Bank,
built for **Mission 01 of the RUET CSE Fest 2K27 AI Hackathon** (Byte City).

Every event of a simulated banking night arrives at `POST /decide`. The service
puts the event in its right place in the order of its night, keeps the bank's
state for that night (balances, holds, freezes, history), reads the live
ruleset — whose rules arrive as spoken English and can be replaced mid-night —
and returns exactly one correct response.

The companion files of the contest (`docs/`) are the source of truth for this
implementation: the Problem Statement and the Rule Language. Where this
implementation and the documents could disagree, the documents win.

---

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

**Exactly one worker is required.** All state is in memory and each night is
processed by one ordered loop; more than one worker would split a night over
several processes and break the ordering, the balances and the idempotency.

```bash
curl -s localhost:8000/health
# {"status":"ok"}
```

### Configuration

| Variable | Meaning | Default |
| --- | --- | --- |
| `LLM_API_KEY` | The API key of the runtime LLM that compiles the rules. Never commit it. | (empty) |
| `LLM_API_STYLE` | `openai` or `anthropic`. Decides the endpoint path and the auth header. | `anthropic` |
| `LLM_MODEL` | The model that compiles a rule text. | `claude-sonnet-4-5` |
| `LLM_BASE_URL` | The **base** URL of the provider. The style adds the path: `openai` posts to `{base}/chat/completions` with `Authorization: Bearer`, `anthropic` posts to `{base}/v1/messages` with `x-api-key`. | `https://api.anthropic.com` |
| `LLM_CALL_TIMEOUT_S` | The timeout of one LLM call. | `5.0` |
| `LLM_TOTAL_BUDGET_S` | The total budget of one rule (one retry at most). | `6.5` |

Copy `.env.example` to `.env` for a local run (the `.env` file is gitignored).
**Without `LLM_API_KEY` the
service falls back to `app/local_compiler.py`**, a small deterministic compiler
that knows the rule texts of the companion file, so the API stays usable end
to end offline. A rule text the local compiler does not know is a
`422 COMPILATION_FAILED`, exactly as a failed LLM call would be.

---

## The API

### `GET /health`

`200 {"status": "ok"}`

### `POST /decide`

One event in, one response out. The body is read raw and parsed as JSON by
hand — FastAPI's own request models would answer `422` for a body that is not a
valid event, which would break the contract. The service never answers `500`.

Every valid event answers `200` with a body like:

```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {"f.mins_since_sim_swap": 15},
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); ..."
}
```

An event that cannot be accepted answers `400` or `409` with `{"error": "CODE"}`:

| Status | Code | When |
| --- | --- | --- |
| 400 | `MALFORMED_JSON` | the body is not JSON, or not a JSON object |
| 400 | `MISSING_FIELD` | a required field is absent, or null |
| 400 | `INVALID_FIELD` | a wrong type or an impossible value |
| 400 | `UNKNOWN_TYPE` | `type` is not one of the event types |
| 400 | `UNKNOWN_SESSION` | the session has had no `SESSION_START` |
| 400 | `UNKNOWN_ACCOUNT` | a money event's account is not of the night |
| 409 | `PAYLOAD_MISMATCH` | a known seq arrives with a different payload |
| 409 | `STALE_SEQ` | the night already moved past this seq without it |
| 422 | `COMPILATION_FAILED` | a ruleset could not be compiled |

An invalid (400) event changes no state, is not stored and does not take its
seq's turn. A 422 **does** take its seq's turn, and a duplicate of it repeats
the 422.

---

## How it works

```mermaid
flowchart TD
  Client["POST /decide"] --> Raw["Read the raw body, parse JSON by hand"]
  Raw --> Validate["validation.py: envelope, per-type fields, accounts"]
  Validate -->|"invalid"| Err["400 / 409 with an error code"]
  Validate -->|"valid"| Session["session.py: the night"]
  Session --> Pending["pending map + result future"]
  Pending --> Worker["the ordered worker of this night"]
  Worker --> Engine["engine.py: the pipeline"]
  Engine --> Rules["rules.py: the live ruleset"]
  Rules --> Features["features.py: f.* from the night's history"]
  Features --> Ledger["balances, holds, freezes, history"]
  Ledger --> Answer["the response, stored under its seq"]
```

### The sequencer (`app/session.py`)

One session is one simulated night; nights are fully isolated.

- `seq 1` is `SESSION_START`. Everything else is processed strictly in seq
  order by one worker task per night.
- Each valid request lands in a pending map, and its handler awaits its own
  result future.
- When `next_seq` is missing but later seqs are pending, the night waits
  `config.gap_timeout_ms` from the moment the gap was detected, then gives up
  that slot: it is recorded as skipped, never processed, and a late copy of it
  gets `409 STALE_SEQ`.
- A duplicate (same seq, same payload) returns exactly the first response, even
  if the rules have changed since. If the first is still pending, the duplicate
  awaits the same future.
- All state changes happen in the single ordered loop, so a burst of ~30
  concurrent requests on one account can never overdraw it.

### The pipeline (`app/engine.py`)

For every valid, new money event, in this order:

1. **Money in** (`SALARY_CREDIT`, `REMITTANCE_IN`): credit, `APPROVE ["NONE"]`,
   no rules.
2. **Frozen account**: `DECLINE ["ACCOUNT_FROZEN"]`.
3. **Funds**: `DECLINE ["INSUFFICIENT_FUNDS"]`.
4. **Rule engine**: evaluate the live ruleset.
5. **Hold capacity**: a `HOLD` in an hour whose analyst capacity is used up
   becomes `APPROVE ["HOLD_CAPACITY_EXCEEDED"]`; `matched_rules` does not
   change, and a `HOLD` turned into an `APPROVE` uses no capacity.
6. **Freeze**: a final `DECLINE` with a matched `freeze: true` rule freezes the
   account for the rest of the night (money coming in is still credited).
7. **Apply**: `APPROVE` debits, `HOLD` reserves, `DECLINE` does nothing. An
   approved `INTERNAL` transfer credits the receiver at once; a held one only
   after a `LEGIT` verdict.

An `ANALYST_VERDICT` releases (`FRAUD`) or captures (`LEGIT`) the reserved
amount of an open hold, and a `FRAUD` verdict on a transfer marks its payee as
a confirmed fraudster for the rest of the night.

### The rules (`app/rules.py`, `app/features.py`)

The semantics are strict, exactly as the Rule Language states them: for every
operator except `is_missing`, a leaf is false when the fact is missing, null or
of a wrong type — including `neq` and `not_in`. JSON booleans are not numbers.

Every feature of the contest is a keyword of the PDF's keyword table, and
`app/features.py` holds them as a data-driven registry: the event types that
count, the key, the window, the filter, the aggregate, and whether the current
event counts too. Windows include both ends.

The response's `facts` block echoes every non-`event.*` keyword an **enabled**
rule of the live ruleset reads, computed for that event, `null` when missing.

### The compiler (`app/compiler.py`)

Each enabled rule text is turned into the compiled-rule JSON by an LLM call.
The system prompt carries the compiled-rule schema, the **full keyword table**
(generated from the PDF into `app/keywords.py`), the desk's phrasing
conventions, and the two P-03 rules as few-shot examples.

- The rules of a ruleset are compiled in parallel (`asyncio.gather`).
- Compilations are cached by `sha256(text)` across sessions.
- Compilation starts as soon as a `SESSION_START` / `RULES_UPDATE` arrives,
  before its turn in the sequence.
- One call times out after ~5 s, with one retry as long as the total stays
  under ~6.5 s. The result is validated; anything else is a
  `422 COMPILATION_FAILED`.

---

## Tests

### The unit tests

```bash
pytest -q
```

They cover the strict operator semantics (booleans are not numbers, missing
facts with `neq` / `not_in`), the inclusive window edges, the hold capacity per
Dhaka hour, a freeze followed by `ACCOUNT_FROZEN`, `INSUFFICIENT_FUNDS`, the
analyst verdicts (release, capture, `INTERNAL` credit), the confirmed fraud
payee, a duplicate returning an identical response, `PAYLOAD_MISMATCH`, the gap
timeout followed by `STALE_SEQ`, and 30 concurrent withdrawals that never
overdraw an account.

### The Night 0 replay

`tests/replay_night.py` replays `docs/Night_Watch_Night_0.json` against a
running service: the deliveries of a `seq` wave are sent one after another,
and the deliveries of an `ooo` wave are sent concurrently, in the order the
wave gives, ~30 ms apart.

```bash
uvicorn app.main:app --port 8000 --workers 1 &
python tests/replay_night.py --base http://127.0.0.1:8000
```

It compares the status, `decision`, `reason_codes`, `matched_rules`, `actions`,
`balance_after` and every key of `facts` (the `explanation` is not graded), and
prints a clear diff when something does not match.

```
Replaying night P-03 from docs/Night_Watch_Night_0.json
  ok    seq   1 SESSION_START
  ok    seq   2 LOGIN
  ok    seq   4 SIM_SWAP
  ok    seq   3 LOGIN
  ok    seq   5 RULES_UPDATE
  ok    seq   6 TRANSFER
  ok    seq   7 SESSION_END

7/7 deliveries matched.
```

---

## Deploy

`render.yaml` describes a Render web service: Python 3.11,
`pip install -r requirements.txt`, and
`uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`, with
`healthCheckPath: /health`.

Set `LLM_API_KEY` in the Render dashboard (`sync: false`), so the key is never
committed. The service keeps its state in memory only, so it starts cold and
every night begins fresh.

---

## Tech stack

- **Python 3.11**, **FastAPI**, **uvicorn**, **httpx**
- In-memory state only; one worker; `asyncio` for the per-night sequencer
- **pytest** and **pytest-asyncio** for the tests

## AI tools used

- **Puku Editor** — the IDE this service was built in.
- **Claude** — the assistant that wrote and reviewed the implementation.
- **Anthropic Claude (`claude-sonnet-4-5`)** — the runtime LLM that compiles
  the desk's rule texts into exact rules, configured through `LLM_PROVIDER`,
  `LLM_MODEL` and `LLM_API_KEY`.

## Credits

The problem statement, the rule language and the Night 0 companion file are
from the **RUET CSE Fest 2K27 AI Hackathon**, organised by the Department of
CSE, RUET, sponsored by **Pubali Bank PLC**. Byte City Bank is fictional and
all data is synthetic.
