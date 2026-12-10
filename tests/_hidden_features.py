"""Feature scenarios for the hidden-grader simulation.

Every expected value here is derived from the Rule Language keyword table
(Rule Language Section 2) and the feature computation rules (Section 1.6),
not from the implementation.

Section 1.6 item 4 is the boundary rule that drives most of these:
"In the W minutes before this event (both ends of the window included)"
means the past event's ts lies in [ t - W, t ].
"""

from __future__ import annotations

from typing import Any

from hidden_sim import (
    CUSTOMER,
    Client,
    Runner,
    bill_pay,
    card_txn,
    device_change,
    envelope,
    login,
    mfs_cashout,
    new_session,
    password_reset,
    ruleset,
    session_end,
    sim_swap,
    transfer,
    ts,
)


# --- Rules that read exactly one feature ---------------------------------------
#
# A rule whose text names one feature makes the response's facts carry that
# feature's value, so the feature can be read straight off the response.


def feature_rule(rule_id: str, feature: str, priority: int = 10) -> dict[str, Any]:
    """A rule that reads one feature (so the response echoes it in facts)."""
    return {
        "id": rule_id,
        "priority": priority,
        "enabled": True,
        "text": (
            f"Approve it with no fraud reason when the number that the feature "
            f"{feature} reads is the number 0, and keep checking the rest."
        ),
    }


async def check_feature(
    runner: Runner,
    client: Client,
    name: str,
    feature: str,
    history: list[dict[str, Any]],
    probe: dict[str, Any],
    expected_value: Any,
    accounts: list[dict[str, Any]] | None = None,
    probe_seq: int = 2,
) -> None:
    """Run a night whose history is `history`, then probe one feature.

    The probe event is a money-out event so it reaches the rule engine, and
    the rule reads the feature under test. The expected value is the one the
    keyword table gives for that history.
    """
    session = new_session("FEAT")
    rules = ruleset([feature_rule("R-F-1", feature)])

    status, body = await client.start_night(
        session, accounts=accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000000}],
        rules=rules,
    )
    if status != 200:
        runner.record("Features", name, False,
                      detail=f"SESSION_START answered {status} {body}",
                      request={"type": "SESSION_START"}, expected={"status": 200},
                      actual={"status": status, "body": body})
        return

    seq = 2
    for event in history:
        event = dict(event)
        event["session_id"] = session
        event["seq"] = seq
        seq += 1
        st, bd = await client.post(event)
        if st != 200:
            runner.record("Features", name, False,
                          detail=f"history event seq {seq-1} answered {st} {bd}",
                          request=event, expected={"status": 200},
                          actual={"status": st, "body": bd})
            return

    probe_event = dict(probe)
    probe_event["session_id"] = session
    probe_event["seq"] = probe_seq if not history else seq
    st, bd = await client.post(probe_event)

    runner.check(
        "Features", name, probe_event,
        {"status": 200, "facts": {feature: expected_value}},
        st, bd,
    )


# --- The scenarios -------------------------------------------------------------


async def run_feature_scenarios(runner: Runner, client: Client) -> None:
    """One scenario per feature, plus the shared edge cases."""
    await _feature_windows(runner, client)
    await _feature_current_counts(runner, client)
    await _feature_keys(runner, client)
    await _feature_distinct(runner, client)
    await _feature_mins_since(runner, client)
    await _feature_max_and_latest(runner, client)
    await _feature_equality(runner, client)


async def _feature_windows(runner: Runner, client: Client) -> None:
    """The window edge: exactly at t-W*60 counts, one second outside does not.

    Rule Language 1.6 item 4: the window is [t - W*60, t], both ends in.
    """
    # f.out_count_10m over TRANSFERs of the same account.
    # The probe is at minute 100; a past transfer at minute 90 is exactly
    # t - 10*60, so it counts. One at minute 89:59 is outside.
    at_edge = transfer("S", 2, ts(90), amount=100)
    outside = transfer("S", 2, ts(100 - 600 + 1), amount=100)

    await check_feature(
        runner, client, "f.out_count_10m at the window edge (t-600s) counts",
        "f.out_count_10m", [at_edge], transfer("S", 3, ts(100)), 1,
    )
    await check_feature(
        runner, client, "f.out_count_10m one second outside the window does not count",
        "f.out_count_10m", [outside], transfer("S", 3, ts(100)), 0,
    )

    # f.out_sum_30m: same edge, with a sum.
    await check_feature(
        runner, client, "f.out_sum_30m at the window edge counts the amount",
        "f.out_sum_30m", [transfer("S", 2, ts(70), amount=250)],
        transfer("S", 3, ts(100)), 250,
    )
    await check_feature(
        runner, client, "f.out_sum_30m one second outside the window counts nothing",
        "f.out_sum_30m", [transfer("S", 2, ts(70 - 1), amount=250)],
        transfer("S", 3, ts(100)), 0,
    )

    # f.bills_20m over BILL_PAY events.
    await check_feature(
        runner, client, "f.bills_20m at the window edge counts",
        "f.bills_20m", [bill_pay("S", 2, ts(80))], bill_pay("S", 3, ts(100)), 1,
    )
    await check_feature(
        runner, client, "f.bills_20m one second outside does not count",
        "f.bills_20m", [bill_pay("S", 2, ts(79.9833 + 0.0167))],
        bill_pay("S", 3, ts(100)), 0,
    )

    # f.card_cnt_5m over CARD_TXNs of the same card.
    await check_feature(
        runner, client, "f.card_cnt_5m at the window edge counts",
        "f.card_cnt_5m", [card_txn("S", 2, ts(95))], card_txn("S", 3, ts(100)), 1,
    )
    await check_feature(
        runner, client, "f.card_cnt_5m one second outside does not count",
        "f.card_cnt_5m", [card_txn("S", 2, ts(94.9833))], card_txn("S", 3, ts(100)), 0,
    )

    # f.failed_logins_45m over failed LOGINs of the same customer.
    await check_feature(
        runner, client, "f.failed_logins_45m at the window edge counts",
        "f.failed_logins_45m", [login("S", 2, ts(55), success=False)],
        login("S", 3, ts(100)), 1,
    )
    await check_feature(
        runner, client, "f.failed_logins_45m one second outside does not count",
        "f.failed_logins_45m", [login("S", 2, ts(54.9833), success=False)],
        login("S", 3, ts(100)), 0,
    )

    # f.agents_90m over MFS cash-outs of the same account.
    await check_feature(
        runner, client, "f.agents_90m at the window edge counts",
        "f.agents_90m", [mfs_cashout("S", 2, ts(10))], mfs_cashout("S", 3, ts(100)), 1,
    )
    await check_feature(
        runner, client, "f.agents_90m one second outside does not count",
        "f.agents_90m", [mfs_cashout("S", 2, ts(9.9833))], mfs_cashout("S", 3, ts(100)), 0,
    )


async def _feature_current_counts(runner: Runner, client: Client) -> None:
    """Whether the current event counts.

    Rule Language 2: f.out_sum_30m_inc says "The current event also counts if
    it qualifies"; f.out_sum_30m says "The current event does not count".
    """
    # f.out_sum_30m_inc, probe is itself a TRANSFER of 500 on the same account:
    # the current event counts, so the sum is 500 (plus any history).
    await check_feature(
        runner, client, "f.out_sum_30m_inc counts the current event",
        "f.out_sum_30m_inc", [], transfer("S", 2, ts(100), amount=500), 500,
    )
    await check_feature(
        runner, client, "f.out_sum_30m does not count the current event",
        "f.out_sum_30m", [], transfer("S", 2, ts(100), amount=500), 0,
    )

    # f.card_max_120m counts the current event; f.card_max_30m does not.
    await check_feature(
        runner, client, "f.card_max_120m counts the current event",
        "f.card_max_120m", [], card_txn("S", 2, ts(100), amount=700), 700,
    )
    await check_feature(
        runner, client, "f.card_max_30m does not count the current event",
        "f.card_max_30m", [], card_txn("S", 2, ts(100), amount=700), None,
    )

    # f.agents_90m counts the current event.
    await check_feature(
        runner, client, "f.agents_90m counts the current event",
        "f.agents_90m", [], mfs_cashout("S", 2, ts(100), agent_id="AG-1"), 1,
    )
    # f.cp_senders_30m counts the current event.
    await check_feature(
        runner, client, "f.cp_senders_30m counts the current event",
        "f.cp_senders_30m", [], transfer("S", 2, ts(100), counterparty_account="X-1"), 1,
    )
    # f.senders_15m counts the current event.
    await check_feature(
        runner, client, "f.senders_15m counts the current event",
        "f.senders_15m", [], transfer("S", 2, ts(100), counterparty_account="X-1"), 1,
    )
    # f.payers_60m does not count the current event.
    await check_feature(
        runner, client, "f.payers_60m does not count the current event",
        "f.payers_60m", [], transfer("S", 2, ts(100), counterparty_account="X-1"), 0,
    )
    # f.senders_to_cp_60m does not count the current event.
    await check_feature(
        runner, client, "f.senders_to_cp_60m does not count the current event",
        "f.senders_to_cp_60m", [], transfer("S", 2, ts(100), counterparty_account="X-1"), 0,
    )


async def _feature_keys(runner: Runner, client: Client) -> None:
    """A past event counts only when the key value is the same.

    Rule Language 1.6 item 3.
    """
    other_customer = dict(CUSTOMER)
    other_customer["id"] = "C-2"

    # f.out_count_10m keys on account_id: another account does not count.
    await check_feature(
        runner, client, "f.out_count_10m ignores another account",
        "f.out_count_10m",
        [transfer("S", 2, ts(95), account_id="A-2")],
        transfer("S", 3, ts(100), account_id="A-1"), 0,
        accounts=[
            {"account_id": "A-1", "customer_id": "C-1", "balance": 1000000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 1000000},
        ],
    )
    # f.cash_count_60m keys on customer.id: another customer does not count.
    await check_feature(
        runner, client, "f.cash_count_60m ignores another customer",
        "f.cash_count_60m",
        [mfs_cashout("S", 2, ts(95), customer=other_customer)],
        mfs_cashout("S", 3, ts(100)), 0,
    )
    # f.card_count_10m keys on card_id: another card does not count.
    await check_feature(
        runner, client, "f.card_count_10m ignores another card",
        "f.card_count_10m",
        [card_txn("S", 2, ts(95), card_id="CARD-2")],
        card_txn("S", 3, ts(100), card_id="CARD-1"), 0,
    )
    # f.dev_fail_30m keys on device_id: another device does not count.
    await check_feature(
        runner, client, "f.dev_fail_30m ignores another device",
        "f.dev_fail_30m",
        [login("S", 2, ts(95), success=False, device_id="D-2")],
        login("S", 3, ts(100), device_id="D-1"), 0,
    )
    # f.payers_60m keys on counterparty.account_id: another payee does not count.
    await check_feature(
        runner, client, "f.payers_60m ignores another payee account",
        "f.payers_60m",
        [transfer("S", 2, ts(95), counterparty_account="X-2")],
        transfer("S", 3, ts(100), counterparty_account="X-1"), 0,
    )
    # f.devices_60m keys on customer.id: another customer does not count.
    await check_feature(
        runner, client, "f.devices_60m ignores another customer",
        "f.devices_60m",
        [login("S", 2, ts(95), device_id="D-9", customer=other_customer)],
        login("S", 3, ts(100)), 0,
    )


async def _feature_distinct(runner: Runner, client: Client) -> None:
    """Distinct counts treat different values as different."""
    # f.dev_people_60m: distinct customer.id on the same device.
    customer_b = dict(CUSTOMER)
    customer_b["id"] = "C-2"
    await check_feature(
        runner, client, "f.dev_people_60m counts distinct customers on one device",
        "f.dev_people_60m",
        [
            login("S", 2, ts(95), device_id="D-1"),
            login("S", 3, ts(94), device_id="D-1", customer=customer_b),
            login("S", 4, ts(93), device_id="D-1"),
        ],
        login("S", 5, ts(100), device_id="D-1"), 2,
    )
    # f.agents_90m: distinct agent_id on the same account.
    await check_feature(
        runner, client, "f.agents_90m counts distinct agents",
        "f.agents_90m",
        [
            mfs_cashout("S", 2, ts(95), agent_id="AG-1"),
            mfs_cashout("S", 3, ts(94), agent_id="AG-1"),
            mfs_cashout("S", 4, ts(93), agent_id="AG-2"),
        ],
        mfs_cashout("S", 5, ts(100), agent_id="AG-3"), 2,
    )
    # f.senders_15m: distinct sender account_id for one payee.
    await check_feature(
        runner, client, "f.senders_15m counts distinct senders for one payee",
        "f.senders_15m",
        [
            transfer("S", 2, ts(95), counterparty_account="X-1", account_id="A-1"),
            transfer("S", 3, ts(94), counterparty_account="X-1", account_id="A-1"),
        ],
        transfer("S", 4, ts(100), counterparty_account="X-1", account_id="A-2"), 1,
        accounts=[
            {"account_id": "A-1", "customer_id": "C-1", "balance": 1000000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 1000000},
        ],
    )


async def _feature_mins_since(runner: Runner, client: Client) -> None:
    """Minutes since, rounded down (Rule Language 1.6 item 4)."""
    # f.mins_since_sim_swap: floor((t - ts_latest)/60).
    await check_feature(
        runner, client, "f.mins_since_sim_swap floors to whole minutes",
        "f.mins_since_sim_swap",
        [sim_swap("S", 2, ts(40))],
        transfer("S", 3, ts(100)), 60,
    )
    await check_feature(
        runner, client, "f.mins_since_sim_swap floors 90.5 minutes to 90",
        "f.mins_since_sim_swap",
        [sim_swap("S", 2, ts(9.5))],
        transfer("S", 3, ts(100)), 90,
    )
    # f.mins_since_login: the latest earlier successful login.
    await check_feature(
        runner, client, "f.mins_since_login counts from the latest success",
        "f.mins_since_login",
        [
            login("S", 2, ts(20), success=True),
            login("S", 3, ts(80), success=True),
        ],
        transfer("S", 4, ts(100)), 20,
    )
    # f.mins_since_fail: the latest earlier failed login.
    await check_feature(
        runner, client, "f.mins_since_fail counts from the latest failure",
        "f.mins_since_fail",
        [login("S", 2, ts(30), success=False)],
        transfer("S", 3, ts(100)), 70,
    )
    # f.mins_since_reset: the latest earlier password reset.
    await check_feature(
        runner, client, "f.mins_since_reset counts from the latest reset",
        "f.mins_since_reset",
        [password_reset("S", 2, ts(70), method="SMS_OTP")],
        transfer("S", 3, ts(100)), 30,
    )
    # f.mins_since_device_change: the latest earlier device change.
    await check_feature(
        runner, client, "f.mins_since_device_change counts from the latest change",
        "f.mins_since_device_change",
        [device_change("S", 2, ts(55), new_device_id="D-9")],
        transfer("S", 3, ts(100)), 45,
    )
    # f.mins_since_out: the latest earlier outgoing money event.
    await check_feature(
        runner, client, "f.mins_since_out counts from the latest outgoing event",
        "f.mins_since_out",
        [transfer("S", 2, ts(85), amount=100)],
        transfer("S", 3, ts(100)), 15,
    )
    # f.mins_since_out is missing when there is no earlier outgoing event.
    await check_feature(
        runner, client, "f.mins_since_out is missing with no earlier outgoing event",
        "f.mins_since_out", [], transfer("S", 2, ts(100)), None,
    )


async def _feature_max_and_latest(runner: Runner, client: Client) -> None:
    """Max and latest-event features."""
    # f.cash_max_45m: the largest amount among earlier cash-outs.
    await check_feature(
        runner, client, "f.cash_max_45m takes the largest earlier amount",
        "f.cash_max_45m",
        [
            mfs_cashout("S", 2, ts(95), amount=300),
            mfs_cashout("S", 3, ts(94), amount=900),
            mfs_cashout("S", 4, ts(93), amount=500),
        ],
        mfs_cashout("S", 5, ts(100), amount=100), 900,
    )
    # f.card_max_30m excludes the current event.
    await check_feature(
        runner, client, "f.card_max_30m takes the largest earlier amount",
        "f.card_max_30m",
        [
            card_txn("S", 2, ts(95), amount=300),
            card_txn("S", 3, ts(94), amount=900),
        ],
        card_txn("S", 4, ts(100), amount=500), 900,
    )
    # f.tr_max_60m: the largest earlier transfer.
    await check_feature(
        runner, client, "f.tr_max_60m takes the largest earlier transfer",
        "f.tr_max_60m",
        [
            transfer("S", 2, ts(95), amount=300),
            transfer("S", 3, ts(94), amount=900),
        ],
        transfer("S", 4, ts(100), amount=500), 900,
    )
    # f.last_memo: the memo of the latest earlier transfer.
    await check_feature(
        runner, client, "f.last_memo is the memo of the latest earlier transfer",
        "f.last_memo",
        [
            transfer("S", 2, ts(95), memo="first memo"),
            transfer("S", 3, ts(94), memo="latest memo"),
        ],
        transfer("S", 4, ts(100)), "latest memo",
    )
    # f.last_out_memo covers transfers and MFS cash-outs.
    await check_feature(
        runner, client, "f.last_out_memo is the memo of the latest earlier outgoing event",
        "f.last_out_memo",
        [
            transfer("S", 2, ts(95), memo="transfer memo"),
            mfs_cashout("S", 3, ts(94), memo="cashout memo"),
        ],
        transfer("S", 4, ts(100)), "cashout memo",
    )
    # f.last_reset_method: the method of the latest earlier reset.
    await check_feature(
        runner, client, "f.last_reset_method is the method of the latest reset",
        "f.last_reset_method",
        [
            password_reset("S", 2, ts(95), method="SMS_OTP"),
            password_reset("S", 3, ts(94), method="CALL_CENTER"),
        ],
        transfer("S", 4, ts(100)), "CALL_CENTER",
    )
    # f.new_device: the new_device_id of the latest earlier device change.
    await check_feature(
        runner, client, "f.new_device is the new device of the latest change",
        "f.new_device",
        [
            device_change("S", 2, ts(95), new_device_id="D-5"),
            device_change("S", 3, ts(94), new_device_id="D-9"),
        ],
        transfer("S", 4, ts(100)), "D-9",
    )


async def _feature_equality(runner: Runner, client: Client) -> None:
    """Filters, sums and the remaining features of the table."""
    # f.small_card_10m: card payments of at most 100.
    await check_feature(
        runner, client, "f.small_card_10m counts only amounts at most 100",
        "f.small_card_10m",
        [
            card_txn("S", 2, ts(95), amount=50),
            card_txn("S", 3, ts(94), amount=100),
            card_txn("S", 4, ts(93), amount=101),
        ],
        card_txn("S", 5, ts(100), amount=100), 2,
    )
    # f.dev_big_60m: transfers and cash-outs of at least 10000.
    await check_feature(
        runner, client, "f.dev_big_60m counts only amounts of at least 10000",
        "f.dev_big_60m",
        [
            transfer("S", 2, ts(95), amount=10000, device_id="D-1"),
            transfer("S", 3, ts(94), amount=9999, device_id="D-1"),
            mfs_cashout("S", 4, ts(93), amount=20000),
        ],
        transfer("S", 5, ts(100), device_id="D-1"), 2,
    )
    # f.out_new_sum_90m: transfers whose counterparty.first_seen is null.
    await check_feature(
        runner, client, "f.out_new_sum_90m sums transfers to never-seen payees",
        "f.out_new_sum_90m",
        [
            transfer("S", 2, ts(95), amount=100, first_seen=None),
            transfer("S", 3, ts(94), amount=200, first_seen="2026-01-01"),
            transfer("S", 4, ts(93), amount=400, first_seen=None),
        ],
        transfer("S", 5, ts(100)), 500,
    )
    # f.cust_amt_60m: transfers and logins of the same customer that carry
    # an amount. A LOGIN has no amount, so only the transfers count.
    await check_feature(
        runner, client, "f.cust_amt_60m skips events without an amount",
        "f.cust_amt_60m",
        [
            transfer("S", 2, ts(95), amount=100),
            login("S", 3, ts(94)),
            transfer("S", 4, ts(93), amount=250),
        ],
        transfer("S", 5, ts(100)), 350,
    )
    # f.failed_25m.
    await check_feature(
        runner, client, "f.failed_25m counts failed logins of the customer",
        "f.failed_25m",
        [
            login("S", 2, ts(95), success=False),
            login("S", 3, ts(94), success=True),
            login("S", 4, ts(93), success=False),
        ],
        transfer("S", 5, ts(100)), 2,
    )
    # f.out_cnt_60m: all four outgoing kinds of the same account.
    await check_feature(
        runner, client, "f.out_cnt_60m counts transfers, cash-outs, cards and bills",
        "f.out_cnt_60m",
        [
            transfer("S", 2, ts(95)),
            mfs_cashout("S", 3, ts(94)),
            card_txn("S", 4, ts(93)),
            bill_pay("S", 5, ts(92)),
        ],
        transfer("S", 6, ts(100)), 4,
    )
    # f.out_count_30m and the other windows of the family.
    await check_feature(
        runner, client, "f.out_count_30m counts outgoing events of the same account",
        "f.out_count_30m",
        [transfer("S", 2, ts(80)), mfs_cashout("S", 3, ts(79))],
        transfer("S", 4, ts(100)), 2,
    )
    await check_feature(
        runner, client, "f.out_count_25m counts outgoing events of the same account",
        "f.out_count_25m",
        [transfer("S", 2, ts(80)), mfs_cashout("S", 3, ts(79))],
        transfer("S", 4, ts(100)), 2,
    )
    await check_feature(
        runner, client, "f.out_count_20m counts outgoing events of the same account",
        "f.out_count_20m",
        [transfer("S", 2, ts(80)), mfs_cashout("S", 3, ts(79))],
        transfer("S", 4, ts(100)), 2,
    )
    await check_feature(
        runner, client, "f.out_count_15m counts outgoing events of the same account",
        "f.out_count_15m",
        [transfer("S", 2, ts(80)), mfs_cashout("S", 3, ts(79))],
        transfer("S", 4, ts(100)), 2,
    )
    await check_feature(
        runner, client, "f.out_count_10m counts outgoing events of the same account",
        "f.out_count_10m",
        [transfer("S", 2, ts(95)), mfs_cashout("S", 3, ts(94))],
        transfer("S", 4, ts(100)), 2,
    )
    # f.out_sum_15m / f.out_sum_60m / f.out_sum_90m.
    await check_feature(
        runner, client, "f.out_sum_15m sums the earlier amounts",
        "f.out_sum_15m",
        [transfer("S", 2, ts(95), amount=100), transfer("S", 3, ts(94), amount=250)],
        transfer("S", 4, ts(100)), 350,
    )
    await check_feature(
        runner, client, "f.out_sum_60m sums the earlier amounts",
        "f.out_sum_60m",
        [transfer("S", 2, ts(95), amount=100), transfer("S", 3, ts(94), amount=250)],
        transfer("S", 4, ts(100)), 350,
    )
    await check_feature(
        runner, client, "f.out_sum_90m sums the earlier amounts",
        "f.out_sum_90m",
        [transfer("S", 2, ts(95), amount=100), transfer("S", 3, ts(94), amount=250)],
        transfer("S", 4, ts(100)), 350,
    )
    # f.card_30m, f.card_txn_15m.
    await check_feature(
        runner, client, "f.card_30m counts earlier card payments of the card",
        "f.card_30m",
        [card_txn("S", 2, ts(80)), card_txn("S", 3, ts(79))],
        card_txn("S", 4, ts(100)), 2,
    )
    await check_feature(
        runner, client, "f.card_txn_15m counts earlier card payments of the card",
        "f.card_txn_15m",
        [card_txn("S", 2, ts(95)), card_txn("S", 3, ts(94))],
        card_txn("S", 4, ts(100)), 2,
    )
    # f.cashouts_10m.
    await check_feature(
        runner, client, "f.cashouts_10m counts earlier cash-outs of the account",
        "f.cashouts_10m",
        [mfs_cashout("S", 2, ts(95)), mfs_cashout("S", 3, ts(94))],
        mfs_cashout("S", 4, ts(100)), 2,
    )
    # f.dev_people_60m over logins and transfers.
    await check_feature(
        runner, client, "f.dev_people_60m counts distinct customers on one device",
        "f.dev_people_60m",
        [transfer("S", 2, ts(95), device_id="D-1")],
        transfer("S", 3, ts(100), device_id="D-1"), 1,
    )
    # f.failed_logins_20m / 30m / 60m.
    for window in (20, 30, 60):
        await check_feature(
            runner, client, f"f.failed_logins_{window}m counts failed logins",
            f"f.failed_logins_{window}m",
            [login("S", 2, ts(95), success=False)],
            transfer("S", 3, ts(100)), 1,
        )
