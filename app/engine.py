"""The decision engine and the night's ledger (Problem Statement Section 10).

One session is one simulated night. This module owns the state of a night:
balances, holds, freezes, the ruleset in force and the history of everything
that has happened.

The decision pipeline for a valid, new money event (Problem Statement 10.2):

1. Money coming in. Credit the amount; respond APPROVE with ["NONE"]. No rules.
2. Frozen account. account_id is frozen: DECLINE with ["ACCOUNT_FROZEN"].
3. Funds. Available balance lower than amount: DECLINE with ["INSUFFICIENT_FUNDS"].
4. Rule engine. Evaluate the live ruleset.
5. Hold capacity. The decision is HOLD and this hour's capacity is used up: the
   decision becomes APPROVE and reason_codes becomes ["HOLD_CAPACITY_EXCEEDED"].
   matched_rules does not change.
6. Freeze. The final decision is DECLINE and any matched DECLINE rule has
   "freeze": true: actions = [{"type":"FREEZE","account_id":<account_id>}] and
   the account is frozen.
7. Apply and store. Apply the money effect, set balance_after, and store the
   response under its seq.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .compiler import CompilationError, RuleCompiler
from .features import MISSING, compute_features
from .keywords import BUILTIN_KEYWORDS, FEATURE_KEYWORDS
from .rules import collect_fact_names, evaluate
from .validation import (
    MONEY_EVENT_TYPES,
    MONEY_IN_TYPES,
    MONEY_OUT_TYPES,
    parse_timestamp,
)

# --- Reason codes ------------------------------------------------------------

NONE = "NONE"
ACCOUNT_FROZEN = "ACCOUNT_FROZEN"
INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
HOLD_CAPACITY_EXCEEDED = "HOLD_CAPACITY_EXCEEDED"

# Severity: DECLINE > HOLD > APPROVE (Problem Statement 8.3 semantics).
SEVERITY = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}


def _is_money_out(event_type: str) -> bool:
    return event_type in MONEY_OUT_TYPES


def _is_money_in(event_type: str) -> bool:
    return event_type in MONEY_IN_TYPES


# --- Stored responses --------------------------------------------------------


@dataclass
class StoredResponse:
    """The response stored under a seq, returned verbatim for duplicates."""

    status: int
    body: dict[str, Any]


@dataclass
class PendingHold:
    """A HOLD waiting for an analyst verdict."""

    seq: int
    account_id: str
    amount: int
    reserved: bool = True
    resolved: bool = False
    verdict: str | None = None
    event_type: str | None = None
    rail: str | None = None
    counterparty_account_id: str | None = None


@dataclass
class NightState:
    """All state of one night. Nights are fully isolated from each other."""

    session_id: str
    config: dict[str, Any] = field(default_factory=dict)
    ruleset: dict[str, Any] | None = None  # the compiled ruleset in force
    default: dict[str, Any] = field(default_factory=lambda: {"decision": "APPROVE", "reason": NONE})
    compiled_rules: list[dict[str, Any]] = field(default_factory=list)
    rules_compiled: bool = False

    balances: dict[str, int] = field(default_factory=dict)
    account_customer: dict[str, str] = field(default_factory=dict)
    frozen_accounts: set[str] = field(default_factory=set)
    confirmed_fraud_payees: set[str] = field(default_factory=set)

    hold_capacity_per_hour: int = 5
    gap_timeout_ms: int = 1500

    # seq -> StoredResponse (for idempotent duplicates)
    responses: dict[int, StoredResponse] = field(default_factory=dict)
    # seq -> the raw event payload that produced it (for PAYLOAD_MISMATCH)
    payloads: dict[int, dict[str, Any]] = field(default_factory=dict)
    # seq -> PendingHold
    holds: dict[int, PendingHold] = field(default_factory=dict)
    # seq -> the event that produced the stored response (for ANALYST_VERDICT)
    stored_events: dict[int, dict[str, Any]] = field(default_factory=dict)

    # The night's history, in seq order: every valid, non-duplicate event
    # already processed, whatever decision it got.
    history: list[dict[str, Any]] = field(default_factory=list)

    # Holds used per (date, hour) of the held event's ts, by the Dhaka clock.
    hold_usage: dict[tuple[str, int], int] = field(default_factory=dict)

    @property
    def known_accounts(self) -> set[str]:
        return set(self.balances.keys())

    def account_balance(self, account_id: str) -> int:
        return self.balances.get(account_id, 0)


# --- Rule evaluation ---------------------------------------------------------


def _evaluate_ruleset(
    state: NightState,
    event: dict[str, Any],
    facts: dict[str, Any],
) -> tuple[str, list[str], list[str], list[dict[str, Any]]]:
    """Evaluate the live ruleset against one event.

    Returns (decision, reason_codes, matched_rule_ids, matched_rules).
    """
    matched_rules: list[dict[str, Any]] = []
    matched_ids: list[str] = []

    for rule in state.compiled_rules:
        if evaluate(rule["when"], facts):
            matched_rules.append(rule)
            matched_ids.append(rule["id"])
            if rule.get("stop"):
                break

    if not matched_rules:
        return state.default["decision"], [state.default["reason"]], [], []

    # The final decision is the most severe matched decision.
    final_decision = max((rule["then"]["decision"] for rule in matched_rules), key=lambda d: SEVERITY[d])

    # reason_codes: the reasons of the matched rules whose decision equals the
    # final decision, in order, de-duplicated.
    reason_codes: list[str] = []
    for rule in matched_rules:
        if rule["then"]["decision"] == final_decision:
            reason = rule["then"]["reason"]
            if reason not in reason_codes:
                reason_codes.append(reason)

    return final_decision, reason_codes, matched_ids, matched_rules


def _rule_fact_names(compiled_rules: list[dict[str, Any]]) -> set[str]:
    """Every keyword read by the enabled rules of the live ruleset.

    For evaluation this includes ``event.*`` names; the response's facts
    block echoes only the non-event ones (Problem Statement 8.2).
    """
    names: set[str] = set()
    for rule in compiled_rules:
        collect_fact_names(rule.get("when"), names, include_event=True)
    return names


def _rule_fact_names_to_echo(compiled_rules: list[dict[str, Any]]) -> set[str]:
    """The non-event keywords an enabled rule reads: the response's facts."""
    names: set[str] = set()
    for rule in compiled_rules:
        collect_fact_names(rule.get("when"), names, include_event=False)
    return names


# --- Facts -------------------------------------------------------------------


def _build_facts(
    state: NightState,
    event: dict[str, Any],
    needed: set[str],
) -> dict[str, Any]:
    """Compute the facts the live rules read, for this event.

    Returns a mapping of keyword -> value (None for a missing value).
    """
    facts: dict[str, Any] = {}
    event_type = event["type"]
    event_ts: datetime = event["_ts_dt"]
    money_out = _is_money_out(event_type)

    # event.* facts are read straight off the current event.
    for name in needed:
        if name.startswith("event."):
            facts[name] = _event_field(event, name)

    builtin_needed = {n for n in needed if n in BUILTIN_KEYWORDS}
    feature_needed = {n for n in needed if n in FEATURE_KEYWORDS}
    unknown_needed = {
        n
        for n in needed
        if n not in BUILTIN_KEYWORDS and n not in FEATURE_KEYWORDS and not n.startswith("event.")
    }

    # Built-in facts.
    if "account.balance" in builtin_needed and money_out:
        facts["account.balance"] = state.account_balance(event["account_id"])
    if "txn.hour" in builtin_needed and money_out:
        facts["txn.hour"] = event_ts.hour
    if "txn.geo_is_home" in builtin_needed and money_out:
        geo = event.get("geo")
        customer = event.get("customer")
        home_geo = customer.get("home_geo") if isinstance(customer, dict) else None
        if isinstance(geo, str) and isinstance(home_geo, str):
            facts["txn.geo_is_home"] = geo == home_geo
    if "txn.amount_pct_of_monthly_avg" in builtin_needed and money_out:
        customer = event.get("customer") or {}
        avg = customer.get("avg_monthly_out")
        amount = event.get("amount")
        if isinstance(avg, int) and not isinstance(avg, bool) and isinstance(amount, int) and not isinstance(amount, bool):
            facts["txn.amount_pct_of_monthly_avg"] = (amount * 100) // max(1, avg)
    if "counterparty.is_new" in builtin_needed and event_type == "TRANSFER":
        counterparty = event.get("counterparty") or {}
        # "first_seen is null". The key is required, so it is always there.
        facts["counterparty.is_new"] = counterparty.get("first_seen") is None
    if "counterparty.first_seen_days" in builtin_needed and event_type == "TRANSFER":
        counterparty = event.get("counterparty") or {}
        first_seen = counterparty.get("first_seen")
        # Missing if first_seen is null.
        if isinstance(first_seen, str) and first_seen:
            facts["counterparty.first_seen_days"] = (event_ts.date() - _parse_date(first_seen)).days
    if "counterparty.confirmed_fraud" in builtin_needed and event_type == "TRANSFER":
        counterparty = event.get("counterparty") or {}
        facts["counterparty.confirmed_fraud"] = counterparty.get("account_id") in state.confirmed_fraud_payees
    if "counterparty.mins_since_beneficiary_add" in builtin_needed and event_type == "TRANSFER":
        counterparty = event.get("counterparty") or {}
        payee = counterparty.get("account_id")
        customer = event.get("customer") or {}
        customer_id = customer.get("id")
        latest: datetime | None = None
        for past in state.history:
            if past["type"] != "BENEFICIARY_ADD":
                continue
            past_customer = (past.get("customer") or {}).get("id")
            beneficiary = past.get("beneficiary") or {}
            if past_customer != customer_id:
                continue
            if beneficiary.get("account_id") != payee:
                continue
            if latest is None or past["_ts_dt"] >= latest:
                latest = past["_ts_dt"]
        if latest is not None:
            facts["counterparty.mins_since_beneficiary_add"] = int((event_ts - latest).total_seconds() // 60)

    # Features.
    if feature_needed:
        computed = compute_features(feature_needed, event, state.history)
        facts.update(computed)

    # Anything else (for example "unknown.risk_score") reads as missing.
    for name in unknown_needed:
        facts[name] = None

    return facts


def _parse_date(value: str) -> "datetime.date":  # type: ignore[name-defined]
    from datetime import date

    return date.fromisoformat(value)


def _event_field(event: dict[str, Any], path: str) -> Any:
    """Read event.<dotted.path>. Absent or null is missing (None)."""
    # The keyword starts with "event."; the rest is the path in the event.
    relative = path[len("event.") :] if path.startswith("event.") else path
    current: Any = event
    for part in relative.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    if current is None:
        return None
    return current


# --- The pipeline -------------------------------------------------------------


def _explanation(
    decision: str,
    reason_codes: list[str],
    matched_ids: list[str],
    facts: dict[str, Any],
) -> str:
    if matched_ids:
        head = f"{decision} by {', '.join(matched_ids)} ({', '.join(reason_codes)})"
    else:
        head = f"{decision} ({', '.join(reason_codes)})"
    if facts:
        rendered = ", ".join(f"{k}={_render_fact(v)}" for k, v in facts.items())
        return f"{head}; facts: {rendered}."
    return f"{head}."


def _render_fact(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def process_money_event(
    state: NightState,
    event: dict[str, Any],
) -> dict[str, Any]:
    """Run the pipeline for a money event and return the response body."""
    event_type = event["type"]
    account_id = event["account_id"]
    amount = event["amount"]

    # Step 1: money coming in.
    if _is_money_in(event_type):
        state.balances[account_id] = state.account_balance(account_id) + amount
        return {
            "decision": "APPROVE",
            "reason_codes": [NONE],
            "matched_rules": [],
            "actions": [],
            "balance_after": state.account_balance(account_id),
            "facts": {},
            "explanation": f"Approved money in of {amount} Taka; no rules are evaluated for money coming in.",
        }

    # Step 2: frozen account.
    if account_id in state.frozen_accounts:
        return {
            "decision": "DECLINE",
            "reason_codes": [ACCOUNT_FROZEN],
            "matched_rules": [],
            "actions": [],
            "balance_after": state.account_balance(account_id),
            "facts": {},
            "explanation": f"Declined: account {account_id} is frozen.",
        }

    # Step 3: funds.
    if state.account_balance(account_id) < amount:
        return {
            "decision": "DECLINE",
            "reason_codes": [INSUFFICIENT_FUNDS],
            "matched_rules": [],
            "actions": [],
            "balance_after": state.account_balance(account_id),
            "facts": {},
            "explanation": f"Declined: available balance is below {amount} Taka.",
        }

    # Step 4: rule engine.
    needed = _rule_fact_names(state.compiled_rules)
    facts = _build_facts(state, event, needed)
    decision, reason_codes, matched_ids, matched_rules = _evaluate_ruleset(state, event, facts)

    # The response's facts block echoes only the non-event keywords an
    # enabled rule reads (Problem Statement 8.2).
    echo_names = _rule_fact_names_to_echo(state.compiled_rules)
    echoed_facts = {name: facts.get(name) for name in sorted(echo_names)}

    # Step 5: hold capacity. Only a final HOLD uses capacity.
    if decision == "HOLD":
        hour_key = (event["_ts_dt"].date().isoformat(), event["_ts_dt"].hour)
        used = state.hold_usage.get(hour_key, 0)
        if used >= state.hold_capacity_per_hour:
            decision = "APPROVE"
            reason_codes = [HOLD_CAPACITY_EXCEEDED]
        else:
            state.hold_usage[hour_key] = used + 1

    # Step 6: freeze.
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE":
        should_freeze = any(
            rule["then"]["decision"] == "DECLINE" and rule["then"].get("freeze") for rule in matched_rules
        )
        if should_freeze:
            actions.append({"type": "FREEZE", "account_id": account_id})
            state.frozen_accounts.add(account_id)

    # Step 7: apply the money effect.
    if decision == "APPROVE":
        state.balances[account_id] = state.account_balance(account_id) - amount
        _credit_internal_if_approved(state, event, amount)
    elif decision == "HOLD":
        # A HOLD reserves the amount: it lowers the available balance.
        state.balances[account_id] = state.account_balance(account_id) - amount

    balance_after = state.account_balance(account_id)

    body = {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_ids,
        "actions": actions,
        "balance_after": balance_after,
        "facts": echoed_facts,
        "explanation": _explanation(decision, reason_codes, matched_ids, echoed_facts),
    }

    if decision == "HOLD":
        state.holds[event["seq"]] = PendingHold(
            seq=event["seq"],
            account_id=account_id,
            amount=amount,
            reserved=True,
            event_type=event_type,
            rail=event.get("rail"),
            counterparty_account_id=(event.get("counterparty") or {}).get("account_id"),
        )

    return body


def _credit_internal_if_approved(state: NightState, event: dict[str, Any], amount: int) -> None:
    """An approved INTERNAL transfer credits the receiving A- account at once."""
    if event.get("rail") != "INTERNAL":
        return
    receiver = (event.get("counterparty") or {}).get("account_id")
    if receiver and receiver in state.balances:
        state.balances[receiver] = state.balances[receiver] + amount


def process_non_money_event(state: NightState, event: dict[str, Any]) -> dict[str, Any]:
    """Every non-money event gets the plain ACK (Problem Statement 8.2)."""
    return {
        "decision": "ACK",
        "reason_codes": [NONE],
        "matched_rules": [],
        "actions": [],
    }


# --- Analyst verdicts ---------------------------------------------------------


def process_analyst_verdict(state: NightState, event: dict[str, Any]) -> dict[str, Any]:
    """Apply an analyst verdict to an earlier event (Problem Statement 10.4)."""
    ref_seq = event["ref_seq"]
    verdict = event["verdict"]

    hold = state.holds.get(ref_seq)
    if hold is not None and hold.reserved and not hold.resolved:
        if verdict == "FRAUD":
            # Release the reserved amount back to the sender.
            state.balances[hold.account_id] = state.account_balance(hold.account_id) + hold.amount
            hold.resolved = True
            hold.reserved = False
            hold.verdict = verdict
        else:  # LEGIT: capture. The reservation becomes a final debit.
            hold.resolved = True
            hold.reserved = False
            hold.verdict = verdict
            if hold.rail == "INTERNAL" and hold.counterparty_account_id:
                receiver = hold.counterparty_account_id
                if receiver in state.balances:
                    state.balances[receiver] = state.balances[receiver] + hold.amount

    # A FRAUD verdict on a stored TRANSFER confirms its payee as a fraudster,
    # whatever the decision on that transfer was.
    if verdict == "FRAUD":
        stored = state.stored_events.get(ref_seq)
        if stored is not None and stored.get("type") == "TRANSFER":
            payee = (stored.get("counterparty") or {}).get("account_id")
            if payee:
                state.confirmed_fraud_payees.add(payee)

    return {
        "decision": "ACK",
        "reason_codes": [NONE],
        "matched_rules": [],
        "actions": [],
    }


# --- Top-level per-event processing -------------------------------------------


def process_event(state: NightState, event: dict[str, Any]) -> StoredResponse:
    """Process one event against the night's state and return its response.

    The caller (the sequencer) has already established that this event is
    valid and that its seq has not been used.
    """
    event_type = event["type"]

    if event_type == "ANALYST_VERDICT":
        body = process_analyst_verdict(state, event)
    elif event_type in MONEY_EVENT_TYPES:
        body = process_money_event(state, event)
    else:
        body = process_non_money_event(state, event)

    response = StoredResponse(status=200, body=body)
    state.stored_events[event["seq"]] = event
    state.history.append(event)
    return response


def _payload_for_comparison(event: dict[str, Any]) -> dict[str, Any]:
    """The payload of an event, ignoring received_at (Problem Statement 8.4)."""
    payload = {k: v for k, v in event.items() if k not in ("received_at", "_ts_dt")}
    return payload


# --- Session setup ------------------------------------------------------------


def apply_session_start(state: NightState, config: dict[str, Any], compiled: list[dict] | None) -> None:
    """Set up the night's config, accounts and (compiled) ruleset."""
    state.config = config
    state.hold_capacity_per_hour = config.get("hold_capacity_per_hour", 5)
    state.gap_timeout_ms = config.get("gap_timeout_ms", 1500)

    state.balances = {}
    state.account_customer = {}
    for account in config.get("accounts") or []:
        account_id = account.get("account_id")
        if isinstance(account_id, str):
            state.balances[account_id] = account.get("balance", 0)
            state.account_customer[account_id] = account.get("customer_id", "")

    ruleset = config.get("rules")
    state.ruleset = ruleset
    state.default = dict((ruleset or {}).get("default") or {"decision": "APPROVE", "reason": NONE})
    state.compiled_rules = compiled or []
    state.rules_compiled = compiled is not None
