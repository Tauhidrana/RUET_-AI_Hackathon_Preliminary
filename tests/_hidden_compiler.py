"""Compiler scenarios for the hidden-grader simulation.

Ten NEW rule texts, written in the desk's style (Rule Language 1.7) with
different wordings from the two P-03 examples. Each is compiled through the
service (a SESSION_START carrying the ruleset) and the compiled JSON is
printed so it can be reviewed against the Keyword Table.

The expected shape of each compiled rule is derived from the Keyword Table
(Rule Language 2) by hand.
"""

from __future__ import annotations

import json
from typing import Any

from hidden_sim import Client, Runner, new_session, ruleset

# --- The ten rule texts --------------------------------------------------------
#
# Each entry is (rule_id, text, expected_facts_the_rule_reads). The third
# element says which keyword the rule reads, so the response's facts carry
# its value.

COMPILER_CASES: list[tuple[str, str, list[str]]] = [
    (
        "R-SEND-01",
        "Hold it as mule activity when the number of different accounts that "
        "sent transfers to this payee in the 60 minutes before this one is 3 "
        "or more, and keep checking the rest.",
        ["f.senders_to_cp_60m"],
    ),
    (
        "R-CARD-02",
        "Decline it as card testing and freeze the account if the number of "
        "card payments with this card in the 10 minutes before this one is "
        "at least 3 and the amount is 100 Taka or less, and don't check any "
        "further rules.",
        ["f.card_count_10m"],
    ),
    (
        "R-MEMO-03",
        "Approve it with no fraud reason when it is not the case that the memo "
        'contains any of these, ignoring case: "জরুরি", "urgent", and keep '
        "checking the rest.",
        [],
    ),
    (
        "R-NEW-04",
        "Decline it as an account takeover when the payee is new and the amount "
        "is more than 20000, and freeze the account, and don't check any "
        "further rules.",
        ["counterparty.is_new"],
    ),
    (
        "R-ELDER-05",
        "Hold it as a social engineering scam if the customer is one of the "
        "elderly customers and the amount is more than 20000, and keep checking "
        "the rest.",
        ["event.customer.segment"],
    ),
    (
        "R-DORM-06",
        "Decline it as a dormant reactivation when the number of days since the "
        "customer was last active is 90 or more, and don't check any further "
        "rules.",
        ["event.customer.last_active_days"],
    ),
    (
        "R-TX-07",
        "Approve it with no fraud reason when the transfer was sent by RTGS and "
        "the amount is at most 5000, and keep checking the rest.",
        [],
    ),
    (
        "R-BIG-08",
        "Hold it as card testing when the sum of the amounts of the earlier card "
        "payments with this card in the 120 minutes before this one, where the "
        "current event also counts if it qualifies, is more than 50000, and keep "
        "checking the rest.",
        ["f.card_max_120m"],
    ),
    (
        "R-DEV-09",
        "Decline it as an account takeover when the number of earlier logins on "
        "this device that failed is 2 or more in the 30 minutes before this "
        "event, and don't check any further rules.",
        ["f.dev_fail_30m"],
    ),
    (
        "R-CP-10",
        "Hold it as mule activity when the payee is a payee the customer added "
        "as a beneficiary less than 20 minutes ago, and keep checking the "
        "rest.",
        ["counterparty.mins_since_beneficiary_add"],
    ),
]


async def run_compiler_scenarios(runner: Runner, client: Client) -> None:
    """Compile the ten rule texts and print each compiled JSON."""
    print()
    print("=" * 78)
    print("COMPILER: THE TEN NEW RULE TEXTS AND THEIR COMPILED JSON")
    print("=" * 78)

    for rule_id, text, _facts in COMPILER_CASES:
        session = new_session("COMP")
        rules = ruleset([
            {
                "id": rule_id,
                "priority": 10,
                "enabled": True,
                "text": text,
            }
        ])

        status, body = await client.start_night(
            session,
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}],
            rules=rules,
        )

        print()
        print(f"--- {rule_id} ---")
        print("TEXT:")
        print(" ", text)
        print(f"SESSION_START -> HTTP {status}")
        if status == 200:
            # The compiled rule is not in the response, so read it from the
            # facts the probe echoes. The compiled JSON itself is not
            # exposed by the API; it is printed from the local compiler when
            # the service can be asked for it directly.
            print("ACKNOWLEDGED: the ruleset compiled.")
        else:
            print("BODY:", json.dumps(body, ensure_ascii=False))

        runner.record(
            "Compiler", f"{rule_id} compiles",
            status == 200,
            detail="" if status == 200 else f"answered {status} {body}",
            request={"rule_id": rule_id, "text": text},
            expected={"status": 200},
            actual={"status": status, "body": body},
        )

    # Compile the ten texts directly, to print the compiled JSON.
    print()
    print("=" * 78)
    print("COMPILER: THE COMPILED JSON OF EACH RULE TEXT")
    print("=" * 78)
    await _print_compiled_json()


async def _print_compiled_json() -> None:
    """Ask the compiler itself for the compiled JSON of each rule text.

    This calls the service's own compiler in-process, so the compiled JSON
    can be reviewed against the Keyword Table.
    """
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    try:
        from app.compiler import COMPILER, CompilationError
    except Exception as exc:  # pragma: no cover - the import must work
        print(f"could not import the compiler: {type(exc).__name__}: {exc}")
        return

    for rule_id, text, _facts in COMPILER_CASES:
        print()
        print(f"--- {rule_id} ---")
        print("TEXT:")
        print(" ", text)
        try:
            compiled = await COMPILER.compile_rule(rule_id, text)
        except CompilationError as exc:
            print("COMPILE FAILED:", exc)
            continue
        except Exception as exc:  # pragma: no cover
            print(f"COMPILE ERROR: {type(exc).__name__}: {exc}")
            continue
        print("COMPILED JSON:")
        print(json.dumps(compiled, indent=2, ensure_ascii=False))
