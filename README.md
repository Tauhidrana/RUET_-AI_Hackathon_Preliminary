# Night Watch

Night Watch is the real-time fraud rule-engine HTTP API of Byte City Bank, built for
**Mission 01 of the RUET CSE Fest 2K27 AI Hackathon** (Byte City). Every event of a
simulated banking night arrives at `POST /decide`. The service puts each event in its
place in the order of its night, keeps the night's ledger state (balances, holds,
freezes, history), compiles the bank's rules — which arrive as spoken English and can
be replaced mid-night — into exact conditions, evaluates them against the event, and
answers with one decision: `APPROVE`, `HOLD` or `DECLINE`.

The contest's Problem Statement and Rule Language are the source of truth. Where the
implementation and the documents could disagree, the documents win.

---

## Live API

Base URL: `https://REPLACE-WITH-YOUR-DEPLOYED-URL`

### `GET /health`

```json
{ "status": "ok" }
```

### `POST /decide`

One event in, one response out. The body is read raw and parsed as JSON by hand, so
FastAPI never produces its own `422` for a body that is not a valid event. The service
never answers `500`.

Example request (a transfer from the Night 0 sample):

```json
{
  "session_id": "S-014",
  "seq": 6,
  "received_at": "2026-12-10T23:20:03+06:00",
  "ts": "2026-12-10T23:20:00+06:00",
  "type": "TRANSFER",
  "customer": {
    "id": "C-113", "segment": "SALARIED", "age_band": "26-35",
    "avg_monthly_out": 30000, "home_geo": "Rajshahi",
    "account_age_days": 1460, "last_active_days": 1
  },
  "account_id": "A-113",
  "rail": "NPSB",
  "device_id": "D-ff02",
  "geo": "Dhaka",
  "counterparty": {
    "account_id": "X-771", "bank": "Eastern Bank",
    "name": "Rakib Traders", "first_seen": null
  },
  "amount": 15000,
  "memo": "invest bonus"
}
```

Example response:

```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "counterparty.is_new": true,
    "f.failed_logins_45m": 2,
    "f.mins_since_sim_swap": 15,
    "f.out_count_10m": 0
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: counterparty.is_new=true, f.failed_logins_45m=2, f.mins_since_sim_swap=15, f.out_count_10m=0."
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
| 400 | `UNKNOWN_ACCOUNT` | a money event's account is not one of the night's |
| 409 | `PAYLOAD_MISMATCH` | a known seq arrives with a different payload |
| 409 | `STALE_SEQ` | the night already moved past this seq without it |
| 422 | `COMPILATION_FAILED` | a ruleset could not be compiled |

---

## Architecture

```mermaid
flowchart TD
  Client["POST /decide"] --> Raw["main.py: read the raw body, parse JSON by hand"]
  Raw --> Validate["validation.py: envelope, per-type fields, accounts"]
  Validate -->|"invalid"| Err["400 / 409 with an error code"]
  Validate -->|"valid"| Session["session.py: per-session sequencer"]
  Session --> Pending["pending map, one result future per event"]
  Pending --> Worker["the ordered worker of this night"]
  Worker --> Engine["engine.py: the pipeline and the ledger"]
  Engine --> Feat["features.py: f.* computed from the night's history"]
  Engine --> Rules["rules.py: the live ruleset, strict operators"]
  Rules --> Decision["APPROVE / HOLD / DECLINE"]
  Decision --> Answer["response, stored under its seq"]
  Answer --> Client
```

### Modules

**`app/main.py`** — the HTTP surface. It owns `GET /health` and `POST /decide`, reads
the request body raw, parses it as JSON by hand and hands the event to the store. A
catch-all wrapper guarantees that no request ever produces a `500`.

**`app/validation.py`** — request validation. It checks the envelope (session id, seq,
type, timestamps), the fields each event type requires, and the event types and
enums. It raises a `ValidationError` carrying the documented error code, which the API
turns into the right `400`.

**`app/session.py`** — the per-session sequencer. One session is one simulated night;
nights are fully isolated. It holds the pending map, the ordered worker, the gap
timer, the stored responses per seq, and the pre-compilation of a ruleset that arrives
before its turn in the sequence.

**`app/engine.py`** — the decision pipeline and the night's ledger. It decides a money
event (money in, frozen account, funds, rules, hold capacity, freeze, apply), keeps
balances, holds and freezes, handles analyst verdicts, and evaluates the ruleset.

**`app/features.py`** — the feature registry. Each of the 49 features is a data-driven
entry (event types, key, window, filter, aggregate, whether the current event counts),
so a feature is defined once rather than in a hand-written branch.

**`app/rules.py`** — the condition evaluator. It walks the compiled condition tree and
applies the ten operators with the strict semantics the Rule Language states: JSON
booleans are not numbers, and a missing or wrongly typed fact makes a leaf false.

**`app/compiler.py`** — the rule compiler. It turns a rule text written in English into
the compiled-rule JSON with an LLM call, validating the answer, caching it by
`sha256(text)`, and falling back to the offline compiler when the provider cannot be
reached.

**`app/keywords.py`** — the keyword table. It holds every keyword a rule may read,
generated from the Rule Language's keyword table, together with the plain-language
meaning of each one. It is the source of the compiler's system prompt.

---

## Key design decisions

- **Validation happens before sequencing.** An invalid event is rejected with `400`
  before it enters the night, so it changes no state, is not stored and does not consume
  its sequence number. Otherwise a bad event would leave a hole in the sequence that
  the night would have to wait for.

- **All state changes happen in one ordered loop per night.** Every event is processed
  by a single worker task in sequence order, so a burst of concurrent requests on one
  account cannot overdraw it — the balance is checked and changed once, in order.

- **A missing sequence is skipped after a timeout, not waited for forever.** When the
  next seq is absent but later ones are pending, the night waits
  `config.gap_timeout_ms` from the moment the gap was first detected, then records the
  slot as skipped and moves on. A late copy of a skipped seq gets `409 STALE_SEQ`
  instead of being processed out of order.

- **A duplicate returns the stored first response.** A repeated seq with the same
  payload gets exactly the first answer, including a `422`, even if the rules changed
  since. This keeps replays idempotent and makes a retry safe.

- **The feature registry is data-driven.** Each feature is one table entry, so the
  window, the key and the aggregation are stated once and cannot drift between two
  similar features such as `f.out_sum_30m` and `f.out_sum_30m_inc`.

- **The operator semantics are strict.** For every operator except `is_missing`, a
  leaf is false when the fact is missing, null or of the wrong type — including `neq`
  and `not_in`, which are easy to get wrong. JSON booleans are their own type and are
  never treated as numbers.

- **The rule compiler is cached, bounded and has an offline fallback.** Compilations
  are cached by `sha256(text)` across sessions, one call times out after 5 s with one
  retry inside a 6.5 s total, and if the provider fails after the retry the offline
  compiler answers instead — so a provider outage does not turn every rule update into
  a `422`.

- **Exactly one worker.** All state is in memory and each night is processed by one
  ordered loop. A second worker would split a night across two processes and break the
  ordering, the balances and the idempotency.

---

## The one assumption we made

The contest documents do not define precisely how several matched rules combine. We
chose this rule:

- The final decision is the **most severe** matched decision, in the order
  `DECLINE > HOLD > APPROVE`.
- `reason_codes` holds the reasons of the matched rules whose decision equals that
  final decision, in evaluation order, de-duplicated.
- `matched_rules` lists the ids of all matched rules in evaluation order.
- If no rule matched, the ruleset's default decision and reason are used, and
  `matched_rules` is empty.

This aggregation lives in **one function**, `_evaluate_ruleset` in `app/engine.py`,
with the severity map `SEVERITY = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}` beside it,
so it is easy to find and easy to change if the judges expect something else.

---

## Tech stack

| Component | Version |
| --- | --- |
| Python | 3.11.9 (the version pinned in `render.yaml`) |
| FastAPI | 0.115.6 |
| uvicorn | 0.34.0 |
| httpx | 0.28.1 |
| python-dotenv | 1.0.1 |
| pytest | 8.3.4 |
| pytest-asyncio | 0.25.0 |

State is in memory only. `asyncio` drives the per-night sequencer.

---

## Setup and run locally

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy the template and fill it in:

```bash
cp .env.example .env
```

`.env` is gitignored and is never committed.

| Variable | Meaning | Value to use |
| --- | --- | --- |
| `LLM_API_KEY` | The API key of the runtime LLM that compiles the rules. | *your key* |
| `LLM_BASE_URL` | The **base** URL of the provider. The style adds the path. | *your base URL* |
| `LLM_MODEL` | The model that compiles a rule text. | *your model id* |
| `LLM_API_STYLE` | `openai` or `anthropic`. Decides the endpoint path and the auth header. | `openai` |

With `LLM_API_STYLE=openai` the service posts to `{LLM_BASE_URL}/chat/completions`
with an `Authorization: Bearer` header and reads `choices[0].message.content`. With
`anthropic` it posts to `{LLM_BASE_URL}/v1/messages` with an `x-api-key` header and
reads `content[0].text`.

Run the service:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

**Exactly one worker is required** (see the design decisions above).

Run the tests:

```bash
pytest -q
```

Run the Night 0 replay against a running service:

```bash
uvicorn app.main:app --port 8000 --workers 1 &
python tests/replay_night.py --base http://127.0.0.1:8000
```

### Without an LLM key

If `LLM_API_KEY` is not set, the service falls back to `app/local_compiler.py`, a small
deterministic compiler that knows the rule texts of the companion file, so the API
stays usable end to end offline. A rule text the offline compiler does not know is a
`422 COMPILATION_FAILED`, exactly as a failed LLM call would be.

---

## Deployment

`render.yaml` describes a Render web service:

- `runtime: python`, `plan: free`, `region: singapore`
- build: `pip install -r requirements.txt`
- start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- health check path: `/health`

Set the environment variables in the **Render dashboard**, with `LLM_API_KEY` as a
secret (`sync: false`), so the key is never committed. The service keeps its state in
memory only, so it starts cold and every night begins fresh.

---

## Testing

### Unit tests

`pytest -q` runs **137 tests**, all passing:

| File | Tests | Covers |
| --- | --- | --- |
| `tests/test_engine.py` | 69 | the pipeline, the ledger, the sequencer, the HTTP contract |
| `tests/test_features.py` | 37 | the feature registry and the window semantics |
| `tests/test_compiler.py` | 31 | the compiler, the request shapes, the offline fallback |

They cover the strict operator semantics (booleans are not numbers, missing facts with
`neq` / `not_in`), the inclusive window edges, the hold capacity per Dhaka hour, a
freeze followed by `ACCOUNT_FROZEN`, `INSUFFICIENT_FUNDS`, the analyst verdicts
(release, capture, `INTERNAL` credit), the confirmed fraud payee, a duplicate returning
an identical response, `PAYLOAD_MISMATCH`, the gap timeout followed by `STALE_SEQ`, and
30 concurrent withdrawals that never overdraw an account.

### The Night 0 replay

`tests/replay_night.py` replays `docs/Night_Watch_Night_0.json` against a running
service. A delivery of a `seq` wave is sent on its own; a delivery of an `ooo` wave is
sent concurrently with the others of its wave, in the order the wave lists, about 30 ms
apart.

It compares the status, `decision`, `reason_codes`, `matched_rules`, `actions`,
`balance_after` and every key of `facts` (the `explanation` is not graded), and prints
a clear diff when something does not match.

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

## AI tools used

- **Puku Editor** — the AI coding assistant and IDE this service was written in.
- **Claude** — used for the planning and the code review of the implementation.
- **At runtime**, the service calls an LLM (**Google Gemini**, through its
  OpenAI-compatible API) to compile the desk's rule texts into compiled rules.

Every team member can explain the code.

---

## Credits and third-party libraries

- **FastAPI**, **uvicorn**, **httpx**, **python-dotenv**, **pytest** and
  **pytest-asyncio** — the third-party libraries this service is built on.
- **Google Gemini API** — the runtime LLM that compiles the rule texts.
- The Problem Statement, the Rule Language and the Night 0 companion file come from
  the **RUET CSE Fest 2K27 AI Hackathon**, organised by the Department of CSE, RUET,
  sponsored by **Pubali Bank PLC**. These companion files are **not included in this
  repository**: the `docs/` directory is gitignored.

Byte City Bank is fictional and all data is synthetic.

---

## Team

- **Team name:** *REPLACE WITH THE TEAM NAME*
- **Members:** *REPLACE WITH THE MEMBER NAMES*
