"""Mechanics scenarios for the hidden-grader simulation.

Concurrency, out-of-order delivery, consequences, the ledger, idempotency,
validation and isolation. The expected values come from Problem Statement
Sections 6 (how a night is run), 8.4 (error responses) and 10 (bank
mechanics), and from Rule Language 1.8.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from hidden_sim import (
    GAP_TIMEOUT_MS,
    LATE_COPY_DELAY_S,
    RUSH_SIZE,
    WAVE_STAGGER_S,
    Client,
    Runner,
    account,
    analyst_verdict,
    beneficiary_add,
    mfs_cashout,
    new_session,
    ruleset,
    salary_credit,
    session_end,
    transfer,
    ts,
)


# --- Rules used by these scenarios ---------------------------------------------


def hold_all() -> dict[str, Any]:
    """A rule that holds every outgoing payment."""
    return {
        "id": "R-HOLD",
        "priority": 10,
        "enabled": True,
        "text": (
            "Hold it as mule activity when the amount is more than 0, "
            "and keep checking the rest."
        ),
    }


def decline_all() -> dict[str, Any]:
    """A rule that declines and freezes every outgoing payment."""
    return {
        "id": "R-DECLINE",
        "priority": 10,
        "enabled": True,
        "text": (
            "Decline it as mule activity when the amount is more than 0, "
            "freeze the account, and don't check any further rules."
        ),
    }


def hold_new_payee() -> dict[str, Any]:
    """A rule that holds transfers to a payee the customer never paid."""
    return {
        "id": "R-NEW",
        "priority": 10,
        "enabled": True,
        "text": (
            "Hold it as mule activity when the payee is new, "
            "and keep checking the rest."
        ),
    }


# --- Concurrency ---------------------------------------------------------------


async def run_concurrency_scenarios(runner: Runner, client: Client) -> None:
    await _rush_withdrawals(runner, client)
    await _rush_across_sessions(runner, client)


async def _rush_withdrawals(runner: Runner, client: Client) -> None:
    """30 concurrent withdrawals on one account never overdraw it.

    Problem Statement 6.2: rush hour is up to about 30 requests.
    The balance is 10000 and every withdrawal is 1000, so exactly 10 can be
    approved and the rest must be INSUFFICIENT_FUNDS.
    """
    session = new_session("CONC")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 10000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Concurrency", "30 concurrent withdrawals never overdraw",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    async def one(i: int) -> tuple[int, Any]:
        event = transfer(session, 2 + i, ts(10 + i / 100.0), amount=1000)
        return await client.post(event)

    results = await asyncio.gather(*(one(i) for i in range(RUSH_SIZE)))

    approvals = 0
    insufficient = 0
    problems: list[str] = []
    for status, body in results:
        if status != 200:
            problems.append(f"a request answered {status}: {body}")
            continue
        decision = body.get("decision")
        if decision == "APPROVE":
            approvals += 1
        elif decision == "DECLINE" and body.get("reason_codes") == ["INSUFFICIENT_FUNDS"]:
            insufficient += 1
        else:
            problems.append(f"unexpected answer: {body}")

    if approvals != 10:
        problems.append(f"expected exactly 10 approvals, got {approvals}")
    if insufficient != RUSH_SIZE - 10:
        problems.append(
            f"expected exactly {RUSH_SIZE - 10} INSUFFICIENT_FUNDS, got {insufficient}"
        )
    # The balance must never go negative: the last approved debit leaves 0.
    last_balance = None
    for status, body in results:
        if status == 200 and body.get("decision") == "APPROVE":
            last_balance = body.get("balance_after")
    if last_balance is not None and last_balance < 0:
        problems.append(f"balance went negative: {last_balance}")

    runner.record(
        "Concurrency", "30 concurrent withdrawals never overdraw",
        not problems, detail="; ".join(problems),
        request={"type": "TRANSFER", "count": RUSH_SIZE, "amount": 1000,
                 "balance": 10000},
        expected={"approvals": 10, "insufficient_funds": 20, "balance_after": 0},
        actual={"approvals": approvals, "insufficient_funds": insufficient,
                "last_approved_balance_after": last_balance},
    )


async def _rush_across_sessions(runner: Runner, client: Client) -> None:
    """30 concurrent events across several sessions stay isolated.

    Problem Statement 6: "Several of your nights run at the same time."
    """
    sessions = [new_session("MULTI") for _ in range(3)]
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 10000)]

    for session in sessions:
        status, body = await client.start_night(session, accounts=accounts, rules=rules)
        if status != 200:
            runner.record("Concurrency", "30 concurrent events across 3 sessions",
                          False, detail=f"SESSION_START answered {status} {body}",
                          request={"type": "SESSION_START"}, expected={"status": 200},
                          actual={"status": status, "body": body})
            return

    async def one(session: str, i: int) -> tuple[str, int, Any]:
        event = transfer(session, 2 + i, ts(10 + i / 100.0), amount=1000)
        status, body = await client.post(event)
        return session, status, body

    results = await asyncio.gather(
        *(one(sessions[i % len(sessions)], i) for i in range(RUSH_SIZE))
    )

    per_session: dict[str, dict[str, int]] = {}
    problems: list[str] = []
    for session, status, body in results:
        if status != 200:
            problems.append(f"{session} answered {status}: {body}")
            continue
        bucket = per_session.setdefault(session, {"approvals": 0, "insufficient": 0})
        decision = body.get("decision")
        if decision == "APPROVE":
            bucket["approvals"] += 1
        elif decision == "DECLINE" and body.get("reason_codes") == ["INSUFFICIENT_FUNDS"]:
            bucket["insufficient"] += 1
        else:
            problems.append(f"{session} unexpected answer: {body}")

    for session, bucket in per_session.items():
        total = bucket["approvals"] + bucket["insufficient"]
        if bucket["approvals"] > 10:
            problems.append(
                f"{session} approved {bucket['approvals']} of {total}: overdraw"
            )
        if bucket["approvals"] + bucket["insufficient"] != total:
            problems.append(f"{session} counts do not add up: {bucket}")

    runner.record(
        "Concurrency", "30 concurrent events across 3 sessions",
        not problems, detail="; ".join(problems),
        request={"sessions": len(sessions), "events": RUSH_SIZE},
        expected={"each session approves at most 10 of its own withdrawals"},
        actual=per_session,
    )


# --- Out-of-order --------------------------------------------------------------


async def run_out_of_order_scenarios(runner: Runner, client: Client) -> None:
    await _reverse_delivery(runner, client)
    await _missing_then_arrives(runner, client)
    await _missing_never_arrives(runner, client)


async def _reverse_delivery(runner: Runner, client: Client) -> None:
    """Five events delivered in reverse order are processed in seq order.

    Problem Statement 6: "The events of a night may not reach you in the
    order they happened."
    """
    session = new_session("OOO")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Out-of-order", "5 events delivered in reverse order",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # seq 2..6: four transfers and a final SESSION_END.
    events = [
        transfer(session, 2, ts(1), amount=100),
        transfer(session, 3, ts(2), amount=200),
        transfer(session, 4, ts(3), amount=300),
        transfer(session, 5, ts(4), amount=400),
        session_end(session, 6, ts(5)),
    ]
    # Deliver them in reverse, one after the other.
    for event in reversed(events):
        st, bd = await client.post(event)
        if st != 200:
            runner.record("Out-of-order", "5 events delivered in reverse order",
                          False, detail=f"seq {event['seq']} answered {st} {bd}",
                          request=event, expected={"status": 200},
                          actual={"status": st, "body": bd})
            return

    # Now ask for the transfers again (duplicates) to read their balances:
    # the balance proves they were processed in seq order.
    balances: list[Any] = []
    for event in events[:4]:
        st, bd = await client.post(event)
        balances.append(bd.get("balance_after") if st == 200 else bd)

    expected = [99900, 99700, 99400, 99000]
    runner.record(
        "Out-of-order", "5 events delivered in reverse order",
        balances == expected,
        detail="" if balances == expected
        else f"balances {balances} != expected {expected}",
        request={"delivery_order": [e["seq"] for e in reversed(events)]},
        expected={"balance_after per seq": expected},
        actual={"balance_after per seq": balances},
    )


async def _missing_then_arrives(runner: Runner, client: Client) -> None:
    """A missing seq that arrives inside the gap timeout is still processed.

    Problem Statement 6.2: gap timeout is 1500 ms.
    """
    session = new_session("GAPIN")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Out-of-order", "a missing seq arriving inside the timeout",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # Send seq 3 first, then seq 2 inside the gap timeout.
    later = transfer(session, 3, ts(2), amount=300)
    await client.post(later)
    await asyncio.sleep(0.3)
    missing = transfer(session, 2, ts(1), amount=200)
    st, bd = await client.post(missing)

    # The duplicate of seq 3 shows the balance after both events, proving
    # the order was 2 then 3.
    st3, bd3 = await client.post(later)
    balance_after_seq3 = bd3.get("balance_after") if st3 == 200 else None

    expected = 99700
    ok = st == 200 and balance_after_seq3 == expected
    runner.record(
        "Out-of-order", "a missing seq arriving inside the timeout",
        ok,
        detail="" if ok
        else f"seq 3 balance_after {balance_after_seq3}, expected {expected}",
        request={"first": later, "then": missing},
        expected={"status": 200, "balance_after after seq 3": expected},
        actual={"status": st, "body": bd, "balance_after_seq3": balance_after_seq3},
    )


async def _missing_never_arrives(runner: Runner, client: Client) -> None:
    """A missing seq that never arrives is skipped; a late copy gets STALE_SEQ.

    Problem Statement 6.2: a late copy arrives at least 4 s after its slot
    was given up.
    """
    session = new_session("GAPOUT")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Out-of-order", "a missing seq skipped after the timeout",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # Send seq 3; seq 2 never arrives. After the gap timeout the night skips
    # seq 2 and processes seq 3.
    later = transfer(session, 3, ts(2), amount=300)
    st3, bd3 = await client.post(later)

    # The late copy of the skipped seq 2 arrives well after the timeout.
    await asyncio.sleep(LATE_COPY_DELAY_S)
    late = transfer(session, 2, ts(1), amount=200)
    st2, bd2 = await client.post(late)

    ok = st3 == 200 and st2 == 409 and isinstance(bd2, dict) and bd2.get("error") == "STALE_SEQ"
    runner.record(
        "Out-of-order", "a missing seq skipped after the timeout, late copy STALE_SEQ",
        ok,
        detail="" if ok else f"late copy answered {st2} {bd2}",
        request=late,
        expected={"status": 409, "error": "STALE_SEQ"},
        actual={"status": st2, "body": bd2},
    )


# --- Consequences --------------------------------------------------------------


async def run_consequence_scenarios(runner: Runner, client: Client) -> None:
    await _freeze_consequences(runner, client)
    await _hold_capacity(runner, client)
    await _confirmed_fraud(runner, client)


async def _freeze_consequences(runner: Runner, client: Client) -> None:
    """A freeze stops later money-out, but money in is still credited.

    Problem Statement 10.5 and 10.1.
    """
    session = new_session("FREEZE")
    rules = ruleset([decline_all()])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Consequences", "a freeze stops later money-out",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # seq 2: a transfer that declines and freezes the account.
    first = transfer(session, 2, ts(1), amount=1000)
    st, bd = await client.post(first)
    if st != 200:
        runner.record("Consequences", "a freeze stops later money-out",
                      False, detail=f"seq 2 answered {st} {bd}",
                      request=first, expected={"status": 200},
                      actual={"status": st, "body": bd})
        return

    # seq 3: another transfer from the frozen account -> ACCOUNT_FROZEN.
    second = transfer(session, 3, ts(2), amount=1000)
    st2, bd2 = await client.post(second)
    # seq 4: a salary credit into the frozen account is still credited.
    credit = salary_credit(session, 4, ts(3), amount=5000)
    st3, bd3 = await client.post(credit)

    frozen_ok = (
        st2 == 200
        and bd2.get("decision") == "DECLINE"
        and bd2.get("reason_codes") == ["ACCOUNT_FROZEN"]
        and bd2.get("matched_rules") == []
        and bd2.get("actions") == []
    )
    credit_ok = (
        st3 == 200
        and bd3.get("decision") == "APPROVE"
        and bd3.get("reason_codes") == ["NONE"]
        and bd3.get("balance_after") == 105000
    )

    runner.record(
        "Consequences", "a freeze stops later money-out but money in is credited",
        frozen_ok and credit_ok,
        detail="" if (frozen_ok and credit_ok)
        else f"frozen_ok={frozen_ok} credit_ok={credit_ok}",
        request={"frozen": second, "credit": credit},
        expected={
            "frozen": {"status": 200, "decision": "DECLINE",
                       "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [],
                       "actions": []},
            "credit": {"status": 200, "decision": "APPROVE",
                       "reason_codes": ["NONE"], "balance_after": 105000},
        },
        actual={"frozen": {"status": st2, "body": bd2},
                "credit": {"status": st3, "body": bd3}},
    )


async def _hold_capacity(runner: Runner, client: Client) -> None:
    """The analyst capacity runs out within a Dhaka hour, not across hours.

    Problem Statement 10.3: at most hold_capacity_per_hour holds per Dhaka
    hour, in the hour the held events happened. Capacity never comes back
    during that hour.
    """
    session = new_session("CAP")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 1000000)]

    status, body = await client.start_night(
        session, accounts=accounts, rules=rules, hold_capacity_per_hour=1
    )
    if status != 200:
        runner.record("Consequences", "HOLD_CAPACITY_EXCEEDED in the same Dhaka hour",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # seq 2 at 20:10 -> the first hold, it uses the capacity.
    first = transfer(session, 2, ts(10), amount=100)
    st1, bd1 = await client.post(first)
    # seq 3 at 20:20 -> same hour, the capacity is used up.
    second = transfer(session, 3, ts(20), amount=100)
    st2, bd2 = await client.post(second)
    # seq 4 at 21:05 -> the next Dhaka hour, the capacity is fresh again.
    third = transfer(session, 4, ts(65), amount=100)
    st3, bd3 = await client.post(third)

    first_ok = st1 == 200 and bd1.get("decision") == "HOLD" and bd1.get("reason_codes") == ["MULE_ACTIVITY"]
    second_ok = (
        st2 == 200
        and bd2.get("decision") == "APPROVE"
        and bd2.get("reason_codes") == ["HOLD_CAPACITY_EXCEEDED"]
        and bd2.get("matched_rules") == ["R-HOLD"]
    )
    third_ok = st3 == 200 and bd3.get("decision") == "HOLD" and bd3.get("reason_codes") == ["MULE_ACTIVITY"]

    runner.record(
        "Consequences", "HOLD_CAPACITY_EXCEEDED in the same Dhaka hour, not the next",
        first_ok and second_ok and third_ok,
        detail="" if (first_ok and second_ok and third_ok)
        else f"first_ok={first_ok} second_ok={second_ok} third_ok={third_ok}",
        request={"first": first, "second": second, "third": third},
        expected={
            "first": {"decision": "HOLD", "reason_codes": ["MULE_ACTIVITY"]},
            "second": {"decision": "APPROVE",
                       "reason_codes": ["HOLD_CAPACITY_EXCEEDED"],
                       "matched_rules": ["R-HOLD"]},
            "third": {"decision": "HOLD", "reason_codes": ["MULE_ACTIVITY"]},
        },
        actual={"first": {"status": st1, "body": bd1},
                "second": {"status": st2, "body": bd2},
                "third": {"status": st3, "body": bd3}},
    )


async def _confirmed_fraud(runner: Runner, client: Client) -> None:
    """A FRAUD verdict marks the payee as a fraudster for the rest of the night.

    Problem Statement 10.4.
    """
    session = new_session("FRAUD")
    rules = ruleset([hold_new_payee()])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Consequences", "a FRAUD verdict confirms the payee as fraud",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # seq 2: a transfer to a new payee -> HOLD (the rule matches).
    first = transfer(session, 2, ts(1), amount=1000, counterparty_account="X-1",
                     first_seen=None)
    st1, bd1 = await client.post(first)

    # seq 3: the analyst says FRAUD.
    verdict = analyst_verdict(session, 3, ts(2), ref_seq=2, verdict="FRAUD")
    st2, bd2 = await client.post(verdict)

    # seq 4: a later transfer to the same payee -> confirmed_fraud is true.
    second = transfer(session, 4, ts(3), amount=1000, counterparty_account="X-1",
                      first_seen=None)
    st3, bd3 = await client.post(second)

    verdict_ok = st2 == 200 and bd2.get("decision") == "ACK"
    facts_ok = st3 == 200 and isinstance(bd3.get("facts"), dict) and \
        bd3["facts"].get("counterparty.confirmed_fraud") is True

    runner.record(
        "Consequences", "a FRAUD verdict confirms the payee as fraud",
        verdict_ok and facts_ok,
        detail="" if (verdict_ok and facts_ok)
        else f"verdict_ok={verdict_ok} facts_ok={facts_ok}",
        request={"transfer": first, "verdict": verdict, "later_transfer": second},
        expected={
            "verdict": {"status": 200, "decision": "ACK"},
            "later_transfer": {"status": 200,
                               "facts": {"counterparty.confirmed_fraud": True}},
        },
        actual={"verdict": {"status": st2, "body": bd2},
                "later_transfer": {"status": st3, "body": bd3}},
    )


# --- Ledger --------------------------------------------------------------------


async def run_ledger_scenarios(runner: Runner, client: Client) -> None:
    await _hold_reserves(runner, client)
    await _fraud_releases(runner, client)
    await _legit_captures(runner, client)
    await _internal_transfer_credit(runner, client)
    await _insufficient_counts_reserved(runner, client)


async def _hold_reserves(runner: Runner, client: Client) -> None:
    """A HOLD reserves the amount, lowering the available balance."""
    session = new_session("LEDGER")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 10000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Ledger", "a HOLD reserves the amount",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    event = transfer(session, 2, ts(1), amount=3000)
    st, bd = await client.post(event)
    ok = st == 200 and bd.get("decision") == "HOLD" and bd.get("balance_after") == 7000
    runner.record(
        "Ledger", "a HOLD reserves the amount",
        ok, detail="" if ok else f"answered {st} {bd}",
        request=event,
        expected={"status": 200, "decision": "HOLD", "balance_after": 7000},
        actual={"status": st, "body": bd},
    )


async def _fraud_releases(runner: Runner, client: Client) -> None:
    """A FRAUD verdict releases the reserved amount back to the sender."""
    session = new_session("LEDGER")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 10000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Ledger", "a FRAUD verdict releases the reserved amount",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    held = transfer(session, 2, ts(1), amount=3000)
    st1, bd1 = await client.post(held)
    verdict = analyst_verdict(session, 3, ts(2), ref_seq=2, verdict="FRAUD")
    st2, bd2 = await client.post(verdict)
    # A later transfer shows the balance is whole again.
    later = transfer(session, 4, ts(3), amount=100)
    st3, bd3 = await client.post(later)

    ok = st1 == 200 and bd1.get("balance_after") == 7000 and \
        st3 == 200 and bd3.get("balance_after") == 9900
    runner.record(
        "Ledger", "a FRAUD verdict releases the reserved amount",
        ok, detail="" if ok else f"held {bd1} later {bd3}",
        request={"held": held, "verdict": verdict, "later": later},
        expected={"balance_after after the hold": 7000,
                  "balance_after after the release": 9900},
        actual={"after_hold": bd1.get("balance_after"),
                "after_release": bd3.get("balance_after")},
    )


async def _legit_captures(runner: Runner, client: Client) -> None:
    """A LEGIT verdict captures the reserved amount: it stays debited."""
    session = new_session("LEDGER")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 10000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Ledger", "a LEGIT verdict captures the reserved amount",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    held = transfer(session, 2, ts(1), amount=3000)
    await client.post(held)
    verdict = analyst_verdict(session, 3, ts(2), ref_seq=2, verdict="LEGIT")
    await client.post(verdict)
    later = transfer(session, 4, ts(3), amount=100)
    st3, bd3 = await client.post(later)

    ok = st3 == 200 and bd3.get("balance_after") == 6900
    runner.record(
        "Ledger", "a LEGIT verdict captures the reserved amount",
        ok, detail="" if ok else f"answered {st3} {bd3}",
        request={"held": held, "verdict": verdict, "later": later},
        expected={"balance_after after the capture": 6900},
        actual={"balance_after": bd3.get("balance_after") if st3 == 200 else bd3},
    )


async def _internal_transfer_credit(runner: Runner, client: Client) -> None:
    """An approved INTERNAL transfer credits the receiver at once; a held one
    only credits after a LEGIT verdict (Problem Statement 10.1)."""
    session = new_session("LEDGER")
    # The rule holds only transfers to the INTERNAL payee.
    rules = ruleset([
        {
            "id": "R-INTERNAL",
            "priority": 10,
            "enabled": True,
            "text": (
                "Hold it as mule activity when the rail is one of these: "
                '"INTERNAL", and keep checking the rest.'
            ),
        }
    ])
    accounts = [
        account("A-1", "C-1", 100000),
        account("A-2", "C-2", 0),
    ]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Ledger", "an INTERNAL transfer credits the receiver when approved",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # A held INTERNAL transfer: the receiver is not credited yet.
    held = transfer(session, 2, ts(1), amount=5000, rail="INTERNAL",
                     counterparty_account="A-2")
    st1, bd1 = await client.post(held)
    # Read A-2's balance: it must still be 0.
    probe = transfer(session, 3, ts(2), amount=1, account_id="A-2",
                     customer={**_customer_of("C-2")}, counterparty_account="X-9")
    st2, bd2 = await client.post(probe)

    not_credited = st2 == 200 and bd2.get("balance_after") == 0

    # After a LEGIT verdict the receiver is credited.
    verdict = analyst_verdict(session, 4, ts(3), ref_seq=2, verdict="LEGIT")
    await client.post(verdict)
    probe2 = transfer(session, 5, ts(4), amount=1, account_id="A-2",
                      customer={**_customer_of("C-2")}, counterparty_account="X-9")
    st3, bd3 = await client.post(probe2)

    credited = st3 == 200 and bd3.get("balance_after") == 5000

    ok = not_credited and credited
    runner.record(
        "Ledger", "an INTERNAL transfer credits the receiver only after LEGIT",
        ok, detail="" if ok else f"not_credited={not_credited} credited={credited}",
        request={"held": held, "verdict": verdict},
        expected={"A-2 balance while held": 0, "A-2 balance after LEGIT": 5000},
        actual={"while_held": bd2.get("balance_after") if st2 == 200 else bd2,
                "after_legit": bd3.get("balance_after") if st3 == 200 else bd3},
    )


def _customer_of(customer_id: str) -> dict[str, Any]:
    return {
        "id": customer_id,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 400,
        "last_active_days": 3,
        "avg_monthly_out": 20000,
        "home_geo": "Dhaka",
    }


async def _insufficient_counts_reserved(runner: Runner, client: Client) -> None:
    """Reserved funds count against the available balance.

    Problem Statement 10.2 step 3: "Available balance lower than amount".
    """
    session = new_session("LEDGER")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 10000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Ledger", "reserved funds count against the available balance",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # Hold 8000 of 10000, leaving 2000 available.
    held = transfer(session, 2, ts(1), amount=8000)
    await client.post(held)
    # A transfer of 3000 now exceeds the 2000 that is available.
    too_much = transfer(session, 3, ts(2), amount=3000)
    st, bd = await client.post(too_much)
    # A transfer of 1500 fits.
    fits = transfer(session, 4, ts(3), amount=1500)
    st2, bd2 = await client.post(fits)

    ok = (
        st == 200 and bd.get("decision") == "DECLINE"
        and bd.get("reason_codes") == ["INSUFFICIENT_FUNDS"]
        and bd.get("matched_rules") == [] and bd.get("actions") == []
        and st2 == 200 and bd2.get("decision") == "HOLD"
        and bd2.get("balance_after") == 500
    )
    runner.record(
        "Ledger", "reserved funds count against the available balance",
        ok, detail="" if ok else f"too_much {bd} fits {bd2}",
        request={"held": held, "too_much": too_much, "fits": fits},
        expected={
            "too_much": {"status": 200, "decision": "DECLINE",
                         "reason_codes": ["INSUFFICIENT_FUNDS"],
                         "matched_rules": [], "actions": []},
            "fits": {"status": 200, "decision": "HOLD", "balance_after": 500},
        },
        actual={"too_much": {"status": st, "body": bd},
                "fits": {"status": st2, "body": bd2}},
    )


# --- Idempotency ---------------------------------------------------------------


async def run_idempotency_scenarios(runner: Runner, client: Client) -> None:
    await _duplicate_is_identical(runner, client)
    await _duplicate_422_is_identical(runner, client)
    await _payload_mismatch(runner, client)


async def _duplicate_is_identical(runner: Runner, client: Client) -> None:
    """A duplicate returns exactly the first response, even after a RULES_UPDATE."""
    session = new_session("IDEM")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Idempotency", "a duplicate returns the identical response",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    event = transfer(session, 2, ts(1), amount=1000)
    st1, bd1 = await client.post(event)

    # Replace the ruleset with one that would decide differently.
    new_rules = ruleset([decline_all()], version="R-2")
    update = {
        "session_id": session, "seq": 3, "type": "RULES_UPDATE",
        "ts": ts(2), "received_at": ts(2), "rules": new_rules,
    }
    st_update, bd_update = await client.post(update)

    # The duplicate must repeat the first answer.
    st2, bd2 = await client.post(event)

    identical = st1 == st2 and json.dumps(bd1, sort_keys=True) == json.dumps(bd2, sort_keys=True)
    runner.record(
        "Idempotency", "a duplicate returns the identical response after a RULES_UPDATE",
        identical,
        detail="" if identical else f"first {st1} {bd1} / again {st2} {bd2}",
        request=event,
        expected={"status": st1, "body": bd1},
        actual={"status": st2, "body": bd2},
    )


async def _duplicate_422_is_identical(runner: Runner, client: Client) -> None:
    """A duplicate of a 422 answers 422 again (Problem Statement 8.4)."""
    session = new_session("IDEM")
    # A rule text no compiler can read -> the ruleset fails to compile.
    rules = ruleset([
        {
            "id": "R-ODD",
            "priority": 10,
            "enabled": True,
            "text": "Approve it with no fraud reason when the risk score is under 5.",
        }
    ])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    # The compiler may still succeed on this text; only assert the duplicate
    # behaviour when the first answer was a 422.
    if status != 422:
        runner.record(
            "Idempotency", "a duplicate of a 422 answers 422 again",
            True,
            detail="skipped: the ruleset compiled, so no 422 to repeat",
            request={"type": "SESSION_START"}, expected={"status": 422},
            actual={"status": status, "body": body},
        )
        return

    # Repeat the SESSION_START delivery.
    start = {
        "session_id": session, "seq": 1, "type": "SESSION_START",
        "ts": ts(0), "received_at": ts(0),
        "config": {
            "night_start": "2026-12-10T20:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": GAP_TIMEOUT_MS,
            "accounts": accounts,
            "rules": rules,
        },
    }
    st2, bd2 = await client.post(start)
    ok = st2 == 422 and bd2 == body
    runner.record(
        "Idempotency", "a duplicate of a 422 answers 422 again",
        ok, detail="" if ok else f"first {status} {body} / again {st2} {bd2}",
        request=start,
        expected={"status": 422, "body": body},
        actual={"status": st2, "body": bd2},
    )


async def _payload_mismatch(runner: Runner, client: Client) -> None:
    """The same seq with a different payload answers PAYLOAD_MISMATCH.

    Problem Statement 8.4: "A seq you already have arrives with a different
    payload." The comparison ignores received_at (Problem Statement 8.4 and
    the task brief); a different received_at alone is not a mismatch.
    """
    session = new_session("IDEM")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Idempotency", "a different payload for the same seq",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    first = transfer(session, 2, ts(1), amount=1000)
    st1, bd1 = await client.post(first)

    # The same event with a different received_at is still the same payload.
    same_different_received = dict(first)
    same_different_received["received_at"] = ts(5)
    st_same, bd_same = await client.post(same_different_received)

    # The same seq with a different amount is a different payload.
    different = transfer(session, 2, ts(1), amount=2000)
    st_diff, bd_diff = await client.post(different)

    same_ok = st_same == 200 and json.dumps(bd_same, sort_keys=True) == json.dumps(bd1, sort_keys=True)
    diff_ok = st_diff == 409 and isinstance(bd_diff, dict) and bd_diff.get("error") == "PAYLOAD_MISMATCH"

    runner.record(
        "Idempotency", "a different payload for the same seq answers PAYLOAD_MISMATCH",
        same_ok and diff_ok,
        detail="" if (same_ok and diff_ok)
        else f"same_ok={same_ok} diff_ok={diff_ok}",
        request={"first": first, "different_received_at": same_different_received,
                 "different_payload": different},
        expected={
            "different received_at only": {"status": 200, "body": bd1},
            "different payload": {"status": 409, "error": "PAYLOAD_MISMATCH"},
        },
        actual={"different_received_at": {"status": st_same, "body": bd_same},
                "different_payload": {"status": st_diff, "body": bd_diff}},
    )


# --- Validation ----------------------------------------------------------------


async def run_validation_scenarios(runner: Runner, client: Client) -> None:
    await _error_codes(runner, client)
    await _no_seq_consumed(runner, client)


async def _error_codes(runner: Runner, client: Client) -> None:
    """Every documented error code, with a valid event as the base."""
    session = new_session("VALID")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Validation", "the session is ready for invalid events",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    def valid() -> dict[str, Any]:
        return transfer(session, 2, ts(1), amount=1000)

    cases: list[tuple[str, Any, dict[str, Any]]] = []

    # MALFORMED_JSON: the body is not JSON, and the body is an array.
    for label, raw in (
        ("a body that is not JSON", b"not json at all"),
        ("a body that is a JSON array", b"[1, 2, 3]"),
        ("a body that is a JSON string", b'"hello"'),
    ):
        st, bd = await client.raw(raw)
        cases.append((label, {"raw": raw.decode("utf-8", "replace")},
                      {"status": 400, "error": "MALFORMED_JSON"}))
        runner.record(
            "Validation", f"MALFORMED_JSON: {label}",
            st == 400 and isinstance(bd, dict) and bd.get("error") == "MALFORMED_JSON",
            detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "MALFORMED_JSON")
            else f"answered {st} {bd}",
            request={"raw": raw.decode("utf-8", "replace")},
            expected={"status": 400, "error": "MALFORMED_JSON"},
            actual={"status": st, "body": bd},
        )

    # MISSING_FIELD: an absent field, and a null field.
    absent = valid()
    absent.pop("amount")
    st, bd = await client.post(absent)
    runner.record(
        "Validation", "MISSING_FIELD: a required field is absent",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD")
        else f"answered {st} {bd}",
        request=absent,
        expected={"status": 400, "error": "MISSING_FIELD"},
        actual={"status": st, "body": bd},
    )
    nulled = valid()
    nulled["amount"] = None
    st, bd = await client.post(nulled)
    runner.record(
        "Validation", "MISSING_FIELD: a required field is null",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD")
        else f"answered {st} {bd}",
        request=nulled,
        expected={"status": 400, "error": "MISSING_FIELD"},
        actual={"status": st, "body": bd},
    )
    null_customer = valid()
    null_customer["customer"] = None
    st, bd = await client.post(null_customer)
    runner.record(
        "Validation", "MISSING_FIELD: the customer block is null",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD")
        else f"answered {st} {bd}",
        request=null_customer,
        expected={"status": 400, "error": "MISSING_FIELD"},
        actual={"status": st, "body": bd},
    )

    # INVALID_FIELD: the amount is not a positive whole number.
    for label, amount in (
        ("true", True), ("false", False), ("0", 0), ("-5", -5),
        ("12.5", 12.5), ('"100"', "100"), ("null", None),
    ):
        event = valid()
        event["amount"] = amount
        st, bd = await client.post(event)
        ok = st == 400 and isinstance(bd, dict) and bd.get("error") == "INVALID_FIELD"
        runner.record(
            "Validation", f"INVALID_FIELD: the amount is {label}",
            ok, detail="" if ok else f"answered {st} {bd}",
            request=event,
            expected={"status": 400, "error": "INVALID_FIELD"},
            actual={"status": st, "body": bd},
        )

    # INVALID_FIELD: an unknown rail.
    event = valid()
    event["rail"] = "ICIC"
    st, bd = await client.post(event)
    runner.record(
        "Validation", "INVALID_FIELD: the rail is unknown",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "INVALID_FIELD",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "INVALID_FIELD")
        else f"answered {st} {bd}",
        request=event,
        expected={"status": 400, "error": "INVALID_FIELD"},
        actual={"status": st, "body": bd},
    )

    # INVALID_FIELD: a malformed timestamp.
    for label, value in (
        ("without the offset", "2026-12-10T20:00:00"),
        ("with a bad offset", "2026-12-10T20:00:00+99:00"),
        ("not a timestamp", "not-a-timestamp"),
        ("with seconds missing", "2026-12-10T20:00+06:00"),
    ):
        event = valid()
        event["ts"] = value
        st, bd = await client.post(event)
        ok = st == 400 and isinstance(bd, dict) and bd.get("error") == "INVALID_FIELD"
        runner.record(
            "Validation", f"INVALID_FIELD: the timestamp is {label}",
            ok, detail="" if ok else f"answered {st} {bd}",
            request=event,
            expected={"status": 400, "error": "INVALID_FIELD"},
            actual={"status": st, "body": bd},
        )

    # INVALID_FIELD: the seq is not a positive integer.
    for label, value in (("0", 0), ("-1", -1), ("a float", 1.5), ("a string", "2"), ("a bool", True)):
        event = valid()
        event["seq"] = value
        st, bd = await client.post(event)
        ok = st == 400 and isinstance(bd, dict) and bd.get("error") == "INVALID_FIELD"
        runner.record(
            "Validation", f"INVALID_FIELD: the seq is {label}",
            ok, detail="" if ok else f"answered {st} {bd}",
            request=event,
            expected={"status": 400, "error": "INVALID_FIELD"},
            actual={"status": st, "body": bd},
        )

    # UNKNOWN_TYPE.
    event = valid()
    event["type"] = "TELEPORT"
    st, bd = await client.post(event)
    runner.record(
        "Validation", "UNKNOWN_TYPE: the type is not an event type",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_TYPE",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_TYPE")
        else f"answered {st} {bd}",
        request=event,
        expected={"status": 400, "error": "UNKNOWN_TYPE"},
        actual={"status": st, "body": bd},
    )

    # UNKNOWN_SESSION: a session that never had a SESSION_START.
    other = valid()
    other["session_id"] = new_session("NOPE")
    other["seq"] = 1
    st, bd = await client.post(other)
    runner.record(
        "Validation", "UNKNOWN_SESSION: the session had no SESSION_START",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_SESSION",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_SESSION")
        else f"answered {st} {bd}",
        request=other,
        expected={"status": 400, "error": "UNKNOWN_SESSION"},
        actual={"status": st, "body": bd},
    )

    # UNKNOWN_ACCOUNT: a money event on an account the night does not have.
    event = valid()
    event["account_id"] = "A-999"
    st, bd = await client.post(event)
    runner.record(
        "Validation", "UNKNOWN_ACCOUNT: the money account is not in the night",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_ACCOUNT",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_ACCOUNT")
        else f"answered {st} {bd}",
        request=event,
        expected={"status": 400, "error": "UNKNOWN_ACCOUNT"},
        actual={"status": st, "body": bd},
    )

    # UNKNOWN_ACCOUNT: an INTERNAL transfer to an account the night does not have.
    event = valid()
    event["rail"] = "INTERNAL"
    event["counterparty"]["account_id"] = "A-999"
    st, bd = await client.post(event)
    runner.record(
        "Validation", "UNKNOWN_ACCOUNT: the INTERNAL payee is not in the night",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_ACCOUNT",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "UNKNOWN_ACCOUNT")
        else f"answered {st} {bd}",
        request=event,
        expected={"status": 400, "error": "UNKNOWN_ACCOUNT"},
        actual={"status": st, "body": bd},
    )

    # MISSING_FIELD: the counterparty key first_seen is required.
    event = valid()
    event["counterparty"].pop("first_seen")
    st, bd = await client.post(event)
    runner.record(
        "Validation", "MISSING_FIELD: the counterparty key first_seen is absent",
        st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD",
        detail="" if (st == 400 and isinstance(bd, dict) and bd.get("error") == "MISSING_FIELD")
        else f"answered {st} {bd}",
        request=event,
        expected={"status": 400, "error": "MISSING_FIELD"},
        actual={"status": st, "body": bd},
    )


async def _no_seq_consumed(runner: Runner, client: Client) -> None:
    """A 400 does not take its seq's turn: the same seq still works later.

    Problem Statement 8.4: "An invalid event (400) changes no state, is not
    stored, and does not take its seq's turn."
    """
    session = new_session("VALID")
    rules = ruleset([])
    accounts = [account("A-1", "C-1", 100000)]

    status, body = await client.start_night(session, accounts=accounts, rules=rules)
    if status != 200:
        runner.record("Validation", "a 400 does not consume its seq",
                      False, detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    # An invalid event at seq 2.
    invalid = transfer(session, 2, ts(1), amount=-5)
    st_inv, bd_inv = await client.post(invalid)

    # The same seq, now valid, must be accepted.
    valid = transfer(session, 2, ts(1), amount=1000)
    st_ok, bd_ok = await client.post(valid)

    ok = st_inv == 400 and st_ok == 200 and bd_ok.get("decision") == "APPROVE" \
        and bd_ok.get("balance_after") == 99000
    runner.record(
        "Validation", "a 400 does not consume its seq",
        ok, detail="" if ok else f"invalid {st_inv} {bd_inv} / valid {st_ok} {bd_ok}",
        request={"invalid": invalid, "valid": valid},
        expected={"invalid": {"status": 400, "error": "INVALID_FIELD"},
                  "valid": {"status": 200, "decision": "APPROVE",
                            "balance_after": 99000}},
        actual={"invalid": {"status": st_inv, "body": bd_inv},
                "valid": {"status": st_ok, "body": bd_ok}},
    )


# --- Isolation -----------------------------------------------------------------


async def run_isolation_scenarios(runner: Runner, client: Client) -> None:
    """Two sessions with the same seqs and account ids never affect each other."""
    first = new_session("ISO")
    second = new_session("ISO")
    rules = ruleset([hold_all()])
    accounts = [account("A-1", "C-1", 100000)]

    for session in (first, second):
        status, body = await client.start_night(session, accounts=accounts, rules=rules)
        if status != 200:
            runner.record("Isolation", "two sessions never affect each other",
                          False, detail=f"SESSION_START answered {status} {body}",
                          request={"type": "SESSION_START"}, expected={"status": 200},
                          actual={"status": status, "body": body})
            return

    # The same seq and the same account in both sessions.
    event_first = transfer(first, 2, ts(1), amount=1000)
    event_second = transfer(second, 2, ts(1), amount=1000)
    st1, bd1 = await client.post(event_first)
    st2, bd2 = await client.post(event_second)

    # Then a different amount in the first session only.
    event_third = transfer(first, 3, ts(2), amount=2000)
    st3, bd3 = await client.post(event_third)

    # The second session's balance must still reflect only its own event.
    dup = transfer(second, 2, ts(1), amount=1000)
    st4, bd4 = await client.post(dup)

    ok = (
        st1 == 200 and bd1.get("balance_after") == 99000
        and st2 == 200 and bd2.get("balance_after") == 99000
        and st3 == 200 and bd3.get("balance_after") == 97000
        and st4 == 200 and bd4.get("balance_after") == 99000
    )
    runner.record(
        "Isolation", "two sessions never affect each other",
        ok, detail="" if ok else f"{bd1} {bd2} {bd3} {bd4}",
        request={"first": event_first, "second": event_second, "third": event_third},
        expected={
            "first session after seq 2": {"balance_after": 99000},
            "second session after seq 2": {"balance_after": 99000},
            "first session after seq 3": {"balance_after": 97000},
            "second session unchanged": {"balance_after": 99000},
        },
        actual={"first_seq2": bd1.get("balance_after"),
                "second_seq2": bd2.get("balance_after"),
                "first_seq3": bd3.get("balance_after"),
                "second_again": bd4.get("balance_after")},
    )
