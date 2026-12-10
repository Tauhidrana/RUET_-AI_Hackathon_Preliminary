"""Six new desk-style rule texts, and the expected compiled JSON for each.

The phrasings deliberately differ from the two P-03 examples in the Rule
Language PDF, and exercise every convention of "How the desk speaks":

  R-TEST-01  "is one of" / "is none of"          -> in / not_in
  R-TEST-02  "it is not the case that ..."       -> not
  R-TEST-03  "the number 1" vs true              -> eq with a number vs a boolean
  R-TEST-04  quoted Bangla memo, contains_any
  R-TEST-05  f.out_sum_30m_inc vs f.out_sum_30m  -> current event counts or not
  R-TEST-06  "is missing or null"                -> is_missing

The expected JSON below is hand-derived from the Keyword Table PDF, not from
the LLM. The compiler's output is compared against it.
"""

from __future__ import annotations

# --- Rule texts ----------------------------------------------------------------

RULE_TEXTS: dict[str, str] = {
    "R-TEST-01": (
        "Hold it for the analysts as mule activity when the transfer rail is "
        "one of these: \"NPSB\", \"BEFTN\", and the customer's segment is none "
        "of these: \"STUDENT\", \"ELDERLY\", and the amount is more than 20000 "
        "Taka. And keep checking the rest."
    ),
    "R-TEST-02": (
        "Decline it as a social engineering scam when it is not the case that "
        "the payee is a new payee and the amount is less than 5000 Taka. "
        "Freeze the account and don't check any further rules."
    ),
    "R-TEST-03": (
        "Hold it for the analysts as mule activity when the payee is new and "
        "the number of outgoing payments (transfers, MFS cash-outs, card "
        "payments or bill payments) from the same account in the 30 minutes "
        "before this one is the number 1. And keep checking the rest."
    ),
    "R-TEST-04": (
        "Approve it with no fraud reason when the memo of the transfer "
        "contains any of these, ignoring case: \"পেমেন্ট\", \"emergency\"."
    ),
    "R-TEST-05": (
        "Hold it for the analysts as mule activity when the sum of the "
        "amounts of the earlier transfers, MFS cash-outs, card payments or "
        "bill payments of the same account in the 30 minutes before this "
        "event, where the current event also counts if it qualifies, is more "
        "than 30000 Taka. And keep checking the rest."
    ),
    "R-TEST-06": (
        "Decline it as card testing when the merchant's country is missing or "
        "null. And keep checking the rest."
    ),
}

# --- Expected compiled JSON (derived by hand from the Keyword Table PDF) ------

EXPECTED: dict[str, dict] = {
    "R-TEST-01": {
        "id": "R-TEST-01",
        "when": {
            "all": [
                {"fact": "event.rail", "op": "in", "value": ["NPSB", "BEFTN"]},
                {
                    "fact": "event.customer.segment",
                    "op": "not_in",
                    "value": ["STUDENT", "ELDERLY"],
                },
                {"fact": "event.amount", "op": "gt", "value": 20000},
            ]
        },
        "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": False,
    },
    "R-TEST-02": {
        "id": "R-TEST-02",
        "when": {
            "not": {
                "all": [
                    {"fact": "counterparty.is_new", "op": "eq", "value": True},
                    {"fact": "event.amount", "op": "lt", "value": 5000},
                ]
            }
        },
        "then": {
            "decision": "DECLINE",
            "reason": "SOCIAL_ENGINEERING_SCAM",
            "freeze": True,
        },
        "stop": True,
    },
    "R-TEST-03": {
        "id": "R-TEST-03",
        "when": {
            "all": [
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {"fact": "f.out_cnt_60m", "op": "eq", "value": 1},
            ]
        },
        "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": False,
    },
    "R-TEST-04": {
        "id": "R-TEST-04",
        "when": {
            "fact": "event.memo",
            "op": "contains_any",
            "value": ["পেমেন্ট", "emergency"],
        },
        "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
        "stop": False,
    },
    "R-TEST-05": {
        "id": "R-TEST-05",
        "when": {
            "fact": "f.out_sum_30m_inc",
            "op": "gt",
            "value": 30000,
        },
        "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": False,
    },
    "R-TEST-06": {
        "id": "R-TEST-06",
        "when": {
            "fact": "event.merchant.country",
            "op": "is_missing",
            "value": None,
        },
        "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False},
        "stop": False,
    },
}
