"""The rule texts the simulation uses, and their compiled form.

The compiled JSON here is written by hand from the Keyword Table (Rule
Language Section 2), NOT taken from the implementation. It is what the
hidden-grader simulation expects the engine to do, and it is what the
stub compiler (tests/hidden_sim_server.py) answers with when the runtime
LLM cannot be reached.
"""

from __future__ import annotations

from typing import Any


def _leaf(fact: str, op: str, value: Any) -> dict[str, Any]:
    return {"fact": fact, "op": op, "value": value}


def _all(*children: dict[str, Any]) -> dict[str, Any]:
    return {"all": list(children)}


def _any(*children: dict[str, Any]) -> dict[str, Any]:
    return {"any": list(children)}


def _not(child: dict[str, Any]) -> dict[str, Any]:
    return {"not": child}


def _rule(
    when: dict[str, Any],
    decision: str = "HOLD",
    reason: str = "MULE_ACTIVITY",
    freeze: bool = False,
    stop: bool = False,
) -> dict[str, Any]:
    return {
        "when": when,
        "then": {"decision": decision, "reason": reason, "freeze": freeze},
        "stop": stop,
    }


# --- The rule texts of the rule-engine scenarios --------------------------------
#
# The key is the exact text the simulation sends; the value is the compiled
# rule the Keyword Table says it must become.

RULE_TEXTS: dict[str, dict[str, Any]] = {}


def _add(text: str, compiled: dict[str, Any]) -> None:
    RULE_TEXTS[text] = compiled


# eq / neq on the amount.
_add(
    "Hold it as mule activity when the amount is the number 500, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "eq", 500)),
)
_add(
    "Hold it as mule activity when the amount is not equal to the number 500, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "neq", 500)),
)
# gt / gte / lt / lte.
_add(
    "Hold it as mule activity when the amount is more than 500, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "gt", 500)),
)
_add(
    "Hold it as mule activity when the amount is 500 or more, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "gte", 500)),
)
_add(
    "Hold it as mule activity when the amount is less than 500, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "lt", 500)),
)
_add(
    "Hold it as mule activity when the amount is 500 or less, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "lte", 500)),
)
# in / not_in on the rail.
_add(
    'Hold it as mule activity when the rail is one of these: "NPSB", "BEFTN", '
    "and keep checking the rest.",
    _rule(_leaf("event.rail", "in", ["NPSB", "BEFTN"])),
)
_add(
    'Hold it as mule activity when the rail is none of these: "NPSB", "BEFTN", '
    "and keep checking the rest.",
    _rule(_leaf("event.rail", "not_in", ["NPSB", "BEFTN"])),
)
# contains_any.
_add(
    'Hold it as mule activity when the memo contains any of these, '
    'ignoring case: "URGENT", and keep checking the rest.',
    _rule(_leaf("event.memo", "contains_any", ["URGENT"])),
)
_add(
    'Hold it as mule activity when the memo contains any of these, '
    'ignoring case: "জরুরি", and keep checking the rest.',
    _rule(_leaf("event.memo", "contains_any", ["জরুরি"])),
)
# is_missing.
_add(
    "Hold it as mule activity when the memo is missing or null, "
    "and keep checking the rest.",
    _rule(_leaf("event.memo", "is_missing", None)),
)
# all.
_add(
    'Hold it as mule activity when the amount is 500 or more and the rail is '
    'one of these: "NPSB", and keep checking the rest.',
    _rule(_all(
        _leaf("event.amount", "gte", 500),
        _leaf("event.rail", "in", ["NPSB"]),
    )),
)
# any.
_add(
    'Hold it as mule activity when either the amount is 500 or more or the rail '
    'is one of these: "RTGS", and keep checking the rest.',
    _rule(_any(
        _leaf("event.amount", "gte", 500),
        _leaf("event.rail", "in", ["RTGS"]),
    )),
)
# not.
_add(
    "Hold it as mule activity when it is not the case that the amount is the "
    "number 500, and keep checking the rest.",
    _rule(_not(_leaf("event.amount", "eq", 500))),
)
_add(
    'Hold it as mule activity when it is not the case that the memo is the '
    'string "x", and keep checking the rest.',
    _rule(_not(_leaf("event.memo", "eq", "x"))),
)
# stop true and stop false.
_add(
    "Hold it as mule activity when the amount is the number 500, and "
    "don't check any further rules.",
    _rule(_leaf("event.amount", "eq", 500), stop=True),
)
_add(
    "Hold it as mule activity when the amount is the number 500, and "
    "keep checking the rest.",
    _rule(_leaf("event.amount", "eq", 500), stop=False),
)
# decline / freeze.
_add(
    "Decline it as card testing when the amount is the number 500, and "
    "keep checking the rest.",
    _rule(_leaf("event.amount", "eq", 500), decision="DECLINE",
          reason="CARD_TESTING"),
)
# Types: a boolean compared with the number 1 never matches.
_add(
    "Hold it as mule activity when the payee is new is the number 1, "
    "and keep checking the rest.",
    _rule(_leaf("counterparty.is_new", "eq", 1)),
)
_add(
    "Hold it as mule activity when the payee is new is true, "
    "and keep checking the rest.",
    _rule(_leaf("counterparty.is_new", "eq", True)),
)
# A missing fact with neq / not_in: the leaf is false.
_add(
    'Hold it as mule activity when the memo is not equal to the string "x", '
    "and keep checking the rest.",
    _rule(_leaf("event.memo", "neq", "x")),
)
_add(
    'Hold it as mule activity when the memo is none of these: "x", '
    "and keep checking the rest.",
    _rule(_leaf("event.memo", "not_in", ["x"])),
)
# A number compared with a string.
_add(
    'Hold it as mule activity when the amount is the string "500", '
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "eq", "500")),
)
# gt with a string fact.
_add(
    "Hold it as mule activity when the rail is more than 1, "
    "and keep checking the rest.",
    _rule(_leaf("event.rail", "gt", 1)),
)
# An unknown fact name.
_add(
    "Hold it as mule activity when the risk score is more than 50, "
    "and keep checking the rest.",
    _rule(_leaf("unknown.risk_score", "gt", 50)),
)
# in with an element of a different type.
_add(
    'Hold it as mule activity when the amount is one of these: "500", '
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "in", ["500"])),
)
# contains_any on a number.
_add(
    'Hold it as mule activity when the amount contains any of these, '
    'ignoring case: "5", and keep checking the rest.',
    _rule(_leaf("event.amount", "contains_any", ["5"])),
)
# contains_any with an empty-string element.
_add(
    'Hold it as mule activity when the memo contains any of these, '
    'ignoring case: "", and keep checking the rest.',
    _rule(_leaf("event.memo", "contains_any", [""])),
)

# --- The rules of the mechanics scenarios ---------------------------------------

# A rule that holds every outgoing payment.
_add(
    "Hold it as mule activity when the amount is more than 0, "
    "and keep checking the rest.",
    _rule(_leaf("event.amount", "gt", 0)),
)
# A rule that declines and freezes every outgoing payment.
_add(
    "Decline it as mule activity when the amount is more than 0, "
    "freeze the account, and don't check any further rules.",
    _rule(_leaf("event.amount", "gt", 0), decision="DECLINE",
          reason="MULE_ACTIVITY", freeze=True, stop=True),
)
# A rule that holds transfers to a payee the customer never paid.
_add(
    "Hold it as mule activity when the payee is new, "
    "and keep checking the rest.",
    _rule(_leaf("counterparty.is_new", "eq", True)),
)
# A rule that holds INTERNAL transfers.
_add(
    'Hold it as mule activity when the rail is one of these: "INTERNAL", '
    "and keep checking the rest.",
    _rule(_leaf("event.rail", "in", ["INTERNAL"])),
)
# The rules that use a feature by name (the feature scenarios).
# Their text names the feature, so they are matched by name below.

# --- The feature-reading rule texts ---------------------------------------------
#
# One text per feature: the compiled rule reads that feature and compares it
# with the number 0, so the value shows up in the response's facts.

FEATURE_TEXTS: dict[str, str] = {
    feature: (
        "Approve it with no fraud reason when the number that the feature "
        f"{feature} reads is the number 0, and keep checking the rest."
    )
    for feature in [
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
        "f.card_count_10m", "f.card_max_120m", "f.card_max_30m",
        "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m",
        "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m",
        "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
        "f.devices_60m", "f.failed_25m", "f.failed_logins_20m",
        "f.failed_logins_30m", "f.failed_logins_45m", "f.failed_logins_60m",
        "f.last_memo", "f.last_out_memo", "f.last_reset_method",
        "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login",
        "f.mins_since_out", "f.mins_since_reset", "f.mins_since_sim_swap",
        "f.new_device", "f.out_cnt_60m", "f.out_count_10m",
        "f.out_count_15m", "f.out_count_20m", "f.out_count_25m",
        "f.out_count_30m", "f.out_new_sum_90m", "f.out_sum_15m",
        "f.out_sum_30m", "f.out_sum_30m_inc", "f.out_sum_60m", "f.out_sum_90m",
        "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m",
        "f.small_card_10m", "f.tr_max_60m",
    ]
}
