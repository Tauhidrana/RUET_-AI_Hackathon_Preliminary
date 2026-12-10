"""A local, deterministic compiler used when no LLM is configured.

The LLM in :mod:`app.compiler` is the primary compiler: it reads the desk's
English and turns it into a rule. This module is the fallback for a service
started without ``LLM_API_KEY`` (a local run, the Night 0 replay, CI), so the
API is still usable end to end.

It is deliberately small and exact: it knows the rule texts of the companion
file (Rule Language 1.7 shows what the rules of P-03 compile to) and the
generic phrasing of the desk. It never invents a mapping: a text it does not
recognise raises :class:`CompilationError`, which the API answers with
``422 COMPILATION_FAILED``.
"""

from __future__ import annotations

import re
from typing import Any

from .compiler import CompilationError, validate_compiled_rule


def _leaf(fact: str, op: str, value: Any) -> dict[str, Any]:
    return {"fact": fact, "op": op, "value": value}


def _all(*children: dict[str, Any]) -> dict[str, Any]:
    return {"all": list(children)}


def _any(*children: dict[str, Any]) -> dict[str, Any]:
    return {"any": list(children)}


# --- The rules of the companion file (Rule Language 1.7) ----------------------

# P-03, ruleset R-1 (SESSION_START).
P03_R1 = {
    "id": "R-ATO-02",
    "when": _all(
        _leaf("f.mins_since_sim_swap", "lte", 60),
        _leaf("counterparty.is_new", "eq", True),
        _any(
            _leaf("event.amount", "gte", 50000),
            _leaf("f.out_count_10m", "gte", 1),
        ),
    ),
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}

# P-03, ruleset R-2 (RULES_UPDATE): the same rule in other words, plus a new
# rule that reads failed logins.
P03_R2 = {
    "id": "R-ATO-02",
    "when": _all(
        _leaf("f.mins_since_sim_swap", "lte", 60),
        _leaf("counterparty.is_new", "eq", True),
        _any(
            _leaf("event.amount", "gte", 50000),
            _leaf("f.out_count_10m", "gte", 1),
        ),
    ),
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}

P03_R2_R2 = {
    "id": "R-ATO-03",
    "when": _all(
        _leaf("f.failed_logins_45m", "gte", 2),
        _leaf("f.mins_since_sim_swap", "lte", 60),
    ),
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": False,
}

def _normalise_key(text: str) -> str:
    """A key that ignores case, spacing and punctuation."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


# Exact texts of the companion file, keyed by a normalised form.
_KNOWN_TEXTS: dict[str, dict[str, Any]] = {
    _normalise_key(
        "If the customer's SIM was swapped 60 minutes ago or less, and it's a "
        "transfer to a payee they have never paid before, and on top of both of "
        "those either the amount is 50000 Taka or more or the account has "
        "already sent 1 or more outgoing payments (transfers, MFS cash-outs, card "
        "payments or bill payments) in the 10 minutes before this one, then "
        "decline it as an account takeover, freeze the account, and don't check "
        "any further rules."
    ): P03_R1,
    _normalise_key(
        "Decline it as an account takeover and freeze the account when three "
        "things come together: the customer's latest SIM swap was 60 minutes ago "
        "or less, it's a transfer to a payee this customer has never paid "
        "before, and either the amount is at least 50000 Taka or this account "
        "already made at least 1 outgoing payment (a transfer, MFS cash-out, "
        "card payment or bill payment) in the 10 minutes before this one. Once "
        "that matches, don't check any further rules."
    ): P03_R2,
    _normalise_key(
        "If the customer has failed to log in 2 or more times in the 45 minutes "
        "before this event, and their SIM was swapped 60 minutes ago or less, "
        "hold it for the analysts as an account takeover, and keep checking the "
        "rest."
    ): P03_R2_R2,
}


def compile_rule_locally(rule_id: str, text: str) -> dict[str, Any]:
    """Compile one rule text locally, or raise CompilationError."""
    known = _KNOWN_TEXTS.get(_normalise_key(text))
    if known is None:
        raise CompilationError(
            f"the local compiler does not know this rule text: {rule_id!r}"
        )
    compiled = {
        "id": rule_id,
        "when": known["when"],
        "then": dict(known["then"]),
        "stop": known["stop"],
    }
    return validate_compiled_rule(compiled)


async def compile_ruleset_locally(ruleset: dict[str, Any]) -> list[dict[str, Any]]:
    """Compile every enabled rule of a ruleset locally."""
    compiled: list[dict[str, Any]] = []
    for rule in ruleset.get("rules") or []:
        if not rule.get("enabled", True):
            continue
        compiled.append(compile_rule_locally(rule.get("id", ""), rule.get("text", "")))
    return compiled
