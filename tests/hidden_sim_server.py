"""A test-only server whose compiler is driven by a fixed table.

The hidden-grader simulation has to check the parts of the service that the
documents define exactly: the sequencer, the ledger, the features, the rule
evaluator and the HTTP contract. Those do not need a working LLM.

When the runtime LLM cannot be reached, the service's own compiler answers
422 COMPILATION_FAILED for every ruleset, which would hide every one of those
checks behind a single failure. So this module starts the SAME application but
replaces the compiler with one that returns the compiled rules written out by
hand from the Keyword Table (Rule Language Section 2).

It is a test harness only. It never touches app/ and is not imported by the
service.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _leaf(fact: str, op: str, value: Any) -> dict[str, Any]:
    return {"fact": fact, "op": op, "value": value}


def _compiled(
    rule_id: str,
    when: dict[str, Any],
    decision: str,
    reason: str,
    freeze: bool = False,
    stop: bool = False,
) -> dict[str, Any]:
    return {
        "id": rule_id,
        "when": when,
        "then": {"decision": decision, "reason": reason, "freeze": freeze},
        "stop": stop,
    }


# The compiled form of the rule texts the simulation uses, written by hand
# from the Keyword Table. The text of each rule is the key, so the stub
# answers exactly the rules the simulation sends.
#
# Every entry is derived from Rule Language Section 2:
#   f.out_count_10m  number of earlier outgoing payments of the same account
#                    in the 10 minutes before this event
#   f.out_sum_30m    sum of their amounts
#   f.out_sum_30m_inc  the same, and the current event also counts
#   f.card_count_10m number of earlier card payments of the same card
#   f.card_max_120m  largest earlier card amount, the current event counts
#   f.bills_20m      number of earlier bill payments
#   f.card_cnt_5m    number of earlier card payments in 5 minutes
#   f.failed_logins_45m  number of earlier failed logins of the customer
#   f.agents_90m     number of different agents of earlier cash-outs
#   f.senders_to_cp_60m  different senders to the same payee
#   f.senders_15m    different senders to the same payee, current counts
#   f.cp_senders_30m different senders to the same payee, current counts
#   f.payers_60m     different senders to the same payee, current does not
#   f.cashouts_10m   number of earlier cash-outs of the account
#   f.cash_max_45m   largest earlier cash-out amount
#   f.card_max_30m   largest earlier card amount, current does not count
#   f.tr_max_60m     largest earlier transfer amount
#   f.last_memo      memo of the latest earlier transfer
#   f.last_out_memo  memo of the latest earlier transfer or cash-out
#   f.last_reset_method  method of the latest earlier reset
#   f.new_device     new_device_id of the latest earlier device change
#   f.small_card_10m earlier card payments of at most 100
#   f.dev_big_60m    earlier transfers or cash-outs of at least 10000
#   f.dev_people_60m different customers on the same device
#   f.devices_60m    different devices of the same customer
#   f.cust_amt_60m   sum of the earlier amounts of the same customer
#   f.failed_25m     earlier failed logins of the customer
#   f.failed_logins_{20,30,60}m  the same over other windows
#   f.mins_since_*   whole minutes since the latest earlier event

# The feature-reading rules used by the simulation: a rule per feature that
# holds when the feature is 0, so the feature's value is echoed in facts.
# The set is built from the feature names themselves.
_FEATURE_RULE_TEMPLATE = (
    "Approve it with no fraud reason when the number that the feature {f} "
    "reads is the number 0, and keep checking the rest."
)


def _feature_rule_compiled(rule_id: str, feature: str) -> dict[str, Any]:
    """A rule that reads one feature, so the response echoes its value."""
    return _compiled(
        rule_id,
        _leaf(feature, "eq", 0),
        "APPROVE", "NONE", freeze=False, stop=False,
    )


def _build_stub_table() -> dict[str, dict[str, Any]]:
    """The rule texts the simulation sends -> their compiled form."""
    table: dict[str, dict[str, Any]] = {}

    # The feature-reading rules. The simulation names the feature in the text.
    from hidden_sim_rule_table import FEATURE_TEXTS  # noqa: E402

    for feature, text in FEATURE_TEXTS.items():
        table[text] = _feature_rule_compiled("R-F-1", feature)

    # The rule-engine scenarios: each text is matched by its compiled form.
    from hidden_sim_rule_table import RULE_TEXTS  # noqa: E402

    table.update(RULE_TEXTS)
    return table


class StubCompiler:
    """A compiler that answers from a fixed table of compiled rules."""

    def __init__(self) -> None:
        self.table = _build_stub_table()

    async def compile_rule(self, rule_id: str, text: str) -> dict[str, Any]:
        from app.compiler import CompilationError

        compiled = self.table.get(text)
        if compiled is None:
            raise CompilationError(
                f"the stub compiler has no compiled form for {rule_id!r}"
            )
        # The rule id in the answer is the one the ruleset asked for.
        out = json.loads(json.dumps(compiled))
        out["id"] = rule_id
        return out

    async def compile_ruleset(self, ruleset: dict[str, Any]) -> list[dict[str, Any]]:
        from app.compiler import CompilationError

        rules = ruleset.get("rules") or []
        compiled: list[dict[str, Any]] = []
        for rule in rules:
            if not rule.get("enabled", True):
                continue
            try:
                compiled.append(
                    await self.compile_rule(rule.get("id", ""), rule.get("text", ""))
                )
            except CompilationError as exc:
                raise CompilationError(str(exc)) from exc
        return compiled


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Start Night Watch with the stub compiler (test only)."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8098)
    args = parser.parse_args()

    import uvicorn

    from app import main as app_main
    from app.session import SessionStore

    stub = StubCompiler()
    app_main.STORE = SessionStore(stub)

    uvicorn.run(app_main.app, host=args.host, port=args.port, workers=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
