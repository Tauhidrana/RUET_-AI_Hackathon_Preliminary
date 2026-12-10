"""Rule-engine scenarios for the hidden-grader simulation.

The expected values come from Rule Language Sections 1.3 (conditions) and
1.4 (operators), and from Problem Statement Section 10.2 (the pipeline).

Each scenario uses one rule whose text names the condition under test, so
the answer reveals whether the engine read the fact the way the document
says it must.
"""

from __future__ import annotations

from typing import Any

from hidden_sim import (
    Client,
    Runner,
    new_session,
    ruleset,
    transfer,
    ts,
)


def one_rule(rule_id: str, text: str, priority: int = 10, enabled: bool = True) -> dict[str, Any]:
    return {
        "id": rule_id,
        "priority": priority,
        "enabled": enabled,
        "text": text,
    }


# The desk's wording for each condition, from Rule Language 1.7.
#
# "the number 1" is the integer 1; "true" is the boolean; "the string "7000""
# is the string. A plain enum word names its value.

def text_eq_number(number: int) -> str:
    return (
        f"Hold it as mule activity when the amount is the number {number}, "
        f"and keep checking the rest."
    )


def text_eq_true() -> str:
    return (
        "Hold it as mule activity when the payee is new is true, "
        "and keep checking the rest."
    )


def text_eq_string(value: str) -> str:
    return (
        f'Hold it as mule activity when the rail is the string "{value}", '
        f"and keep checking the rest."
    )


async def run_rule_scenarios(runner: Runner, client: Client) -> None:
    await _operators(runner, client)
    await _grouping(runner, client)
    await _stop_and_enabled(runner, client)
    await _ordering(runner, client)
    await _strict_types(runner, client)


async def _probe(
    runner: Runner,
    client: Client,
    name: str,
    text: str,
    expected_decision: str,
    expected_reason: str,
    expected_matched: list[str],
    probe: dict[str, Any] | None = None,
    accounts: list[dict[str, Any]] | None = None,
    extra_rules: list[dict[str, Any]] | None = None,
    balance: int = 100000,
) -> None:
    """Run a night with one rule and check the money event's answer.

    The probe defaults to a TRANSFER of 500 Taka on account A-1.
    """
    session = new_session("RULE")
    rules = ruleset(list(extra_rules or []) + [one_rule("R-1", text)])
    accounts = accounts or [
        {"account_id": "A-1", "customer_id": "C-1", "balance": balance}
    ]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Rule engine", name, False,
                      detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    event = probe or transfer(session, 2, ts(10), amount=500)
    event["session_id"] = session
    event["seq"] = 2
    st, bd = await client.post(event)

    runner.check(
        "Rule engine", name, event,
        {
            "status": 200,
            "decision": expected_decision,
            "reason_codes": [expected_reason],
            "matched_rules": expected_matched,
        },
        st, bd,
    )


async def _operators(runner: Runner, client: Client) -> None:
    """Every operator of Rule Language 1.4."""
    # eq, matching.
    await _probe(
        runner, client, "eq: the amount equals the number 500",
        text_eq_number(500), "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # eq, not matching.
    await _probe(
        runner, client, "eq: the amount does not equal the number 500",
        text_eq_number(500), "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=501),
    )
    # neq, matching.
    await _probe(
        runner, client, "neq: the amount is not equal to the number 500",
        (
            "Hold it as mule activity when the amount is not equal to the "
            "number 500, and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=501),
    )
    # neq, not matching.
    await _probe(
        runner, client, "neq: the amount is equal to the number 500",
        (
            "Hold it as mule activity when the amount is not equal to the "
            "number 500, and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # gt.
    await _probe(
        runner, client, "gt: the amount is more than 500",
        (
            "Hold it as mule activity when the amount is more than 500, "
            "and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=501),
    )
    await _probe(
        runner, client, "gt: the amount is not more than 500",
        (
            "Hold it as mule activity when the amount is more than 500, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # gte.
    await _probe(
        runner, client, "gte: the amount is 500 or more",
        (
            "Hold it as mule activity when the amount is 500 or more, "
            "and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    await _probe(
        runner, client, "gte: the amount is less than 500",
        (
            "Hold it as mule activity when the amount is 500 or more, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=499),
    )
    # lt.
    await _probe(
        runner, client, "lt: the amount is less than 500",
        (
            "Hold it as mule activity when the amount is less than 500, "
            "and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=499),
    )
    await _probe(
        runner, client, "lt: the amount is not less than 500",
        (
            "Hold it as mule activity when the amount is less than 500, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # lte.
    await _probe(
        runner, client, "lte: the amount is 500 or less",
        (
            "Hold it as mule activity when the amount is 500 or less, "
            "and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    await _probe(
        runner, client, "lte: the amount is more than 500",
        (
            "Hold it as mule activity when the amount is 500 or less, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=501),
    )
    # in.
    await _probe(
        runner, client, "in: the rail is one of NPSB and BEFTN",
        (
            "Hold it as mule activity when the rail is one of these: "
            '"NPSB", "BEFTN", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), rail="BEFTN"),
    )
    await _probe(
        runner, client, "in: the rail is not in the list",
        (
            "Hold it as mule activity when the rail is one of these: "
            '"NPSB", "BEFTN", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), rail="RTGS"),
    )
    # not_in.
    await _probe(
        runner, client, "not_in: the rail is none of NPSB and BEFTN",
        (
            "Hold it as mule activity when the rail is none of these: "
            '"NPSB", "BEFTN", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), rail="RTGS"),
    )
    await _probe(
        runner, client, "not_in: the rail is in the list",
        (
            "Hold it as mule activity when the rail is none of these: "
            '"NPSB", "BEFTN", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), rail="NPSB"),
    )
    # contains_any, case-insensitive.
    await _probe(
        runner, client, "contains_any: the memo contains the word",
        (
            "Hold it as mule activity when the memo contains any of these, "
            'ignoring case: "URGENT", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), memo="this is UrGeNt money"),
    )
    await _probe(
        runner, client, "contains_any: the memo does not contain the word",
        (
            "Hold it as mule activity when the memo contains any of these, "
            'ignoring case: "URGENT", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), memo="nothing special"),
    )
    # contains_any with Bangla.
    await _probe(
        runner, client, "contains_any: the memo contains the Bangla word",
        (
            "Hold it as mule activity when the memo contains any of these, "
            'ignoring case: "জরুরি", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), memo="জরুরি টাকা দরকার"),
    )
    # is_missing: the memo is absent.
    await _probe(
        runner, client, "is_missing: the memo is missing or null",
        (
            "Hold it as mule activity when the memo is missing or null, "
            "and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10)),
    )
    await _probe(
        runner, client, "is_missing: the memo is present",
        (
            "Hold it as mule activity when the memo is missing or null, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), memo="a memo"),
    )


async def _grouping(runner: Runner, client: Client) -> None:
    """all, any and not (Rule Language 1.3)."""
    # all: both children true.
    await _probe(
        runner, client, "all: both conditions are true",
        (
            "Hold it as mule activity when the amount is 500 or more and the "
            "rail is one of these: \"NPSB\", and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=500, rail="NPSB"),
    )
    # all: one child false.
    await _probe(
        runner, client, "all: one condition is false",
        (
            "Hold it as mule activity when the amount is 500 or more and the "
            "rail is one of these: \"NPSB\", and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500, rail="RTGS"),
    )
    # any: one child true.
    await _probe(
        runner, client, "any: one condition is true",
        (
            "Hold it as mule activity when either the amount is 500 or more "
            'or the rail is one of these: "RTGS", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=500, rail="NPSB"),
    )
    # any: no child true.
    await _probe(
        runner, client, "any: no condition is true",
        (
            "Hold it as mule activity when either the amount is 500 or more "
            'or the rail is one of these: "RTGS", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=499, rail="NPSB"),
    )
    # not over a true child.
    await _probe(
        runner, client, "not: the child is true, so the rule does not match",
        (
            "Hold it as mule activity when it is not the case that the amount "
            "is the number 500, and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # not over a false child.
    await _probe(
        runner, client, "not: the child is false, so the rule matches",
        (
            "Hold it as mule activity when it is not the case that the amount "
            "is the number 500, and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), amount=501),
    )
    # not over a missing fact: the leaf is false, so not makes it true.
    await _probe(
        runner, client, "not: the child reads a missing fact, so the rule matches",
        (
            "Hold it as mule activity when it is not the case that the memo is "
            'the string "x", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10)),
    )


async def _stop_and_enabled(runner: Runner, client: Client) -> None:
    """stop true/false and the skipped disabled rule (Rule Language 1.2)."""
    # stop=true: the later rule is not evaluated.
    stop_rule = one_rule(
        "R-A",
        "Hold it as mule activity when the amount is the number 500, and "
        "don't check any further rules.",
        priority=10,
    )
    later_rule = one_rule(
        "R-B",
        "Decline it as card testing when the amount is the number 500, and "
        "keep checking the rest.",
        priority=20,
    )
    await _probe(
        runner, client, "stop: a stopping rule ends the evaluation",
        stop_rule["text"], "HOLD", "MULE_ACTIVITY", ["R-A"],
        probe=transfer("S", 2, ts(10), amount=500),
        extra_rules=[later_rule],
    )
    # stop=false: the later rule is evaluated too. Both match; the most
    # severe decision wins (Problem Statement scoring, our documented rule).
    keep_rule = one_rule(
        "R-A",
        "Hold it as mule activity when the amount is the number 500, and "
        "keep checking the rest.",
        priority=10,
    )
    await _probe(
        runner, client, "stop: a keeping rule lets the next rule be evaluated",
        keep_rule["text"], "HOLD", "MULE_ACTIVITY", ["R-A"],
        probe=transfer("S", 2, ts(10), amount=500),
        extra_rules=[later_rule],
    )
    # A disabled rule is skipped (Rule Language 1.2: enabled is a JSON field).
    await _probe(
        runner, client, "enabled: a disabled rule is skipped",
        one_rule(
            "R-B",
            "Decline it as card testing when the amount is the number 500, "
            "and keep checking the rest.",
            priority=20,
            enabled=False,
        )["text"],
        "HOLD", "MULE_ACTIVITY", ["R-A"],
        probe=transfer("S", 2, ts(10), amount=500),
        extra_rules=[keep_rule],
    )


async def _ordering(runner: Runner, client: Client) -> None:
    """Rule order: priority ascending, then id ascending (Rule Language 1.2).

    The expected answer shows the ids in evaluation order in matched_rules.
    """
    # Two rules that both match. The lower priority number comes first.
    low = one_rule(
        "R-HIGH-ID",
        "Hold it as mule activity when the amount is the number 500, and keep "
        "checking the rest.",
        priority=10,
    )
    high = one_rule(
        "R-LOW-ID",
        "Decline it as card testing when the amount is the number 500, and "
        "keep checking the rest.",
        priority=20,
    )
    await _probe(
        runner, client, "ordering: the lower priority number is evaluated first",
        low["text"], "DECLINE", "CARD_TESTING", ["R-HIGH-ID", "R-LOW-ID"],
        probe=transfer("S", 2, ts(10), amount=500),
        extra_rules=[high],
    )
    # Same priority: the id decides, ascending by code point.
    same_a = one_rule(
        "R-AAA",
        "Hold it as mule activity when the amount is the number 500, and keep "
        "checking the rest.",
        priority=10,
    )
    same_b = one_rule(
        "R-BBB",
        "Decline it as card testing when the amount is the number 500, and "
        "keep checking the rest.",
        priority=10,
    )
    await _probe(
        runner, client, "ordering: with equal priority the id decides, ascending",
        same_a["text"], "DECLINE", "CARD_TESTING", ["R-AAA", "R-BBB"],
        probe=transfer("S", 2, ts(10), amount=500),
        extra_rules=[same_b],
    )


async def _strict_types(runner: Runner, client: Client) -> None:
    """Booleans are not numbers; missing facts make leaves false.

    Rule Language 1.4, the "WANTED | MISSING FACTS AND TYPE MISMATCHES" box.
    """
    # A boolean fact compared with the number 1 is never equal.
    await _probe(
        runner, client, "types: a boolean never equals the number 1",
        (
            "Hold it as mule activity when the payee is new is the number 1, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), first_seen=None),
    )
    # The same boolean compared with true is equal.
    await _probe(
        runner, client, "types: a boolean equals true",
        (
            "Hold it as mule activity when the payee is new is true, "
            "and keep checking the rest."
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), first_seen=None),
    )
    # neq with a missing fact is false (the leaf is false, so neq never fires).
    await _probe(
        runner, client, "types: neq with a missing fact is false",
        (
            "Hold it as mule activity when the memo is not equal to the "
            'string "x", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10)),
    )
    # not_in with a missing fact is false.
    await _probe(
        runner, client, "types: not_in with a missing fact is false",
        (
            "Hold it as mule activity when the memo is none of these: "
            '"x", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10)),
    )
    # A number compared with a string is never equal.
    await _probe(
        runner, client, "types: a number never equals the string 500",
        (
            "Hold it as mule activity when the amount is the string "
            '"500", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # gt with a non-numeric fact is false.
    await _probe(
        runner, client, "types: gt with a string fact is false",
        (
            "Hold it as mule activity when the rail is more than 1, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), rail="NPSB"),
    )
    # A fact the keyword table does not define counts as missing.
    await _probe(
        runner, client, "types: an unknown fact name counts as missing",
        (
            "Hold it as mule activity when the risk score is more than 50, "
            "and keep checking the rest."
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # in with an element of a different type never equals the fact.
    await _probe(
        runner, client, "types: in ignores elements of a different type",
        (
            "Hold it as mule activity when the amount is one of these: "
            '"500", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # contains_any on a fact that is not a string is false.
    await _probe(
        runner, client, "types: contains_any on a number is false",
        (
            "Hold it as mule activity when the amount contains any of these, "
            'ignoring case: "5", and keep checking the rest.'
        ),
        "APPROVE", "NONE", [],
        probe=transfer("S", 2, ts(10), amount=500),
    )
    # An empty string is present, so contains_any with an empty element matches.
    await _probe(
        runner, client, "types: an empty-string element matches any present string",
        (
            "Hold it as mule activity when the memo contains any of these, "
            'ignoring case: "", and keep checking the rest.'
        ),
        "HOLD", "MULE_ACTIVITY", ["R-1"],
        probe=transfer("S", 2, ts(10), memo=""),
    )
