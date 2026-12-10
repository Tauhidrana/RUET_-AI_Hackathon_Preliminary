"""Shared test helpers for Night Watch.

The compiler is stubbed in the tests: the tests exercise the engine, the
features and the sequencer, not the LLM. A stub compiler maps a rule id to a
compiled rule, so a test can say exactly which rule is in force.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.compiler import CompilationError, RuleCompiler  # noqa: E402
from app.session import SessionStore  # noqa: E402

BASE_TS = "2026-12-10T23:00:00+06:00"


class StubCompiler(RuleCompiler):
    """A compiler that returns pre-defined compiled rules.

    ``rules`` maps a rule id to the compiled rule (without its id, which is
    filled in from the rule). Unknown ids raise CompilationError, which is
    what a failing LLM call would do.
    """

    def __init__(self, rules: dict[str, dict[str, Any]] | None = None) -> None:
        super().__init__()
        self.rules = rules or {}
        self.fail_ids: set[str] = set()
        self.calls: list[str] = []

    async def compile_rule(self, rule_id: str, text: str) -> dict[str, Any]:
        self.calls.append(rule_id)
        if rule_id in self.fail_ids:
            raise CompilationError(f"stub failure for {rule_id}")
        compiled = self.rules.get(rule_id)
        if compiled is None:
            raise CompilationError(f"no stub rule for {rule_id}")
        result = {
            "id": rule_id,
            "when": compiled["when"],
            "then": compiled["then"],
            "stop": compiled.get("stop", False),
        }
        self._cache[self._cache_key(text)] = result
        return result


def make_store(rules: dict[str, dict[str, Any]] | None = None) -> tuple[SessionStore, StubCompiler]:
    compiler = StubCompiler(rules)
    return SessionStore(compiler), compiler


def customer(cid: str = "C-1", **overrides: Any) -> dict[str, Any]:
    base = {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Rajshahi",
    }
    base.update(overrides)
    return base


def envelope(session_id: str, seq: int, event_type: str, ts: str = BASE_TS) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": event_type,
        "ts": ts,
        "received_at": ts,
    }


def session_start(
    session_id: str = "S-1",
    seq: int = 1,
    accounts: list[dict[str, Any]] | None = None,
    ruleset: dict[str, Any] | None = None,
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 1500,
    ts: str = BASE_TS,
) -> dict[str, Any]:
    event = envelope(session_id, seq, "SESSION_START", ts)
    event["config"] = {
        "night_start": ts,
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": hold_capacity_per_hour,
        "gap_timeout_ms": gap_timeout_ms,
        "accounts": accounts if accounts is not None else [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}],
        "rules": ruleset
        if ruleset is not None
        else {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
    }
    return event


def transfer(
    session_id: str = "S-1",
    seq: int = 2,
    amount: int = 1000,
    account_id: str = "A-1",
    rail: str = "NPSB",
    ts: str = BASE_TS,
    counterparty: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    event = envelope(session_id, seq, "TRANSFER", ts)
    event.update(
        {
            "customer": customer(),
            "account_id": account_id,
            "amount": amount,
            "rail": rail,
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": counterparty
            if counterparty is not None
            else {"account_id": "X-1", "bank": "Eastern Bank", "name": "Payee", "first_seen": None},
        }
    )
    event.update(extra)
    return event


def login(
    session_id: str = "S-1",
    seq: int = 2,
    success: bool = False,
    ts: str = BASE_TS,
    device_id: str = "D-1",
    cid: str = "C-1",
) -> dict[str, Any]:
    event = envelope(session_id, seq, "LOGIN", ts)
    event.update(
        {
            "customer": customer(cid),
            "device_id": device_id,
            "geo": "Dhaka",
            "success": success,
        }
    )
    return event


def sim_swap(session_id: str = "S-1", seq: int = 2, ts: str = BASE_TS, cid: str = "C-1") -> dict[str, Any]:
    event = envelope(session_id, seq, "SIM_SWAP", ts)
    event["customer"] = customer(cid)
    return event


@pytest.fixture
def store():
    """A store with a stub compiler; the test sets ``store.compiler.rules``."""
    session_store, compiler = make_store()
    yield session_store, compiler
