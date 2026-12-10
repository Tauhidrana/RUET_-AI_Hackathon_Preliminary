"""Hidden-grader simulation for Night Watch.

Acts as an independent grader: the expected values in this file are derived
from the two companion documents

    docs/Night_Watch_Problem_Statement.pdf
    docs/Night_Watch_Rule_Language.pdf

and NOT from the output of the implementation. Every scenario builds a small
synthetic night (a fresh session_id) and asserts the exact HTTP status,
decision, reason_codes, matched_rules, actions, balance_after and facts.

Run it against a LOCAL server:

    uvicorn app.main:app --host 127.0.0.1 --port 8099 --workers 1 &
    python tests/hidden_sim.py --base http://127.0.0.1:8099

It prints a PASS/FAIL table by category and, for every failure, the exact
request, the expected answer and the actual answer.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx

# --- Document-derived constants ------------------------------------------------

# Problem Statement 6.2: gap timeout is 1500 ms in every night.
GAP_TIMEOUT_MS = 1500
# Problem Statement 6.2: a late copy of a dropped event arrives at least 4 s
# after its slot was given up.
LATE_COPY_DELAY_S = 4.5
# Problem Statement 6.2: stagger inside an out-of-order wave is at most 100 ms.
WAVE_STAGGER_S = 0.03
# Problem Statement 6.2: rush hour size is up to about 30 requests.
RUSH_SIZE = 30

# Rule Language 1.4: the ten operators.
OPERATORS = [
    "eq", "neq", "gt", "gte", "lt", "lte",
    "in", "not_in", "contains_any", "is_missing",
]

# Rule Language 2: every feature of the keyword table.
FEATURES = [
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
    "f.card_count_10m", "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m",
    "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m",
    "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
    "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m",
    "f.failed_logins_45m", "f.failed_logins_60m", "f.last_memo",
    "f.last_out_memo", "f.last_reset_method", "f.mins_since_device_change",
    "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
    "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device",
    "f.out_cnt_60m", "f.out_count_10m", "f.out_count_15m", "f.out_count_20m",
    "f.out_count_25m", "f.out_count_30m", "f.out_new_sum_90m",
    "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_30m_inc", "f.out_sum_60m",
    "f.out_sum_90m", "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m",
    "f.small_card_10m", "f.tr_max_60m",
]

# Rule Language 2: the built-in facts.
BUILTINS = [
    "account.balance", "txn.hour", "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
    "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
]

NIGHT_START = "2026-12-10T20:00:00+06:00"
NIGHT_END = "2026-12-11T04:00:00+06:00"

CUSTOMER = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 400,
    "last_active_days": 3,
    "avg_monthly_out": 20000,
    "home_geo": "Dhaka",
}

# Problem Statement 8.3: the system codes the pipeline sets by itself.
SYSTEM_CODES = {
    "ACCOUNT_FROZEN", "INSUFFICIENT_FUNDS", "HOLD_CAPACITY_EXCEEDED",
}
# Rule Language 2: the reasons a rule may carry.
RULE_REASONS = {
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
}


# --- Result bookkeeping --------------------------------------------------------


@dataclass
class Result:
    category: str
    name: str
    ok: bool
    detail: str = ""
    request: Any = None
    expected: Any = None
    actual: Any = None


@dataclass
class Runner:
    base: str
    results: list[Result] = field(default_factory=list)

    def record(
        self,
        category: str,
        name: str,
        ok: bool,
        detail: str = "",
        request: Any = None,
        expected: Any = None,
        actual: Any = None,
    ) -> bool:
        self.results.append(
            Result(category, name, ok, detail, request, expected, actual)
        )
        return ok

    # -- assertions ----------------------------------------------------------

    def check(
        self,
        category: str,
        name: str,
        request: Any,
        expected: dict[str, Any],
        actual_status: int,
        actual_body: Any,
    ) -> bool:
        """Compare the graded fields of one response with the expected ones."""
        problems: list[str] = []

        if "status" in expected:
            want = expected["status"]
            if actual_status != want:
                problems.append(f"status: expected {want}, got {actual_status}")
        if "error" in expected:
            got_err = actual_body.get("error") if isinstance(actual_body, dict) else None
            if got_err != expected["error"]:
                problems.append(
                    f"error: expected {expected['error']!r}, got {got_err!r}"
                )

        if "status" not in expected or expected["status"] == 200:
            if not isinstance(actual_body, dict):
                problems.append(f"body: expected an object, got {actual_body!r}")
            else:
                for field_name in (
                    "decision", "reason_codes", "matched_rules", "actions",
                    "balance_after",
                ):
                    if field_name not in expected:
                        continue
                    want = expected[field_name]
                    got = actual_body.get(field_name)
                    if want != got:
                        problems.append(
                            f"{field_name}: expected {want!r}, got {got!r}"
                        )
                if "facts" in expected:
                    got_facts = actual_body.get("facts")
                    if not isinstance(got_facts, dict):
                        problems.append(
                            f"facts: expected an object, got {got_facts!r}"
                        )
                    else:
                        want_facts = expected["facts"]
                        for key, want_value in want_facts.items():
                            got_value = got_facts.get(key)
                            if want_value is None and key not in got_facts:
                                problems.append(
                                    f"facts[{key}]: expected {want_value!r}, key absent"
                                )
                            elif want_value != got_value:
                                problems.append(
                                    f"facts[{key}]: expected {want_value!r}, got {got_value!r}"
                                )

        ok = not problems
        self.record(
            category, name, ok,
            detail="; ".join(problems),
            request=request, expected=expected,
            actual={"status": actual_status, "body": actual_body},
        )
        return ok


# --- Night construction --------------------------------------------------------


def ts(offset_minutes: float = 0.0, base: str = NIGHT_START) -> str:
    """A timestamp offset from the night start, in Dhaka time."""
    start = datetime.fromisoformat(base)
    moment = start + timedelta(minutes=offset_minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%S+06:00")


def ruleset(rules: list[dict[str, Any]], version: str = "R-1") -> dict[str, Any]:
    """A complete ruleset: version, default and the rules."""
    return {
        "version": version,
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": rules,
    }


def rule(
    rule_id: str,
    text: str,
    priority: int = 10,
    enabled: bool = True,
) -> dict[str, Any]:
    return {"id": rule_id, "priority": priority, "enabled": enabled, "text": text}


def session_start(
    session_id: str,
    accounts: list[dict[str, Any]],
    rules: dict[str, Any],
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = GAP_TIMEOUT_MS,
    seq: int = 1,
    ts_value: str = NIGHT_START,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_START",
        "ts": ts_value,
        "received_at": ts_value,
        "config": {
            "night_start": NIGHT_START,
            "night_end": NIGHT_END,
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts,
            "rules": rules,
        },
    }


def account(account_id: str = "A-1", customer_id: str = "C-1", balance: int = 100000) -> dict[str, Any]:
    return {"account_id": account_id, "customer_id": customer_id, "balance": balance}


def envelope(
    session_id: str,
    seq: int,
    event_type: str,
    ts_value: str,
    **fields: Any,
) -> dict[str, Any]:
    event = {
        "session_id": session_id,
        "seq": seq,
        "type": event_type,
        "ts": ts_value,
        "received_at": ts_value,
    }
    event.update(fields)
    return event


# --- Event builders ------------------------------------------------------------


def transfer(
    session_id: str,
    seq: int,
    ts_value: str,
    amount: int = 1000,
    account_id: str = "A-1",
    customer: dict[str, Any] | None = None,
    rail: str = "NPSB",
    device_id: str = "D-1",
    geo: str = "Dhaka",
    counterparty_account: str = "X-1",
    first_seen: str | None = None,
    memo: str | None = None,
) -> dict[str, Any]:
    event = envelope(
        session_id, seq, "TRANSFER", ts_value,
        customer=customer or CUSTOMER,
        account_id=account_id,
        amount=amount,
        rail=rail,
        device_id=device_id,
        geo=geo,
        counterparty={
            "account_id": counterparty_account,
            "bank": "Other Bank",
            "name": "Payee",
            "first_seen": first_seen,
        },
    )
    if memo is not None:
        event["memo"] = memo
    return event


def mfs_cashout(
    session_id: str,
    seq: int,
    ts_value: str,
    amount: int = 1000,
    account_id: str = "A-1",
    customer: dict[str, Any] | None = None,
    agent_id: str = "AG-1",
    geo: str = "Dhaka",
    memo: str | None = None,
) -> dict[str, Any]:
    event = envelope(
        session_id, seq, "MFS_CASHOUT", ts_value,
        customer=customer or CUSTOMER,
        account_id=account_id,
        amount=amount,
        agent_id=agent_id,
        geo=geo,
    )
    if memo is not None:
        event["memo"] = memo
    return event


def card_txn(
    session_id: str,
    seq: int,
    ts_value: str,
    amount: int = 1000,
    account_id: str = "A-1",
    customer: dict[str, Any] | None = None,
    card_id: str = "CARD-1",
    merchant_id: str = "M-1",
    category: str = "GROCERY",
    country: str = "BD",
    entry_mode: str = "POS",
) -> dict[str, Any]:
    return envelope(
        session_id, seq, "CARD_TXN", ts_value,
        customer=customer or CUSTOMER,
        account_id=account_id,
        amount=amount,
        card_id=card_id,
        merchant={"id": merchant_id, "category": category, "country": country},
        entry_mode=entry_mode,
    )


def bill_pay(
    session_id: str,
    seq: int,
    ts_value: str,
    amount: int = 1000,
    account_id: str = "A-1",
    customer: dict[str, Any] | None = None,
    biller_category: str = "ELECTRICITY",
) -> dict[str, Any]:
    return envelope(
        session_id, seq, "BILL_PAY", ts_value,
        customer=customer or CUSTOMER,
        account_id=account_id,
        amount=amount,
        biller_category=biller_category,
    )


def login(
    session_id: str,
    seq: int,
    ts_value: str,
    success: bool = True,
    device_id: str = "D-1",
    geo: str = "Dhaka",
    customer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return envelope(
        session_id, seq, "LOGIN", ts_value,
        customer=customer or CUSTOMER,
        device_id=device_id,
        geo=geo,
        success=success,
    )


def sim_swap(
    session_id: str, seq: int, ts_value: str,
    customer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return envelope(session_id, seq, "SIM_SWAP", ts_value,
                    customer=customer or CUSTOMER)


def device_change(
    session_id: str, seq: int, ts_value: str,
    old_device_id: str = "D-1", new_device_id: str = "D-2",
    customer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return envelope(session_id, seq, "DEVICE_CHANGE", ts_value,
                    customer=customer or CUSTOMER,
                    old_device_id=old_device_id, new_device_id=new_device_id)


def password_reset(
    session_id: str, seq: int, ts_value: str,
    method: str = "SMS_OTP", device_id: str = "D-1",
    customer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return envelope(session_id, seq, "PASSWORD_RESET", ts_value,
                    customer=customer or CUSTOMER,
                    device_id=device_id, method=method)


def beneficiary_add(
    session_id: str, seq: int, ts_value: str,
    account_id: str = "X-1", customer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return envelope(
        session_id, seq, "BENEFICIARY_ADD", ts_value,
        customer=customer or CUSTOMER,
        beneficiary={"account_id": account_id, "bank": "Other Bank", "name": "Payee"},
    )


def salary_credit(
    session_id: str, seq: int, ts_value: str, amount: int = 1000,
    account_id: str = "A-1", customer: dict[str, Any] | None = None,
    source: str = "ACME LTD",
) -> dict[str, Any]:
    return envelope(session_id, seq, "SALARY_CREDIT", ts_value,
                    customer=customer or CUSTOMER,
                    account_id=account_id, amount=amount, source=source)


def analyst_verdict(
    session_id: str, seq: int, ts_value: str,
    ref_seq: int, verdict: str,
) -> dict[str, Any]:
    return envelope(session_id, seq, "ANALYST_VERDICT", ts_value,
                    ref_seq=ref_seq, verdict=verdict)


def rules_update(
    session_id: str, seq: int, ts_value: str, rules: dict[str, Any],
) -> dict[str, Any]:
    return envelope(session_id, seq, "RULES_UPDATE", ts_value, rules=rules)


def session_end(session_id: str, seq: int, ts_value: str) -> dict[str, Any]:
    return envelope(session_id, seq, "SESSION_END", ts_value)


def new_session(prefix: str = "HS") -> str:
    """A fresh session id, so every scenario gets its own isolated night."""
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


# --- The client ----------------------------------------------------------------


class Client:
    """Thin HTTP client for one local server."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base, timeout=20.0,
            headers={"user-agent": "NightWatch-HiddenSim/1.0"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def health(self) -> tuple[int, Any]:
        r = await self._client.get("/health")
        return r.status_code, _safe_json(r)

    async def raw(self, body: bytes, content_type: str = "application/json") -> tuple[int, Any]:
        r = await self._client.post(
            "/decide", content=body,
            headers={"content-type": content_type},
        )
        return r.status_code, _safe_json(r)

    async def post(self, event: dict[str, Any]) -> tuple[int, Any]:
        return await self.raw(json.dumps(event).encode("utf-8"))

    async def start_night(
        self,
        session_id: str,
        accounts: list[dict[str, Any]] | None = None,
        rules: dict[str, Any] | None = None,
        hold_capacity_per_hour: int = 5,
        gap_timeout_ms: int = GAP_TIMEOUT_MS,
    ) -> tuple[int, Any]:
        """Send SESSION_START alone and wait for its ACK (Problem Statement 6)."""
        event = session_start(
            session_id,
            accounts or [account()],
            rules or ruleset([]),
            hold_capacity_per_hour=hold_capacity_per_hour,
            gap_timeout_ms=gap_timeout_ms,
        )
        return await self.post(event)


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except Exception:
        return response.text


# --- Reporting -----------------------------------------------------------------


def report(runner: Runner) -> int:
    """Print the PASS/FAIL table by category, then the failure details."""
    categories: list[str] = []
    for result in runner.results:
        if result.category not in categories:
            categories.append(result.category)

    width = 62
    print("=" * (width + 8))
    print("HIDDEN GRADER SIMULATION - PASS/FAIL BY CATEGORY")
    print("=" * (width + 8))
    print(f"{'CATEGORY':<28} {'PASS':>6} {'FAIL':>6} {'TOTAL':>6}   RESULT")
    print("-" * (width + 8))

    total_pass = total_fail = 0
    for category in categories:
        rows = [r for r in runner.results if r.category == category]
        passed = sum(1 for r in rows if r.ok)
        failed = len(rows) - passed
        total_pass += passed
        total_fail += failed
        verdict = "PASS" if failed == 0 else "FAIL"
        print(f"{category:<28} {passed:>6} {failed:>6} {len(rows):>6}   {verdict}")

    print("-" * (width + 8))
    print(f"{'TOTAL':<28} {total_pass:>6} {total_fail:>6} "
          f"{total_pass + total_fail:>6}   "
          f"{'PASS' if total_fail == 0 else 'FAIL'}")
    print("=" * (width + 8))

    failures = [r for r in runner.results if not r.ok]
    if failures:
        print()
        print("=" * (width + 8))
        print(f"FAILURE DETAILS ({len(failures)} failing scenario(s))")
        print("=" * (width + 8))
        for result in failures:
            print()
            print(f"[{result.category}] {result.name}")
            print("-" * 70)
            print("REQUEST:")
            print(_dump(result.request))
            print("EXPECTED:")
            print(_dump(result.expected))
            print("ACTUAL:")
            print(_dump(result.actual))
            if result.detail:
                print("DIFFERENCES:")
                for line in result.detail.split("; "):
                    print(f"  - {line}")
    return total_fail


def _dump(value: Any) -> str:
    if value is None:
        return "  (none)"
    try:
        text = json.dumps(value, indent=2, ensure_ascii=False, sort_keys=False)
    except (TypeError, ValueError):
        text = repr(value)
    return "\n".join("  " + line for line in text.splitlines())


# --- The entry point -----------------------------------------------------------


async def run_all(base: str) -> int:
    """Run every category of scenarios against the local server."""
    # The scenario modules import from this module, so make it importable.
    import os
    import sys

    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)

    from _hidden_compiler import run_compiler_scenarios
    from _hidden_features import run_feature_scenarios
    from _hidden_mechanics import (
        run_concurrency_scenarios,
        run_consequence_scenarios,
        run_idempotency_scenarios,
        run_isolation_scenarios,
        run_ledger_scenarios,
        run_out_of_order_scenarios,
        run_validation_scenarios,
    )
    from _hidden_rules import run_rule_scenarios

    runner = Runner(base=base)
    client = Client(base)

    try:
        status, body = await client.health()
        if status != 200:
            print(f"the server at {base} answered {status} on /health: {body}")
            print("start it with: uvicorn app.main:app --host 127.0.0.1 "
                  "--port 8099 --workers 1")
            return 2

        print(f"Running the hidden-grader simulation against {base}")
        print()

        await run_feature_scenarios(runner, client)
        await run_rule_scenarios(runner, client)
        await run_concurrency_scenarios(runner, client)
        await run_out_of_order_scenarios(runner, client)
        await run_consequence_scenarios(runner, client)
        await run_ledger_scenarios(runner, client)
        await run_idempotency_scenarios(runner, client)
        await run_validation_scenarios(runner, client)
        await run_isolation_scenarios(runner, client)
        await run_compiler_scenarios(runner, client)
    finally:
        await client.aclose()

    return report(runner)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Hidden-grader simulation for Night Watch."
    )
    parser.add_argument(
        "--base",
        default="http://127.0.0.1:8099",
        help="the base URL of the LOCAL server under test",
    )
    args = parser.parse_args()
    return asyncio.run(run_all(args.base))


if __name__ == "__main__":
    raise SystemExit(main())