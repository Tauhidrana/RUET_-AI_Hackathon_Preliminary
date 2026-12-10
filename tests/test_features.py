"""Verify every feature of the keyword table against its documented meaning.

The Rule Language's keyword table is the source of truth: each row says what
is counted, the key, the window, the filter, the aggregate and whether the
current event counts. These tests check each row of that table against the
implementation, so a mismatch with the PDF is caught here.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.features import REGISTRY, compute_features

from conftest import BASE_TS


def make_event(event_type: str, ts: str, **fields) -> dict:
    event = {"type": event_type, "ts": ts, **fields}
    event["_ts_dt"] = datetime.fromisoformat(ts)
    return event


def at(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


CUSTOMER = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 100,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}


def transfer_event(seq: int, ts: str, account_id="A-1", amount=1000, cp="X-1", **extra) -> dict:
    event = {
        "type": "TRANSFER",
        "ts": ts,
        "seq": seq,
        "customer": dict(CUSTOMER),
        "account_id": account_id,
        "amount": amount,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": cp,
            "bank": "Eastern Bank",
            "name": "Payee",
            "first_seen": None,
        },
    }
    event.update(extra)
    event["_ts_dt"] = at(ts)
    return event


def card_event(seq: int, ts: str, card_id="CARD-1", amount=500, **extra) -> dict:
    event = {
        "type": "CARD_TXN",
        "ts": ts,
        "seq": seq,
        "customer": dict(CUSTOMER),
        "account_id": "A-1",
        "amount": amount,
        "card_id": card_id,
        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
        "entry_mode": "ONLINE",
    }
    event.update(extra)
    event["_ts_dt"] = at(ts)
    return event


def cashout_event(seq: int, ts: str, account_id="A-1", amount=1000, agent="AG-1", **extra) -> dict:
    event = {
        "type": "MFS_CASHOUT",
        "ts": ts,
        "seq": seq,
        "customer": dict(CUSTOMER),
        "account_id": account_id,
        "amount": amount,
        "agent_id": agent,
        "geo": "Dhaka",
    }
    event.update(extra)
    event["_ts_dt"] = at(ts)
    return event


def bill_event(seq: int, ts: str, account_id="A-1", amount=300, **extra) -> dict:
    event = {
        "type": "BILL_PAY",
        "ts": ts,
        "seq": seq,
        "customer": dict(CUSTOMER),
        "account_id": account_id,
        "amount": amount,
        "biller_category": "ELECTRICITY",
    }
    event.update(extra)
    event["_ts_dt"] = at(ts)
    return event


def login_event(seq: int, ts: str, success=False, device="D-1", cid="C-1", **extra) -> dict:
    event = {
        "type": "LOGIN",
        "ts": ts,
        "seq": seq,
        "customer": dict(CUSTOMER, id=cid),
        "device_id": device,
        "geo": "Dhaka",
        "success": success,
    }
    event.update(extra)
    event["_ts_dt"] = at(ts)
    return event


def feature(name: str, current: dict, history: list[dict]) -> object:
    return compute_features({name}, current, history)[name]


class TestOutgoingPaymentFeatures:
    """f.out_count_{N}m, f.out_cnt_60m, f.out_sum_{N}m, f.out_sum_30m_inc."""

    def test_out_count_windows(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            transfer_event(2, "2026-12-10T22:51:00+06:00"),
            transfer_event(3, "2026-12-10T22:46:00+06:00"),
            transfer_event(4, "2026-12-10T22:41:00+06:00"),
        ]
        # 9 minutes -> in the 10-minute window only.
        assert feature("f.out_count_10m", current, history) == 1
        # 14 minutes -> in the 15-minute window.
        assert feature("f.out_count_15m", current, history) == 2
        # 19 minutes -> in the 20-minute window.
        assert feature("f.out_count_20m", current, history) == 3

    def test_out_cnt_60m(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [transfer_event(2, "2026-12-10T22:10:00+06:00")]
        assert feature("f.out_cnt_60m", current, history) == 1

    def test_out_count_covers_all_four_kinds(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            transfer_event(2, "2026-12-10T22:55:00+06:00"),
            cashout_event(3, "2026-12-10T22:56:00+06:00"),
            card_event(4, "2026-12-10T22:57:00+06:00"),
            bill_event(5, "2026-12-10T22:58:00+06:00"),
        ]
        assert feature("f.out_count_10m", current, history) == 4

    def test_out_sum_windows_and_amounts(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            transfer_event(2, "2026-12-10T22:50:00+06:00", amount=100),
            transfer_event(3, "2026-12-10T22:40:00+06:00", amount=200),
        ]
        assert feature("f.out_sum_15m", current, history) == 100
        assert feature("f.out_sum_30m", current, history) == 300
        assert feature("f.out_sum_60m", current, history) == 300

    def test_out_sum_30m_inc_includes_the_current_event(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", amount=500)
        assert feature("f.out_sum_30m_inc", current, []) == 500
        assert feature("f.out_sum_30m", current, []) == 0

    def test_out_new_sum_90m_only_counts_new_payees(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        new_payee = transfer_event(2, "2026-12-10T22:30:00+06:00", amount=700)
        known_payee = transfer_event(3, "2026-12-10T22:31:00+06:00", amount=900)
        known_payee["counterparty"]["first_seen"] = "2026-01-01"
        assert feature("f.out_new_sum_90m", current, [new_payee, known_payee]) == 700

    def test_bills_20m(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            bill_event(2, "2026-12-10T22:45:00+06:00"),
            bill_event(3, "2026-12-10T22:30:00+06:00"),
        ]
        assert feature("f.bills_20m", current, history) == 1


class TestCardFeatures:
    def test_card_count_windows_are_keyed_on_the_card(self):
        current = card_event(99, "2026-12-10T23:00:00+06:00", card_id="CARD-1")
        history = [
            card_event(2, "2026-12-10T22:56:00+06:00", card_id="CARD-1"),
            card_event(3, "2026-12-10T22:50:00+06:00", card_id="CARD-2"),
        ]
        assert feature("f.card_cnt_5m", current, history) == 1
        assert feature("f.card_count_10m", current, history) == 1
        assert feature("f.card_txn_15m", current, history) == 1
        assert feature("f.card_30m", current, history) == 1

    def test_small_card_10m_counts_amounts_at_most_100(self):
        current = card_event(99, "2026-12-10T23:00:00+06:00", card_id="CARD-1")
        history = [
            card_event(2, "2026-12-10T22:55:00+06:00", amount=100),
            card_event(3, "2026-12-10T22:54:00+06:00", amount=101),
            card_event(4, "2026-12-10T22:53:00+06:00", amount=50),
        ]
        assert feature("f.small_card_10m", current, history) == 2

    def test_card_max_windows(self):
        current = card_event(99, "2026-12-10T23:00:00+06:00", card_id="CARD-1", amount=10)
        history = [
            card_event(2, "2026-12-10T22:40:00+06:00", amount=900),
            card_event(3, "2026-12-10T21:50:00+06:00", amount=1500),
        ]
        # The 120-minute window sees both; the 30-minute window sees only one.
        assert feature("f.card_max_120m", current, history) == 1500
        assert feature("f.card_max_30m", current, history) == 900

    def test_card_max_120m_includes_the_current_event(self):
        current = card_event(99, "2026-12-10T23:00:00+06:00", card_id="CARD-1", amount=999)
        assert feature("f.card_max_120m", current, []) == 999
        assert feature("f.card_max_30m", current, []) is None


class TestCashoutFeatures:
    def test_cash_count_60m_is_keyed_on_the_customer(self):
        current = cashout_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            cashout_event(2, "2026-12-10T22:30:00+06:00", account_id="A-9"),
        ]
        # Same customer, different account: it counts.
        assert feature("f.cash_count_60m", current, history) == 1

    def test_cashouts_10m_is_keyed_on_the_account(self):
        current = cashout_event(99, "2026-12-10T23:00:00+06:00", account_id="A-1")
        history = [
            cashout_event(2, "2026-12-10T22:55:00+06:00", account_id="A-9"),
        ]
        # Different account: it does not count.
        assert feature("f.cashouts_10m", current, history) == 0

    def test_cash_max_45m(self):
        current = cashout_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            cashout_event(2, "2026-12-10T22:30:00+06:00", amount=700),
            cashout_event(3, "2026-12-10T23:30:00+06:00", amount=999),
        ]
        # The second one is in the future, so it does not count.
        assert feature("f.cash_max_45m", current, history) == 700

    def test_agents_90m_counts_distinct_agents(self):
        current = cashout_event(99, "2026-12-10T23:00:00+06:00", agent="AG-9")
        history = [
            cashout_event(2, "2026-12-10T22:40:00+06:00", agent="AG-1"),
            cashout_event(3, "2026-12-10T22:41:00+06:00", agent="AG-1"),
            cashout_event(4, "2026-12-10T22:42:00+06:00", agent="AG-2"),
        ]
        # The current event also counts: AG-1, AG-2, AG-9.
        assert feature("f.agents_90m", current, history) == 3


class TestTransferFeatures:
    def test_tr_max_60m(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [transfer_event(2, "2026-12-10T22:30:00+06:00", amount=4000)]
        assert feature("f.tr_max_60m", current, history) == 4000

    def test_cust_amt_60m_covers_transfers_and_logins(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            transfer_event(2, "2026-12-10T22:30:00+06:00", amount=1000),
            login_event(3, "2026-12-10T22:31:00+06:00"),
            transfer_event(4, "2026-12-10T22:32:00+06:00", amount=500),
        ]
        # The login has no amount, so it is skipped.
        assert feature("f.cust_amt_60m", current, history) == 1500

    def test_payers_60m_counts_distinct_senders_of_a_payee(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", cp="X-9")
        history = [
            transfer_event(2, "2026-12-10T22:30:00+06:00", account_id="A-1", cp="X-9"),
            transfer_event(3, "2026-12-10T22:31:00+06:00", account_id="A-1", cp="X-9"),
            transfer_event(4, "2026-12-10T22:32:00+06:00", account_id="A-2", cp="X-9"),
            transfer_event(5, "2026-12-10T22:33:00+06:00", account_id="A-3", cp="X-OTHER"),
        ]
        assert feature("f.payers_60m", current, history) == 2

    def test_senders_windows_include_the_current_event(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", cp="X-9", account_id="A-7")
        history = [transfer_event(2, "2026-12-10T22:50:00+06:00", cp="X-9", account_id="A-1")]
        # The current event counts: A-1 and A-7.
        assert feature("f.senders_15m", current, history) == 2
        # The current event does not count: only A-1.
        assert feature("f.senders_to_cp_60m", current, history) == 1
        assert feature("f.cp_senders_30m", current, history) == 2


class TestDeviceFeatures:
    def test_dev_big_60m_counts_amounts_of_at_least_10000(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", device_id="D-1")
        history = [
            transfer_event(2, "2026-12-10T22:30:00+06:00", amount=10000),
            transfer_event(3, "2026-12-10T22:31:00+06:00", amount=9999),
            # A cash-out has no device_id of its own, so it can never match
            # this key: "a past event with no value there never counts".
            cashout_event(4, "2026-12-10T22:32:00+06:00", amount=10000),
        ]
        assert feature("f.dev_big_60m", current, history) == 1

    def test_dev_big_60m_counts_a_cashout_that_carries_a_device(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", device_id="D-1")
        history = [
            cashout_event(2, "2026-12-10T22:32:00+06:00", amount=10000, device_id="D-1"),
        ]
        assert feature("f.dev_big_60m", current, history) == 1

    def test_dev_fail_30m_counts_failed_logins(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", device_id="D-1")
        history = [
            login_event(2, "2026-12-10T22:40:00+06:00", success=False, device="D-1"),
            login_event(3, "2026-12-10T22:41:00+06:00", success=True, device="D-1"),
            login_event(4, "2026-12-10T22:10:00+06:00", success=False, device="D-1"),
        ]
        # Only the failed one inside 30 minutes.
        assert feature("f.dev_fail_30m", current, history) == 1

    def test_dev_people_60m_counts_distinct_customers(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00", device_id="D-1")
        history = [
            login_event(2, "2026-12-10T22:30:00+06:00", device="D-1", cid="C-1"),
            transfer_event(3, "2026-12-10T22:31:00+06:00", device_id="D-1"),
            login_event(4, "2026-12-10T22:32:00+06:00", device="D-1", cid="C-2"),
        ]
        assert feature("f.dev_people_60m", current, history) == 2

    def test_devices_60m_counts_distinct_devices_of_a_customer(self):
        current = login_event(99, "2026-12-10T23:00:00+06:00", device="D-3")
        history = [
            login_event(2, "2026-12-10T22:30:00+06:00", device="D-1"),
            login_event(3, "2026-12-10T22:31:00+06:00", device="D-1"),
            login_event(4, "2026-12-10T22:32:00+06:00", device="D-2"),
        ]
        # D-1 and D-2.
        assert feature("f.devices_60m", current, history) == 2


class TestFailedLoginFeatures:
    def test_failed_logins_windows(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            login_event(2, "2026-12-10T22:45:00+06:00", success=False),  # 15 min
            login_event(3, "2026-12-10T22:35:00+06:00", success=False),  # 25 min
            login_event(4, "2026-12-10T22:20:00+06:00", success=False),  # 40 min
        ]
        # 15, 25 and 40 minutes before: all inside the 45-minute window.
        assert feature("f.failed_logins_45m", current, history) == 3
        # Inside the 30-minute window: 15 and 25 minutes.
        assert feature("f.failed_logins_30m", current, history) == 2
        # Inside the 20-minute window: only the one at 15 minutes.
        assert feature("f.failed_logins_20m", current, history) == 1
        # The 25-minute window holds the same ones as the 30-minute one.
        assert feature("f.failed_25m", current, history) == 2

    def test_successful_logins_do_not_count(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [login_event(2, "2026-12-10T22:50:00+06:00", success=True)]
        assert feature("f.failed_logins_60m", current, history) == 0


class TestLatestEventFeatures:
    def test_mins_since_sim_swap(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            {"type": "SIM_SWAP", "ts": "2026-12-10T22:30:00+06:00", "seq": 2, "customer": dict(CUSTOMER)},
        ]
        history[0]["_ts_dt"] = at(history[0]["ts"])
        assert feature("f.mins_since_sim_swap", current, history) == 30

    def test_mins_since_device_change(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            {
                "type": "DEVICE_CHANGE",
                "ts": "2026-12-10T22:50:00+06:00",
                "seq": 2,
                "customer": dict(CUSTOMER),
                "old_device_id": "D-0",
                "new_device_id": "D-1",
            }
        ]
        history[0]["_ts_dt"] = at(history[0]["ts"])
        assert feature("f.mins_since_device_change", current, history) == 10

    def test_mins_since_fail_and_login(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            login_event(2, "2026-12-10T22:40:00+06:00", success=False),
            login_event(3, "2026-12-10T22:50:00+06:00", success=True),
        ]
        assert feature("f.mins_since_fail", current, history) == 20
        assert feature("f.mins_since_login", current, history) == 10

    def test_mins_since_reset(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            {
                "type": "PASSWORD_RESET",
                "ts": "2026-12-10T22:55:00+06:00",
                "seq": 2,
                "customer": dict(CUSTOMER),
                "device_id": "D-1",
                "method": "SMS_OTP",
            }
        ]
        history[0]["_ts_dt"] = at(history[0]["ts"])
        assert feature("f.mins_since_reset", current, history) == 5

    def test_mins_since_out(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [card_event(2, "2026-12-10T22:57:00+06:00")]
        assert feature("f.mins_since_out", current, history) == 3

    def test_last_memo_and_last_out_memo(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            transfer_event(2, "2026-12-10T22:50:00+06:00", memo="first"),
            transfer_event(3, "2026-12-10T22:55:00+06:00", memo="second"),
            cashout_event(4, "2026-12-10T22:57:00+06:00", memo="cash out"),
        ]
        assert feature("f.last_memo", current, history) == "second"
        assert feature("f.last_out_memo", current, history) == "cash out"

    def test_last_reset_method_and_new_device(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        history = [
            {
                "type": "PASSWORD_RESET",
                "ts": "2026-12-10T22:50:00+06:00",
                "seq": 2,
                "customer": dict(CUSTOMER),
                "device_id": "D-1",
                "method": "SMS_OTP",
            },
            {
                "type": "DEVICE_CHANGE",
                "ts": "2026-12-10T22:55:00+06:00",
                "seq": 3,
                "customer": dict(CUSTOMER),
                "old_device_id": "D-0",
                "new_device_id": "D-9",
            },
        ]
        history[0]["_ts_dt"] = at(history[0]["ts"])
        history[1]["_ts_dt"] = at(history[1]["ts"])
        assert feature("f.last_reset_method", current, history) == "SMS_OTP"
        assert feature("f.new_device", current, history) == "D-9"

    def test_latest_features_are_missing_without_history(self):
        current = transfer_event(99, "2026-12-10T23:00:00+06:00")
        for name in (
            "f.mins_since_sim_swap",
            "f.mins_since_device_change",
            "f.mins_since_fail",
            "f.mins_since_login",
            "f.mins_since_reset",
            "f.mins_since_out",
            "f.last_memo",
            "f.last_out_memo",
            "f.last_reset_method",
            "f.new_device",
        ):
            assert feature(name, current, []) is None


class TestRegistryMatchesTheKeywordTable:
    def test_every_feature_of_the_table_has_a_registry_entry(self):
        from app.keywords import FEATURE_KEYWORDS

        assert set(FEATURE_KEYWORDS) == set(REGISTRY.keys())

    def test_no_extra_registry_entries(self):
        from app.keywords import FEATURE_KEYWORDS

        assert not set(REGISTRY.keys()) - set(FEATURE_KEYWORDS)

    def test_the_registry_has_no_duplicate_names(self):
        assert len(REGISTRY) == len(set(REGISTRY.keys()))
