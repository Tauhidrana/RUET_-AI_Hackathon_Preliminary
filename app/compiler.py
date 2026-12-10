"""Rule compiler: spoken English -> compiled rule JSON.

The desk speaks its rules (Rule Language 1.7). This module turns an English
rule text into the exact rule the engine runs, using an LLM call, the full
keyword table and the desk's published conventions.

Design notes:

- Compilation is cached by ``sha256(text)`` across sessions, so the same rule
  text is never compiled twice.
- The rules of a ruleset are compiled in parallel with ``asyncio.gather``.
- Compilation starts as soon as a RULES_UPDATE / SESSION_START arrives, before
  the event's turn in the sequence, so the 8-second budget is not spent
  waiting.
- The HTTP call is made with httpx; the API key never touches the repository.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from typing import Any

import httpx

from .keywords import (
    BUILTIN_KEYWORDS,
    DECISIONS,
    FEATURE_KEYWORDS,
    REASONS,
    keyword_table_markdown,
)
from .rules import OPERATORS

# --- Configuration ------------------------------------------------------------

logger = logging.getLogger("nightwatch.compiler")


def _load_dotenv() -> None:
    """Load a local .env file, if python-dotenv is installed.

    Real environment variables always win: the Render service sets the key as
    a secret and never ships a .env file.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    try:
        load_dotenv(override=False)
    except OSError:
        # A malformed or unreadable .env must never stop the service.
        pass


_load_dotenv()

# "openai" posts to {LLM_BASE_URL}/chat/completions with a bearer token.
# "anthropic" posts to {LLM_BASE_URL}/v1/messages with an x-api-key header.
LLM_API_STYLE = os.environ.get("LLM_API_STYLE", "").strip().lower()
if not LLM_API_STYLE:
    # Backwards compatibility: the older LLM_PROVIDER variable.
    LLM_API_STYLE = os.environ.get("LLM_PROVIDER", "anthropic").strip().lower()
if LLM_API_STYLE in ("claude", "google", "gemini"):
    # Google Gemini's OpenAI-compatible route speaks the openai shape.
    LLM_API_STYLE = "openai"

LLM_MODEL = os.environ.get("LLM_MODEL", "claude-sonnet-4-5").strip()
LLM_API_KEY = os.environ.get("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.environ.get(
    "LLM_BASE_URL",
    "https://api.anthropic.com",
).strip().rstrip("/")

LLM_PROVIDER = LLM_API_STYLE  # kept for callers that still read the old name

# Per-call timeout and the total budget for one rule (one retry allowed).
CALL_TIMEOUT_S = float(os.environ.get("LLM_CALL_TIMEOUT_S", "5.0"))
TOTAL_BUDGET_S = float(os.environ.get("LLM_TOTAL_BUDGET_S", "6.5"))

MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "2000"))


class CompilationError(Exception):
    """Raised when a ruleset cannot be compiled (=> 422 COMPILATION_FAILED)."""


# --- The prompt ---------------------------------------------------------------

SYSTEM_PROMPT = f"""You are the compiler of Night Watch, a bank's real-time fraud rule engine.

You receive ONE rule, written in natural English exactly as a risk officer
would say it out loud. You must turn it into exactly one compiled rule, as
JSON, in the schema below. The wording of a rule changes from rule to rule;
only its meaning is fixed. Every text means exactly one rule.

# Compiled rule schema

{{
  "id": "<the rule's id, echoed unchanged>",
  "when": <condition>,
  "then": {{ "decision": "APPROVE|HOLD|DECLINE", "reason": "<reason>", "freeze": <true|false> }},
  "stop": <true|false>
}}

A condition is exactly one of:

{{"fact": "<keyword>", "op": "<operator>", "value": <value>}}
{{"all": [<condition>, ...]}}
{{"any": [<condition>, ...]}}
{{"not": <condition>}}

An empty "all" is true. An empty "any" is false. A "not" is said once over the
whole group it covers.

# Operators

- eq, neq: the fact and the value must have the same JSON type. Strings are
  compared exactly: case-sensitive, no trimming.
- gt, gte, lt, lte: numeric comparison. The fact must be a number.
- in, not_in: the value is an array. The fact equals one / none of the
  elements. An empty array: "in" is false, "not_in" is true.
- contains_any: the value is an array of strings. After Unicode NFC
  normalization and lower-casing of both sides, the fact contains at least one
  element as a substring. An empty array is false.
- is_missing: the value is ignored. The fact is missing or null.

For every operator except is_missing, the leaf is FALSE if the fact is missing,
null, or of a type the operator or value does not accept. This includes neq and
not_in. A surrounding "not" then turns that false into true, and that is
intended. Anything the keyword table does not define counts as missing. A fact
that does not apply to the event (for example the merchant's category on a
TRANSFER) is missing.

JSON has strings, numbers and booleans, and booleans are NOT numbers. So a
rule that says "whether the payee is new equals the number 1" never matches,
even when the payee is new: {{"fact": "counterparty.is_new", "op": "eq", "value": 1}}.

# The keyword table

Every keyword a rule can use is listed below. You may not use anything else.

{keyword_table_markdown()}

# How the desk speaks

- Names: never a code name (no fact, feature, field or event-type keyword, no
  rule id). Everything is named by its meaning, with enough detail that
  exactly one keyword of the table fits. "the number of outgoing payments
  (transfers, MFS cash-outs, card payments or bill payments) from the same
  account in the 10 minutes before this one" is f.out_count_10m. Outgoing
  payments are always said with their four kinds.
- Numbers: in digits, exactly as in the rule: 50000, 60, -5. Never spelled
  out, rounded, abbreviated (50k, "an hour") or with separators. "Taka" or
  "minutes" may follow.
- Open text values: memo words, names, places, merchant and biller categories,
  reset methods: in double quotes, exactly, with case, spacing and Bangla kept:
  "Cash", "GROCERY".
- Published enum values: rails, segments, age bands, entry modes, verdicts may
  be said in plain words that fit exactly one value: "sent by RTGS" ->
  event.rail eq "RTGS"; "elderly customers" -> event.customer.segment eq
  "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+".
- Types: booleans are true / false; null is null. When a value's type differs
  from what the fact holds, the type is named: "the number 1", "the string
  \\"7000\\"".
- Boundaries: gte: "X or more", "at least X".
  lte: "X or less", "no more than X".
  gt: "more than X".
  lt: "less than X".
  Never "over", "under", "above", "below", "up to", "within", "between",
  "around", "about", or anything vague.
- Not and missing: neq: "is not equal to", "is something other than". not:
  "it is not the case that ...", said once over the whole group it covers.
  is_missing: "is missing or null". "Unless" is never used.
- Lists: every element, in order: "is one of", "is none of", also for a list of
  one element ("is none of these: \\"BD\\""); "is not equal to" is only ever
  neq. contains_any: "contains any of these, ignoring case: ...". An empty
  list or group is said as one, with what it gives: "one of an empty list of
  values, which is never true", "all of an empty list of conditions are met,
  which is always true".
- Grouping: never a bare "A and B or C". Nested all / any are said as "both
  ... and ...", "either ... or ...", "all of these: ...", "any one of these:
  ...", or a spoken list ("three things: ...").
- Nothing extra: every part of the condition is said, and nothing else: no
  purpose ("this one is about SIM swaps"), no extra condition.
- Windows and the current event: a feature's window and whether the current
  event counts are part of the feature's definition, so pick the feature whose
  window and whose "the current event also counts" wording matches the text
  exactly. A feature whose row says "The current event also counts if it
  qualifies" includes the current event; a feature whose row says "The
  current event does not count" does not. Two features can differ only in
  this, for example f.out_sum_30m (the current event does not count) and
  f.out_sum_30m_inc (the current event also counts).

The outcome is always said completely, once, with these words (the form may
vary, never the word):

- Decision: approve it / hold it (for the analysts) / decline it. Said even
  when it equals the default.
- Reason: "as an account takeover", "as mule activity", "as a social
  engineering scam", "as card testing", "as a dormant reactivation"; NONE:
  "with no fraud reason".
- Freeze: true is "and freeze the account". Otherwise nothing is said.
- Stop: true is "and don't check any further rules". false is "and keep
  checking the rest". Always said.

The words "stop", "block", "reject", "flag" and "allow" are never used for an
outcome.

If the text mentions something that is NOT in the keyword table (a risk score,
an unsupported window), use a fact name like "unknown.<slug>" where <slug> is
a short snake_case slug of the phrase. It will read as a missing fact. Never
invent mappings.

# Examples

Rule text:
"If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer
to a payee they have never paid before, and on top of both of those either the
amount is 50000 Taka or more or the account has already sent 1 or more outgoing
payments (transfers, MFS cash-outs, card payments or bill payments) in the 10
minutes before this one, then decline it as an account takeover, freeze the
account, and don't check any further rules."

Compiled rule:
{{
  "id": "R-ATO-02",
  "when": {{ "all": [
    {{ "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 }},
    {{ "fact": "counterparty.is_new", "op": "eq", "value": true }},
    {{ "any": [
      {{ "fact": "event.amount", "op": "gte", "value": 50000 }},
      {{ "fact": "f.out_count_10m", "op": "gte", "value": 1 }}
    ] }}
  ] }},
  "then": {{ "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true }},
  "stop": true
}}

Rule text:
"Decline it as an account takeover and freeze the account when three things
come together: the customer's latest SIM swap was 60 minutes ago or less, it's
a transfer to a payee this customer has never paid before, and either the
amount is at least 50000 Taka or this account already made at least 1 outgoing
payment (a transfer, MFS cash-out, card payment or bill payment) in the 10
minutes before this one. Once that matches, don't check any further rules."

Compiled rule:
{{
  "id": "R-ATO-02",
  "when": {{ "all": [
    {{ "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 }},
    {{ "fact": "counterparty.is_new", "op": "eq", "value": true }},
    {{ "any": [
      {{ "fact": "event.amount", "op": "gte", "value": 50000 }},
      {{ "fact": "f.out_count_10m", "op": "gte", "value": 1 }}
    ] }}
  ] }},
  "then": {{ "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true }},
  "stop": true
}}

Rule text:
"If the customer has failed to log in 2 or more times in the 45 minutes before
this event, and their SIM was swapped 60 minutes ago or less, hold it for the
analysts as an account takeover, and keep checking the rest."

Compiled rule:
{{
  "id": "R-ATO-03",
  "when": {{ "all": [
    {{ "fact": "f.failed_logins_45m", "op": "gte", "value": 2 }},
    {{ "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 }}
  ] }},
  "then": {{ "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER" }},
  "stop": false
}}

# Output

Reply with the compiled rule as a single JSON object and nothing else. No
markdown fences, no commentary."""


USER_PROMPT_TEMPLATE = """Rule id: {rule_id}
Rule text: {text}

Compile this rule into the compiled-rule JSON."""


# --- Validation ---------------------------------------------------------------

_ALLOWED_FACTS = set(BUILTIN_KEYWORDS) | set(FEATURE_KEYWORDS)


def _validate_condition(condition: Any, depth: int = 0) -> None:
    if depth > 5:
        raise CompilationError("condition nested too deeply")
    if not isinstance(condition, dict):
        raise CompilationError("condition must be an object")

    if "all" in condition or "any" in condition:
        key = "all" if "all" in condition else "any"
        children = condition[key]
        if not isinstance(children, list):
            raise CompilationError(f"{key} must be a list")
        for child in children:
            _validate_condition(child, depth + 1)
        return

    if "not" in condition:
        _validate_condition(condition["not"], depth + 1)
        return

    fact = condition.get("fact")
    op = condition.get("op")
    if not isinstance(fact, str) or not isinstance(op, str):
        raise CompilationError("leaf needs fact and op")
    if op not in OPERATORS:
        raise CompilationError(f"unknown operator {op!r}")
    if "value" not in condition:
        raise CompilationError("leaf needs a value")
    if not (fact.startswith("event.") or fact.startswith("unknown.") or fact in _ALLOWED_FACTS):
        raise CompilationError(f"unknown fact {fact!r}")


def validate_compiled_rule(rule: Any) -> dict:
    """Validate the shape of a compiled rule; raise CompilationError if bad."""
    if not isinstance(rule, dict):
        raise CompilationError("compiled rule must be an object")

    rule_id = rule.get("id")
    if not isinstance(rule_id, str):
        raise CompilationError("compiled rule needs a string id")

    _validate_condition(rule.get("when"))

    then = rule.get("then")
    if not isinstance(then, dict):
        raise CompilationError("compiled rule needs a then object")
    decision = then.get("decision")
    if decision not in DECISIONS:
        raise CompilationError(f"unknown decision {decision!r}")
    reason = then.get("reason")
    if reason not in REASONS:
        raise CompilationError(f"unknown reason {reason!r}")
    freeze = then.get("freeze", False)
    if not isinstance(freeze, bool):
        raise CompilationError("freeze must be a boolean")
    stop = rule.get("stop")
    if not isinstance(stop, bool):
        raise CompilationError("stop must be a boolean")

    return {
        "id": rule_id,
        "when": rule["when"],
        "then": {"decision": decision, "reason": reason, "freeze": freeze},
        "stop": stop,
    }


# --- The LLM call -------------------------------------------------------------


def _build_request(rule_id: str, text: str) -> dict:
    if LLM_API_STYLE == "anthropic":
        return {
            "model": LLM_MODEL,
            "max_tokens": MAX_TOKENS,
            "temperature": 0,
            "system": SYSTEM_PROMPT,
            "messages": [
                {"role": "user", "content": USER_PROMPT_TEMPLATE.format(rule_id=rule_id, text=text)}
            ],
        }
    # OpenAI-compatible providers (also the default fallback shape).
    return {
        "model": LLM_MODEL,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_PROMPT_TEMPLATE.format(rule_id=rule_id, text=text)},
        ],
    }


def _extract_text(payload: dict) -> str:
    if LLM_API_STYLE == "anthropic":
        parts = payload.get("content") or []
        return "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    choices = payload.get("choices") or []
    if not choices:
        raise CompilationError("LLM returned no choices")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    # Some OpenAI-compatible gateways answer with a list of content parts.
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return ""


def _parse_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        # Strip a markdown fence if the model produced one anyway.
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise CompilationError("LLM did not return JSON") from None
        try:
            payload = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            raise CompilationError("LLM did not return JSON") from None
    if not isinstance(payload, dict):
        raise CompilationError("LLM did not return a JSON object")
    return payload


async def _call_llm(client: httpx.AsyncClient, rule_id: str, text: str) -> dict:
    request = _build_request(rule_id, text)
    headers = {"content-type": "application/json"}
    if LLM_API_STYLE == "anthropic":
        url = f"{LLM_BASE_URL}/v1/messages"
        headers["x-api-key"] = LLM_API_KEY
        headers["anthropic-version"] = "2023-06-01"
    else:
        url = f"{LLM_BASE_URL}/chat/completions"
        headers["authorization"] = f"Bearer {LLM_API_KEY}"

    try:
        response = await client.post(url, json=request, headers=headers)
    except httpx.TimeoutException as exc:
        raise CompilationError("LLM call timed out") from exc
    except httpx.HTTPError as exc:
        # Never log the headers or the key: only the transport error type.
        raise CompilationError(f"LLM transport error: {type(exc).__name__}") from exc

    if response.status_code >= 400:
        # Log the status code only, never the body (it can echo the key).
        logger.warning(
            "LLM call failed: status=%s style=%s model=%s",
            response.status_code,
            LLM_API_STYLE,
            LLM_MODEL,
        )
        raise CompilationError(f"LLM returned HTTP {response.status_code}")

    payload = response.json()
    return _parse_json_object(_extract_text(payload))


async def compile_rule(rule_id: str, text: str) -> dict:
    """Compile one rule text into a validated compiled rule.

    Raises CompilationError when the rule cannot be compiled at all.
    """
    if not LLM_API_KEY:
        # No LLM configured: fall back to the local compiler, so the service
        # still works end to end (local runs, the Night 0 replay, CI).
        from .local_compiler import compile_rule_locally

        return compile_rule_locally(rule_id, text)

    timeout = httpx.Timeout(CALL_TIMEOUT_S, connect=min(CALL_TIMEOUT_S, 3.0))
    async with httpx.AsyncClient(timeout=timeout) as client:
        attempt = 0
        while True:
            attempt += 1
            try:
                payload = await _call_llm(client, rule_id, text)
                return validate_compiled_rule(payload)
            except (CompilationError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                if attempt >= 2 or TOTAL_BUDGET_S <= CALL_TIMEOUT_S * attempt:
                    # The LLM is unusable (timeout, 4xx, 5xx, bad JSON). Try
                    # the offline compiler before giving up, so a provider
                    # outage does not turn every rule update into a 422.
                    from .local_compiler import compile_rule_locally

                    try:
                        fallback = compile_rule_locally(rule_id, text)
                    except CompilationError:
                        raise CompilationError(f"LLM call failed: {exc}") from exc
                    logger.warning(
                        "LLM call failed, used the offline compiler: "
                        "status_or_error=%s",
                        type(exc).__name__,
                    )
                    return fallback
                # One retry, as long as the total budget allows it.
                await asyncio.sleep(0)


# --- Ruleset compilation ------------------------------------------------------


# The compiled rules are cached for the whole process, keyed by sha256(text),
# so the same rule text is never compiled twice, in any session.
_COMPILED_CACHE: dict[str, dict] = {}
_COMPILE_LOCKS: dict[int, dict[str, asyncio.Lock]] = {}


class RuleCompiler:
    """Compiles rulesets, with a process-wide cache keyed by sha256(text)."""

    def __init__(self) -> None:
        self._cache = _COMPILED_CACHE
        self._locks = _COMPILE_LOCKS

    def _cache_key(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get_cached(self, text: str) -> dict | None:
        return self._cache.get(self._cache_key(text))

    async def compile_rule(self, rule_id: str, text: str) -> dict:
        key = self._cache_key(text)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        # One lock per text, per event loop: a lock belongs to the loop it
        # was created in.
        loop = asyncio.get_running_loop()
        locks = self._locks.setdefault(id(loop), {})
        lock = locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            compiled = await compile_rule(rule_id, text)
            self._cache[key] = compiled
            return compiled

    async def compile_ruleset(self, ruleset: dict) -> list[dict]:
        """Compile every enabled rule of a ruleset, in parallel.

        Raises CompilationError if any enabled rule fails.
        """
        rules = ruleset.get("rules") or []
        enabled = [rule for rule in rules if rule.get("enabled", True)]

        results = await asyncio.gather(
            *(self.compile_rule(rule.get("id", ""), rule.get("text", "")) for rule in enabled),
            return_exceptions=True,
        )

        compiled: list[dict] = []
        for rule, result in zip(enabled, results):
            if isinstance(result, BaseException):
                raise CompilationError(f"rule {rule.get('id')!r} failed to compile: {result}")
            compiled.append(result)
        return compiled


# A single shared compiler for the whole service.
COMPILER = RuleCompiler()
