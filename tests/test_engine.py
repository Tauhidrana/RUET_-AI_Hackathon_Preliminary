"""Unit tests for Night Watch.

Every test here exercises observable behaviour of the API, not the shape of
the implementation.
"""

from __future__ import annotations

import asyncio
import copy
import json
import time

import pytest

from app.features import REGISTRY, compute_features
from app.rules import evaluate
from app.validation import ValidationError

from conftest import (
    BASE_TS,
    customer,
    envelope,
    login,
    make_store,
    session_start,
    sim_swap,
    transfer,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def start_night(store, rules=None, accounts=None, capacity=5, gap_ms=1500, session_id="S-1"):
    """Send a SESSION_START and return its response.

    When ``rules`` is None, the ruleset is built from the stub compiler's
    compiled rules, so a test can declare rules and have them in force.
    """
    if rules is None:
        rules = ruleset_from_compiler(store.compiler)
    event = session_start(
        session_id=session_id,
        accounts=accounts,
        ruleset=rules,
        hold_capacity_per_hour=capacity,
        gap_timeout_ms=gap_ms,
    )
    return await store.submit(event)


def ruleset_from_compiler(compiler, version="R-1", default=None):
    """Build a ruleset that lists every stub rule as an enabled rule."""
    return {
        "version": version,
        "default": default or {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": rule_id, "priority": 10 * (i + 1), "enabled": True, "text": f"stub {rule_id}"}
            for i, rule_id in enumerate(compiler.rules.keys())
        ],
    }


def rule(rule_id, when, decision="DECLINE", reason="ACCOUNT_TAKEOVER", freeze=False, stop=True):
    return {
        "id": rule_id,
        "when": when,
        "then": {"decision": decision, "reason": reason, "freeze": freeze},
        "stop": stop,
    }


def leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


# ---------------------------------------------------------------------------
# Strict operator semantics
# ---------------------------------------------------------------------------


class TestOperatorSemantics:
    def test_bool_is_not_a_number(self):
        # eq with a number never matches a boolean fact.
        assert evaluate(leaf("counterparty.is_new", "eq", 1), {"counterparty.is_new": True}) is False
        assert evaluate(leaf("counterparty.is_new", "eq", True), {"counterparty.is_new": True}) is True
        # neq needs the same JSON type too (PDF 1.4: "eq, neq - same JSON
        # type as the fact"), so a type mismatch is false, not true.
        assert evaluate(leaf("counterparty.is_new", "neq", 1), {"counterparty.is_new": True}) is False
        assert evaluate(leaf("counterparty.is_new", "neq", True), {"counterparty.is_new": True}) is False
        assert evaluate(leaf("counterparty.is_new", "neq", False), {"counterparty.is_new": True}) is True

    def test_numeric_comparison_rejects_bool_fact(self):
        assert evaluate(leaf("txn.hour", "gt", 5), {"txn.hour": True}) is False
        assert evaluate(leaf("txn.hour", "gte", 1), {"txn.hour": True}) is False
        assert evaluate(leaf("txn.hour", "lt", 5), {"txn.hour": True}) is False
        assert evaluate(leaf("txn.hour", "lte", 5), {"txn.hour": True}) is False

    def test_eq_neq_need_same_json_type(self):
        assert evaluate(leaf("event.rail", "eq", "NPSB"), {"event.rail": "NPSB"}) is True
        assert evaluate(leaf("event.rail", "eq", 5), {"event.rail": "NPSB"}) is False
        # A type mismatch makes the neq leaf false too.
        assert evaluate(leaf("event.rail", "neq", 5), {"event.rail": "NPSB"}) is False
        assert evaluate(leaf("event.amount", "eq", 100), {"event.amount": 100}) is True
        assert evaluate(leaf("event.amount", "eq", "100"), {"event.amount": 100}) is False
        assert evaluate(leaf("event.amount", "neq", "100"), {"event.amount": 100}) is False

    def test_missing_fact_is_false_for_neq_and_not_in(self):
        assert evaluate(leaf("f.mins_since_sim_swap", "neq", 60), {}) is False
        assert evaluate(leaf("f.mins_since_sim_swap", "not_in", [1, 2]), {}) is False
        assert evaluate(leaf("f.mins_since_sim_swap", "gt", 0), {}) is False
        assert evaluate(leaf("f.mins_since_sim_swap", "eq", 5), {}) is False

    def test_null_fact_is_false_except_is_missing(self):
        assert evaluate(leaf("event.memo", "eq", "x"), {"event.memo": None}) is False
        assert evaluate(leaf("event.memo", "neq", "x"), {"event.memo": None}) is False
        assert evaluate(leaf("event.memo", "is_missing", None), {"event.memo": None}) is True

    def test_not_flips_a_false_leaf_to_true(self):
        # The PDF: a missing fact makes the leaf false, and a surrounding not
        # turns that false into true.
        assert evaluate({"not": leaf("f.mins_since_sim_swap", "neq", 60)}, {}) is True
        assert evaluate({"not": leaf("f.mins_since_sim_swap", "eq", 60)}, {}) is True

    def test_unknown_fact_is_missing(self):
        assert evaluate(leaf("unknown.risk_score", "eq", 1), {}) is False
        assert evaluate(leaf("unknown.risk_score", "is_missing", None), {}) is True

    def test_in_and_not_in_type_strictness(self):
        facts = {"event.rail": "NPSB"}
        assert evaluate(leaf("event.rail", "in", ["NPSB", "BEFTN"]), facts) is True
        assert evaluate(leaf("event.rail", "in", ["RTGS"]), facts) is False
        assert evaluate(leaf("event.rail", "not_in", ["RTGS"]), facts) is True
        # An element of a different type never equals the fact.
        assert evaluate(leaf("event.amount", "in", [100]), {"event.amount": 100}) is True
        assert evaluate(leaf("event.amount", "in", ["100"]), {"event.amount": 100}) is False

    def test_empty_array_semantics(self):
        assert evaluate(leaf("event.rail", "in", []), {"event.rail": "NPSB"}) is False
        assert evaluate(leaf("event.rail", "not_in", []), {"event.rail": "NPSB"}) is True
        # not_in is still false when the fact is missing.
        assert evaluate(leaf("event.rail", "not_in", []), {}) is False

    def test_contains_any_is_case_insensitive_and_nfc_normalized(self):
        assert evaluate(leaf("event.memo", "contains_any", ["bonus"]), {"event.memo": "Invest BONUS"}) is True
        assert evaluate(leaf("event.memo", "contains_any", ["cash"]), {"event.memo": "Invest bonus"}) is False
        # An empty-string element matches any present string.
        assert evaluate(leaf("event.memo", "contains_any", [""]), {"event.memo": "anything"}) is True
        # An empty array is false.
        assert evaluate(leaf("event.memo", "contains_any", []), {"event.memo": "anything"}) is False
        # A non-string fact is false.
        assert evaluate(leaf("event.amount", "contains_any", ["1"]), {"event.amount": 100}) is False

    def test_empty_all_is_true_and_empty_any_is_false(self):
        assert evaluate({"all": []}, {}) is True
        assert evaluate({"any": []}, {}) is False

    def test_boundary_operators(self):
        facts = {"f.failed_logins_45m": 2}
        assert evaluate(leaf("f.failed_logins_45m", "gte", 2), facts) is True
        assert evaluate(leaf("f.failed_logins_45m", "gt", 2), facts) is False
        assert evaluate(leaf("f.failed_logins_45m", "lte", 2), facts) is True
        assert evaluate(leaf("f.failed_logins_45m", "lt", 2), facts) is False


# ---------------------------------------------------------------------------
# Feature windows
# ---------------------------------------------------------------------------


class TestFeatureWindows:
    def _history(self, *events):
        from datetime import datetime

        for event in events:
            event["_ts_dt"] = datetime.fromisoformat(event["ts"])
        return events

    def test_window_edges_are_inclusive(self):
        from datetime import datetime

        # A login exactly 10 minutes before the current event counts.
        past = login(seq=2, ts="2026-12-10T22:50:00+06:00")
        past["_ts_dt"] = datetime.fromisoformat(past["ts"])
        current = transfer(seq=3, ts="2026-12-10T23:00:00+06:00")
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        values = compute_features({"f.out_count_10m"}, current, [past])
        # The past event is a LOGIN, not an outgoing payment, so it is not counted.
        assert values["f.out_count_10m"] == 0

    def test_out_count_window_boundaries(self):
        from datetime import datetime

        def out(seq, ts):
            event = transfer(seq=seq, ts=ts)
            event["_ts_dt"] = datetime.fromisoformat(ts)
            return event

        current = transfer(seq=99, ts="2026-12-10T23:00:00+06:00")
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        # Exactly 10 minutes earlier: included.
        inside = out(2, "2026-12-10T22:50:00+06:00")
        assert compute_features({"f.out_count_10m"}, current, [inside])["f.out_count_10m"] == 1
        # Exactly 10 minutes and 1 second earlier: outside.
        outside = out(3, "2026-12-10T22:49:59+06:00")
        assert compute_features({"f.out_count_10m"}, current, [outside])["f.out_count_10m"] == 0
        # 30 minutes earlier is outside the 10-minute window but inside 30.
        assert compute_features({"f.out_count_30m"}, current, [outside])["f.out_count_30m"] == 1

    def test_current_event_counts_only_for_the_inc_variant(self):
        from datetime import datetime

        current = transfer(seq=3, ts="2026-12-10T23:00:00+06:00", amount=500)
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        values = compute_features({"f.out_sum_30m", "f.out_sum_30m_inc"}, current, [])
        assert values["f.out_sum_30m"] == 0
        assert values["f.out_sum_30m_inc"] == 500

    def test_missing_key_makes_the_feature_missing(self):
        from datetime import datetime

        current = login(seq=3, ts="2026-12-10T23:00:00+06:00")
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])
        # f.cashouts_10m is keyed on account_id, which a LOGIN does not have.
        values = compute_features({"f.cashouts_10m"}, current, [])
        assert values["f.cashouts_10m"] is None

    def test_past_event_without_the_key_never_counts(self):
        from datetime import datetime

        past = transfer(seq=2, ts="2026-12-10T22:55:00+06:00", account_id="A-9")
        past["_ts_dt"] = datetime.fromisoformat(past["ts"])
        current = transfer(seq=3, ts="2026-12-10T23:00:00+06:00", account_id="A-1")
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        assert compute_features({"f.out_count_10m"}, current, [past])["f.out_count_10m"] == 0

    def test_mins_since_is_floor_of_minutes(self):
        from datetime import datetime

        past = sim_swap(seq=2, ts="2026-12-10T22:44:30+06:00")
        past["_ts_dt"] = datetime.fromisoformat(past["ts"])
        current = transfer(seq=3, ts="2026-12-10T23:00:00+06:00")
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        # 15.5 minutes -> 15
        assert compute_features({"f.mins_since_sim_swap"}, current, [past])["f.mins_since_sim_swap"] == 15

    def test_counts_default_to_zero_and_max_defaults_to_missing(self):
        from datetime import datetime

        current = transfer(seq=3, ts="2026-12-10T23:00:00+06:00")
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        values = compute_features({"f.out_count_10m", "f.tr_max_60m", "f.out_sum_15m"}, current, [])
        assert values["f.out_count_10m"] == 0
        assert values["f.out_sum_15m"] == 0
        assert values["f.tr_max_60m"] is None

    def test_registry_covers_every_keyword_of_the_table(self):
        from app.keywords import FEATURE_KEYWORDS

        assert set(FEATURE_KEYWORDS) == set(REGISTRY.keys())

    def test_distinct_counts_treat_types_as_different(self):
        from datetime import datetime

        def out(seq, ts, account_id):
            event = transfer(seq=seq, ts=ts, account_id=account_id)
            event["counterparty"]["account_id"] = "X-9"
            event["_ts_dt"] = datetime.fromisoformat(ts)
            return event

        current = transfer(seq=99, ts="2026-12-10T23:00:00+06:00")
        current["counterparty"]["account_id"] = "X-9"
        current["_ts_dt"] = datetime.fromisoformat(current["ts"])

        history = [
            out(2, "2026-12-10T22:58:00+06:00", "A-1"),
            out(3, "2026-12-10T22:57:00+06:00", "A-1"),
        ]
        # One distinct sender account.
        assert compute_features({"f.senders_to_cp_60m"}, current, history)["f.senders_to_cp_60m"] == 1

        history.append(out(4, "2026-12-10T22:56:00+06:00", "A-2"))
        assert compute_features({"f.senders_to_cp_60m"}, current, history)["f.senders_to_cp_60m"] == 2


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation:
    @pytest.mark.asyncio
    async def test_unknown_session(self):
        store, _ = make_store()
        status, body = await store.submit(transfer(seq=5))
        assert status == 400
        assert body == {"error": "UNKNOWN_SESSION"}

    @pytest.mark.asyncio
    async def test_unknown_account(self):
        store, _ = make_store()
        await start_night(store)
        status, body = await store.submit(transfer(seq=2, account_id="A-NOPE"))
        assert status == 400
        assert body == {"error": "UNKNOWN_ACCOUNT"}

    @pytest.mark.asyncio
    async def test_internal_transfer_counterparty_must_be_known(self):
        store, _ = make_store()
        await start_night(store, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}])
        status, body = await store.submit(
            transfer(seq=2, rail="INTERNAL", amount=100, counterparty={
                "account_id": "A-2", "bank": "BB", "name": "Other", "first_seen": None,
            })
        )
        assert status == 400
        assert body == {"error": "UNKNOWN_ACCOUNT"}

    def test_amount_must_be_a_positive_integer(self):
        from app.validation import validate_event_fields

        event = transfer(seq=2, amount=True)
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "INVALID_FIELD"

        event = transfer(seq=2, amount=0)
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "INVALID_FIELD"

        event = transfer(seq=2, amount=10.5)
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "INVALID_FIELD"

    def test_missing_and_null_fields(self):
        from app.validation import validate_envelope, validate_event_fields

        event = transfer(seq=2)
        del event["amount"]
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "MISSING_FIELD"

        event = transfer(seq=2, amount=None)
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "MISSING_FIELD"

        event = transfer(seq=2)
        del event["session_id"]
        with pytest.raises(ValidationError) as exc:
            validate_envelope(event)
        assert exc.value.code == "MISSING_FIELD"

    def test_unknown_type_and_rail(self):
        from app.validation import validate_envelope, validate_event_fields

        event = envelope("S-1", 2, "NOT_A_TYPE")
        with pytest.raises(ValidationError) as exc:
            validate_envelope(event)
        assert exc.value.code == "UNKNOWN_TYPE"

        event = transfer(seq=2, rail="SWIFT")
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "INVALID_FIELD"

    def test_malformed_timestamp(self):
        from app.validation import validate_envelope

        event = transfer(seq=2)
        event["ts"] = "2026-12-10 23:00:00"
        with pytest.raises(ValidationError) as exc:
            validate_envelope(event)
        assert exc.value.code == "INVALID_FIELD"

    def test_counterparty_first_seen_key_is_required(self):
        from app.validation import validate_event_fields

        event = transfer(seq=2)
        del event["counterparty"]["first_seen"]
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "MISSING_FIELD"

        event = transfer(seq=2)
        event["counterparty"]["first_seen"] = "not-a-date"
        with pytest.raises(ValidationError) as exc:
            validate_event_fields(event)
        assert exc.value.code == "INVALID_FIELD"

    def test_memo_may_be_absent_or_null(self):
        from app.validation import validate_event_fields

        event = transfer(seq=2)
        validate_event_fields(event)  # absent

        event = transfer(seq=2, memo=None)
        validate_event_fields(event)  # null

        event = transfer(seq=2, memo="cash")
        validate_event_fields(event)


# ---------------------------------------------------------------------------
# Pipeline: freeze, funds, capacity
# ---------------------------------------------------------------------------


class TestPipeline:
    @pytest.mark.asyncio
    async def test_freeze_then_later_account_frozen(self):
        compiled = {
            "R-1": rule(
                "R-1",
                {"all": [leaf("event.amount", "gte", 5000)]},
                decision="DECLINE",
                reason="ACCOUNT_TAKEOVER",
                freeze=True,
            )
        }
        store, compiler = make_store(compiled)
        await start_night(store)

        status, body = await store.submit(transfer(seq=2, amount=6000))
        assert status == 200
        assert body["decision"] == "DECLINE"
        assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
        assert body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert body["balance_after"] == 100000

        # The next money-out event is declined at step 2.
        status, body = await store.submit(transfer(seq=3, amount=100))
        assert body["decision"] == "DECLINE"
        assert body["reason_codes"] == ["ACCOUNT_FROZEN"]
        assert body["matched_rules"] == []
        assert body["actions"] == []
        assert body["balance_after"] == 100000

    @pytest.mark.asyncio
    async def test_money_in_is_still_credited_into_a_frozen_account(self):
        compiled = {
            "R-1": rule(
                "R-1",
                leaf("event.amount", "gte", 5000),
                decision="DECLINE",
                reason="ACCOUNT_TAKEOVER",
                freeze=True,
            )
        }
        store, _ = make_store(compiled)
        await start_night(store)
        await store.submit(transfer(seq=2, amount=6000))

        salary = envelope("S-1", 3, "SALARY_CREDIT")
        salary.update({"customer": customer(), "account_id": "A-1", "amount": 5000, "source": "ACME"})
        status, body = await store.submit(salary)
        assert body["decision"] == "APPROVE"
        assert body["reason_codes"] == ["NONE"]
        assert body["matched_rules"] == []
        assert body["balance_after"] == 105000

    @pytest.mark.asyncio
    async def test_insufficient_funds(self):
        store, _ = make_store()
        await start_night(store, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 500}])
        status, body = await store.submit(transfer(seq=2, amount=1000))
        assert body["decision"] == "DECLINE"
        assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
        assert body["matched_rules"] == []
        assert body["actions"] == []
        assert body["balance_after"] == 500

    @pytest.mark.asyncio
    async def test_hold_capacity_per_dhaka_hour(self):
        compiled = {
            "R-1": rule(
                "R-1",
                leaf("event.amount", "gte", 1),
                decision="HOLD",
                reason="ACCOUNT_TAKEOVER",
                freeze=False,
                stop=True,
            )
        }
        store, _ = make_store(compiled)
        await start_night(store, capacity=2)

        # Two holds in the same Dhaka hour use the capacity.
        _, first = await store.submit(transfer(seq=2, amount=100, ts="2026-12-10T23:10:00+06:00"))
        assert first["decision"] == "HOLD"
        assert first["reason_codes"] == ["ACCOUNT_TAKEOVER"]

        _, second = await store.submit(transfer(seq=3, amount=100, ts="2026-12-10T23:20:00+06:00"))
        assert second["decision"] == "HOLD"

        # The third one in that hour is turned into an APPROVE.
        _, third = await store.submit(transfer(seq=4, amount=100, ts="2026-12-10T23:30:00+06:00"))
        assert third["decision"] == "APPROVE"
        assert third["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        # matched_rules does not change.
        assert third["matched_rules"] == ["R-1"]

        # A different Dhaka hour has its own capacity.
        _, fourth = await store.submit(transfer(seq=5, amount=100, ts="2026-12-11T00:10:00+06:00"))
        assert fourth["decision"] == "HOLD"

    @pytest.mark.asyncio
    async def test_hold_turned_into_approve_does_not_use_capacity(self):
        compiled = {
            "R-1": rule(
                "R-1",
                leaf("event.amount", "gte", 1),
                decision="HOLD",
                reason="ACCOUNT_TAKEOVER",
                stop=True,
            )
        }
        store, _ = make_store(compiled)
        await start_night(store, capacity=1)

        _, first = await store.submit(transfer(seq=2, amount=100))
        assert first["decision"] == "HOLD"

        # The second becomes an APPROVE and must not consume capacity.
        _, second = await store.submit(transfer(seq=3, amount=100))
        assert second["decision"] == "APPROVE"

        # In the next hour the capacity is fresh again.
        _, third = await store.submit(transfer(seq=4, amount=100, ts="2026-12-11T00:10:00+06:00"))
        assert third["decision"] == "HOLD"

    @pytest.mark.asyncio
    async def test_money_in_skips_the_rules(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 1), decision="DECLINE", reason="MULE_ACTIVITY")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        salary = envelope("S-1", 2, "SALARY_CREDIT")
        salary.update({"customer": customer(), "account_id": "A-1", "amount": 5000, "source": "ACME"})
        _, body = await store.submit(salary)
        assert body["decision"] == "APPROVE"
        assert body["reason_codes"] == ["NONE"]
        assert body["matched_rules"] == []
        assert body["balance_after"] == 105000


# ---------------------------------------------------------------------------
# Analyst verdicts
# ---------------------------------------------------------------------------


class TestAnalystVerdicts:
    @pytest.mark.asyncio
    async def test_fraud_releases_the_reserved_amount(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        _, held = await store.submit(transfer(seq=2, amount=1000))
        assert held["decision"] == "HOLD"
        assert held["balance_after"] == 99000  # reserved

        verdict = envelope("S-1", 3, "ANALYST_VERDICT")
        verdict.update({"ref_seq": 2, "verdict": "FRAUD"})
        status, body = await store.submit(verdict)
        assert status == 200
        assert body["decision"] == "ACK"
        assert body["reason_codes"] == ["NONE"]
        assert body["matched_rules"] == []
        assert body["actions"] == []

        # The amount is back with the customer.
        assert store.get("S-1").state.account_balance("A-1") == 100000

    @pytest.mark.asyncio
    async def test_legit_captures_the_reserved_amount(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        await store.submit(transfer(seq=2, amount=1000))
        verdict = envelope("S-1", 3, "ANALYST_VERDICT")
        verdict.update({"ref_seq": 2, "verdict": "LEGIT"})
        await store.submit(verdict)

        # The debit stands.
        assert store.get("S-1").state.account_balance("A-1") == 99000

    @pytest.mark.asyncio
    async def test_legit_internal_transfer_credits_the_receiver(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(
            store,
            accounts=[
                {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 500},
            ],
        )

        await store.submit(
            transfer(
                seq=2,
                amount=1000,
                rail="INTERNAL",
                counterparty={"account_id": "A-2", "bank": "BB", "name": "Other", "first_seen": None},
            )
        )
        # The receiver is not credited while the transfer is held.
        assert store.get("S-1").state.account_balance("A-2") == 500

        verdict = envelope("S-1", 3, "ANALYST_VERDICT")
        verdict.update({"ref_seq": 2, "verdict": "LEGIT"})
        await store.submit(verdict)

        assert store.get("S-1").state.account_balance("A-2") == 1500
        assert store.get("S-1").state.account_balance("A-1") == 99000

    @pytest.mark.asyncio
    async def test_approved_internal_transfer_credits_the_receiver_immediately(self):
        store, _ = make_store()
        await start_night(
            store,
            accounts=[
                {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 500},
            ],
        )
        _, body = await store.submit(
            transfer(
                seq=2,
                amount=1000,
                rail="INTERNAL",
                counterparty={"account_id": "A-2", "bank": "BB", "name": "Other", "first_seen": None},
            )
        )
        assert body["decision"] == "APPROVE"
        assert body["balance_after"] == 99000
        assert store.get("S-1").state.account_balance("A-2") == 1500

    @pytest.mark.asyncio
    async def test_verdict_on_a_non_hold_has_no_money_effect(self):
        store, _ = make_store()
        await start_night(store)
        await store.submit(transfer(seq=2, amount=1000))

        verdict = envelope("S-1", 3, "ANALYST_VERDICT")
        verdict.update({"ref_seq": 2, "verdict": "FRAUD"})
        _, body = await store.submit(verdict)
        assert body["decision"] == "ACK"
        # The approved debit stands.
        assert store.get("S-1").state.account_balance("A-1") == 99000

    @pytest.mark.asyncio
    async def test_fraud_verdict_confirms_the_payee(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        await store.submit(transfer(seq=2, amount=1000))
        verdict = envelope("S-1", 3, "ANALYST_VERDICT")
        verdict.update({"ref_seq": 2, "verdict": "FRAUD"})
        await store.submit(verdict)

        assert "X-1" in store.get("S-1").state.confirmed_fraud_payees

        # A later transfer to that payee sees counterparty.confirmed_fraud.
        compiled_rules = {
            "R-1": rule(
                "R-1",
                leaf("counterparty.confirmed_fraud", "eq", True),
                decision="DECLINE",
                reason="MULE_ACTIVITY",
            ),
            "R-2": rule("R-2", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER"),
        }
        store.compiler.rules = compiled_rules
        await store.submit(
            envelope("S-1", 4, "RULES_UPDATE")
            | {
                "rules": {
                    "version": "R-2",
                    "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [
                        {"id": "R-1", "priority": 10, "enabled": True, "text": "x"},
                        {"id": "R-2", "priority": 20, "enabled": True, "text": "y"},
                    ],
                }
            }
        )

        _, body = await store.submit(transfer(seq=5, amount=100))
        assert body["decision"] == "DECLINE"
        assert body["reason_codes"] == ["MULE_ACTIVITY"]
        assert body["facts"]["counterparty.confirmed_fraud"] is True


# ---------------------------------------------------------------------------
# Idempotency and sequencing
# ---------------------------------------------------------------------------


class TestIdempotencyAndSequencing:
    @pytest.mark.asyncio
    async def test_duplicate_returns_the_identical_response(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        event = transfer(seq=2, amount=1000)
        status1, body1 = await store.submit(copy.deepcopy(event))
        status2, body2 = await store.submit(copy.deepcopy(event))
        assert status1 == status2 == 200
        assert body1 == body2

        # Even after the rules change, the duplicate repeats the first answer.
        store.compiler.rules = {}
        status3, body3 = await store.submit(copy.deepcopy(event))
        assert body3 == body1

    @pytest.mark.asyncio
    async def test_payload_mismatch(self):
        store, _ = make_store()
        await start_night(store)
        await store.submit(transfer(seq=2, amount=1000))

        status, body = await store.submit(transfer(seq=2, amount=2000))
        assert status == 409
        assert body == {"error": "PAYLOAD_MISMATCH"}

    @pytest.mark.asyncio
    async def test_payload_mismatch_ignores_received_at(self):
        store, _ = make_store()
        await start_night(store)
        event = transfer(seq=2, amount=1000)
        await store.submit(copy.deepcopy(event))

        duplicate = copy.deepcopy(event)
        duplicate["received_at"] = "2026-12-10T23:59:59+06:00"
        status, body = await store.submit(duplicate)
        assert status == 200
        assert body["decision"] == "APPROVE"

    @pytest.mark.asyncio
    async def test_gap_timeout_then_stale_seq(self):
        store, _ = make_store()
        await start_night(store, gap_ms=200)

        # seq 2 is missing; seq 3 arrives.
        status, body = await store.submit(transfer(seq=3, amount=100))
        assert status == 200
        assert body["decision"] == "APPROVE"

        # A late copy of the skipped seq is stale.
        status, body = await store.submit(transfer(seq=2, amount=100))
        assert status == 409
        assert body == {"error": "STALE_SEQ"}

    @pytest.mark.asyncio
    async def test_a_run_of_missing_seqs_is_given_up_in_one_gap_timeout(self):
        """The gap timer runs from the moment the gap was first detected.

        A run of missing seqs must not cost one timeout each: the night has
        to answer every request well inside the 8-second budget.
        """
        store, _ = make_store()
        await start_night(store, gap_ms=1500)

        started = time.monotonic()
        status, body = await store.submit(transfer(seq=10, amount=100))
        elapsed = time.monotonic() - started

        assert status == 200
        assert body["decision"] == "APPROVE"
        # seqs 2 to 9 were given up in a single gap timeout.
        assert elapsed < 4.0
        assert sorted(store.get("S-1")._skipped) == [2, 3, 4, 5, 6, 7, 8, 9]

    @pytest.mark.asyncio
    async def test_an_invalid_event_does_not_take_its_seq(self):
        """An invalid event changes no state and does not take its seq's turn."""
        store, _ = make_store()
        await start_night(store, gap_ms=200)

        # seq 2 carries an impossible amount: it is rejected.
        bad = transfer(seq=2, amount=True)
        status, body = await store.submit(bad)
        assert status == 400
        assert body == {"error": "INVALID_FIELD"}

        # seq 2 is still free: a valid event may take it later.
        status, body = await store.submit(transfer(seq=2, amount=100))
        assert status == 200
        assert body["decision"] == "APPROVE"

    @pytest.mark.asyncio
    async def test_a_session_without_a_session_start_is_unknown(self):
        store, _ = make_store()
        status, body = await store.submit(transfer(seq=1, amount=100))
        assert status == 400
        assert body == {"error": "UNKNOWN_SESSION"}

    @pytest.mark.asyncio
    async def test_out_of_order_events_are_processed_in_seq_order(self):
        store, _ = make_store()
        await start_night(store)

        # seq 3 arrives before seq 2.
        task3 = asyncio.create_task(store.submit(transfer(seq=3, amount=100, ts="2026-12-10T23:05:00+06:00")))
        await asyncio.sleep(0.05)
        task2 = asyncio.create_task(store.submit(transfer(seq=2, amount=100, ts="2026-12-10T23:00:00+06:00")))

        status3, body3 = await task3
        status2, body2 = await task2
        assert status2 == status3 == 200
        # The balance reflects both debits, in order.
        assert body2["balance_after"] == 99900
        assert body3["balance_after"] == 99800

    @pytest.mark.asyncio
    async def test_concurrent_duplicate_gets_the_same_answer(self):
        store, _ = make_store()
        await start_night(store)

        event = transfer(seq=2, amount=1000)
        results = await asyncio.gather(*(store.submit(copy.deepcopy(event)) for _ in range(5)))
        bodies = {json.dumps(body, sort_keys=True) for _, body in results}
        assert len(bodies) == 1

    @pytest.mark.asyncio
    async def test_thirty_concurrent_withdrawals_never_overdraw(self):
        store, _ = make_store()
        await start_night(store, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}])

        # 30 concurrent withdrawals of 1000 each against a balance of 10000.
        events = [
            transfer(seq=2 + i, amount=1000, ts="2026-12-10T23:%02d:00+06:00" % (i % 60))
            for i in range(30)
        ]
        results = await asyncio.gather(*(store.submit(copy.deepcopy(e)) for e in events))

        approved = [body for _, body in results if body["decision"] == "APPROVE"]
        declined = [body for _, body in results if body["reason_codes"] == ["INSUFFICIENT_FUNDS"]]

        assert len(approved) == 10
        assert len(declined) == 20
        assert store.get("S-1").state.account_balance("A-1") == 0
        # The balance never went negative.
        assert all(body["balance_after"] >= 0 for _, body in results)

    @pytest.mark.asyncio
    async def test_sessions_are_isolated(self):
        store, _ = make_store()
        await start_night(store, session_id="S-1")
        await start_night(store, session_id="S-2")

        await store.submit(transfer(session_id="S-1", seq=2, amount=1000))
        assert store.get("S-1").state.account_balance("A-1") == 99000
        assert store.get("S-2").state.account_balance("A-1") == 100000


# ---------------------------------------------------------------------------
# Rules and aggregation
# ---------------------------------------------------------------------------


class TestRuleAggregation:
    @pytest.mark.asyncio
    async def test_most_severe_decision_wins_and_reasons_are_deduplicated(self):
        compiled = {
            "R-A": rule("R-A", leaf("event.amount", "gte", 100), decision="HOLD", reason="ACCOUNT_TAKEOVER", stop=False),
            "R-B": rule("R-B", leaf("event.amount", "gte", 100), decision="DECLINE", reason="MULE_ACTIVITY", stop=False),
            "R-C": rule("R-C", leaf("event.amount", "gte", 100), decision="DECLINE", reason="MULE_ACTIVITY", stop=False),
        }
        store, _ = make_store(compiled)
        await start_night(store)

        _, body = await store.submit(transfer(seq=2, amount=1000))
        assert body["decision"] == "DECLINE"
        assert body["reason_codes"] == ["MULE_ACTIVITY"]
        assert body["matched_rules"] == ["R-A", "R-B", "R-C"]

    @pytest.mark.asyncio
    async def test_stop_halts_the_evaluation(self):
        compiled = {
            "R-A": rule("R-A", leaf("event.amount", "gte", 100), decision="HOLD", reason="ACCOUNT_TAKEOVER", stop=True),
            "R-B": rule("R-B", leaf("event.amount", "gte", 100), decision="DECLINE", reason="MULE_ACTIVITY", stop=False),
        }
        store, _ = make_store(compiled)
        await start_night(store)

        _, body = await store.submit(transfer(seq=2, amount=1000))
        assert body["decision"] == "HOLD"
        assert body["matched_rules"] == ["R-A"]

    @pytest.mark.asyncio
    async def test_no_rule_matched_uses_the_default(self):
        store, _ = make_store()
        await start_night(
            store,
            rules={
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        )
        _, body = await store.submit(transfer(seq=2, amount=1000))
        assert body["decision"] == "APPROVE"
        assert body["reason_codes"] == ["NONE"]
        assert body["matched_rules"] == []

    @pytest.mark.asyncio
    async def test_rules_are_ordered_by_priority_then_id(self):
        compiled = {
            "R-B": rule("R-B", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER", stop=False),
            "R-A": rule("R-A", leaf("event.amount", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER", stop=False),
        }
        store, _ = make_store(compiled)
        await start_night(store)

        # The compiled rules arrive in the ruleset's order; the engine uses
        # the order it is given, which the compiler preserves by priority.
        _, body = await store.submit(transfer(seq=2, amount=1000))
        assert body["matched_rules"] == ["R-B", "R-A"]

    @pytest.mark.asyncio
    async def test_disabled_rules_are_skipped(self):
        store, _ = make_store()
        await start_night(
            store,
            rules={
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [{"id": "R-1", "priority": 10, "enabled": False, "text": "x"}],
            },
        )
        _, body = await store.submit(transfer(seq=2, amount=1000))
        assert body["decision"] == "APPROVE"
        assert body["matched_rules"] == []

    @pytest.mark.asyncio
    async def test_facts_only_contain_the_keywords_the_enabled_rules_read(self):
        compiled = {
            "R-1": rule("R-1", leaf("f.out_count_10m", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        _, body = await store.submit(transfer(seq=2, amount=1000))
        assert set(body["facts"].keys()) == {"f.out_count_10m"}
        assert body["facts"]["f.out_count_10m"] == 0

    @pytest.mark.asyncio
    async def test_facts_are_not_echoed_for_events_that_skipped_the_rules(self):
        compiled = {
            "R-1": rule("R-1", leaf("f.out_count_10m", "gte", 1), decision="HOLD", reason="ACCOUNT_TAKEOVER")
        }
        store, _ = make_store(compiled)
        await start_night(store)

        _, body = await store.submit(login(seq=2))
        assert body["decision"] == "ACK"
        assert "facts" not in body


# ---------------------------------------------------------------------------
# Compilation
# ---------------------------------------------------------------------------


class TestCompilation:
    @pytest.mark.asyncio
    async def test_failed_session_start_keeps_the_night_but_drops_the_rules(self):
        store, compiler = make_store()
        compiler.fail_ids.add("R-1")

        ruleset = {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-1", "priority": 10, "enabled": True, "text": "x"}],
        }
        status, body = await start_night(store, rules=ruleset)
        assert status == 422
        assert body == {"error": "COMPILATION_FAILED"}

        # The night exists: its accounts work, and the default applies.
        _, transfer_body = await store.submit(transfer(seq=2, amount=1000))
        assert transfer_body["decision"] == "APPROVE"
        assert transfer_body["reason_codes"] == ["NONE"]

    @pytest.mark.asyncio
    async def test_failed_rules_update_keeps_the_previous_ruleset(self):
        compiled = {
            "R-1": rule("R-1", leaf("event.amount", "gte", 5000), decision="DECLINE", reason="MULE_ACTIVITY")
        }
        store, compiler = make_store(compiled)
        await start_night(store)

        compiler.fail_ids.add("R-2")
        update = envelope("S-1", 2, "RULES_UPDATE")
        update["rules"] = {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-2", "priority": 10, "enabled": True, "text": "y"}],
        }
        status, body = await store.submit(update)
        assert status == 422
        assert body == {"error": "COMPILATION_FAILED"}

        # The previous ruleset is still in force.
        _, transfer_body = await store.submit(transfer(seq=3, amount=6000))
        assert transfer_body["decision"] == "DECLINE"
        assert transfer_body["reason_codes"] == ["MULE_ACTIVITY"]

    @pytest.mark.asyncio
    async def test_a_failed_compilation_still_consumes_its_seq(self):
        store, compiler = make_store()
        compiler.fail_ids.add("R-1")
        await start_night(store)

        compiler.fail_ids.add("R-2")
        update = envelope("S-1", 2, "RULES_UPDATE")
        update["rules"] = {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-2", "priority": 10, "enabled": True, "text": "y"}],
        }
        status, _ = await store.submit(update)
        assert status == 422

        # seq 3 is processed normally: the 422 took seq 2's turn.
        _, body = await store.submit(transfer(seq=3, amount=100))
        assert body["decision"] == "APPROVE"

    @pytest.mark.asyncio
    async def test_a_duplicate_of_a_failed_compilation_repeats_the_422(self):
        store, compiler = make_store()
        compiler.fail_ids.add("R-1")
        await start_night(store)

        compiler.fail_ids.add("R-2")
        update = envelope("S-1", 2, "RULES_UPDATE")
        update["rules"] = {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-2", "priority": 10, "enabled": True, "text": "y"}],
        }
        first = await store.submit(copy.deepcopy(update))
        second = await store.submit(copy.deepcopy(update))
        assert first == second == (422, {"error": "COMPILATION_FAILED"})


# ---------------------------------------------------------------------------
# The HTTP layer
# ---------------------------------------------------------------------------


class TestHttpLayer:
    def test_health(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            response = client.get("/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}

    def test_malformed_json(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            response = client.post(
                "/decide",
                content=b"not json",
                headers={"content-type": "application/json"},
            )
            assert response.status_code == 400
            assert response.json() == {"error": "MALFORMED_JSON"}

    def test_json_array_is_malformed(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            response = client.post("/decide", json=[1, 2, 3])
            assert response.status_code == 400
            assert response.json() == {"error": "MALFORMED_JSON"}

    def test_unknown_type_is_not_a_422(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            response = client.post(
                "/decide",
                json={"session_id": "S-1", "seq": 1, "type": "NOPE", "ts": BASE_TS, "received_at": BASE_TS},
            )
            assert response.status_code == 400
            assert response.json() == {"error": "UNKNOWN_TYPE"}

    def test_extra_fields_are_ignored(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            event = session_start()
            event["something_new"] = {"a": 1}
            response = client.post("/decide", json=event)
            assert response.status_code == 200
            assert response.json()["decision"] == "ACK"
