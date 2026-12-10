"""Keyword table of Night Watch (Rule Language Section 2).

Generated from ``docs/Night_Watch_Rule_Language.pdf``. Every keyword a rule may
read is listed here, together with the plain meaning the desk uses for it. The
table is used for three things:

1. the compiler's system prompt (the desk's phrasing conventions),
2. validation of a compiled rule (unknown keywords are rejected),
3. the set of facts a response must echo.

The PDF is the source of truth: this file must not drift from it.
"""

from __future__ import annotations

# --- Event types (Rule Language Section 2, "Event types") --------------------

EVENT_TYPES = [
    "LOGIN",
    "DEVICE_CHANGE",
    "SIM_SWAP",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
    "ANALYST_VERDICT",
    "RULES_UPDATE",
    "SESSION_END",
    "SESSION_START",
]

EVENT_TYPE_PLAIN_NAMES = {
    "LOGIN": "login",
    "DEVICE_CHANGE": "device change",
    "SIM_SWAP": "SIM swap",
    "PASSWORD_RESET": "password reset",
    "BENEFICIARY_ADD": "beneficiary add",
    "TRANSFER": "transfer",
    "MFS_CASHOUT": "MFS cash-out",
    "CARD_TXN": "card payment",
    "BILL_PAY": "bill payment",
    "SALARY_CREDIT": "salary credit",
    "REMITTANCE_IN": "incoming remittance",
    "ANALYST_VERDICT": "analyst verdict",
    "RULES_UPDATE": "rules update",
    "SESSION_END": "session end",
    "SESSION_START": "session start",
}

# --- Event fields (Rule Language Section 2, "Event fields") --------------------

EVENT_FIELD_KEYWORDS = [
    "event.type",
    "event.amount",
    "event.account_id",
    "event.customer.id",
    "event.customer.segment",
    "event.customer.age_band",
    "event.customer.account_age_days",
    "event.customer.last_active_days",
    "event.customer.avg_monthly_out",
    "event.customer.home_geo",
    "event.geo",
    "event.device_id",
    "event.rail",
    "event.memo",
    "event.counterparty.account_id",
    "event.counterparty.bank",
    "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id",
    "event.card_id",
    "event.merchant.id",
    "event.merchant.category",
    "event.merchant.country",
    "event.entry_mode",
    "event.biller_category",
    "event.source",
    "event.source_country",
    "event.success",
    "event.old_device_id",
    "event.new_device_id",
    "event.method",
    "event.beneficiary.account_id",
    "event.beneficiary.bank",
    "event.beneficiary.name",
    "event.ref_seq",
    "event.verdict",
]

# --- Built-in facts (Rule Language Section 2, "Built-in facts") ---------------

BUILTIN_KEYWORDS = [
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
]

# --- Features (Rule Language Section 2, "Features") ---------------------------

FEATURE_KEYWORDS = [
    "f.agents_90m",
    "f.bills_20m",
    "f.card_30m",
    "f.card_cnt_5m",
    "f.card_count_10m",
    "f.card_max_120m",
    "f.card_max_30m",
    "f.card_txn_15m",
    "f.cash_count_60m",
    "f.cash_max_45m",
    "f.cashouts_10m",
    "f.cp_senders_30m",
    "f.cust_amt_60m",
    "f.dev_big_60m",
    "f.dev_fail_30m",
    "f.dev_people_60m",
    "f.devices_60m",
    "f.failed_25m",
    "f.failed_logins_20m",
    "f.failed_logins_30m",
    "f.failed_logins_45m",
    "f.failed_logins_60m",
    "f.last_memo",
    "f.last_out_memo",
    "f.last_reset_method",
    "f.mins_since_device_change",
    "f.mins_since_fail",
    "f.mins_since_login",
    "f.mins_since_out",
    "f.mins_since_reset",
    "f.mins_since_sim_swap",
    "f.new_device",
    "f.out_cnt_60m",
    "f.out_count_10m",
    "f.out_count_15m",
    "f.out_count_20m",
    "f.out_count_25m",
    "f.out_count_30m",
    "f.out_new_sum_90m",
    "f.out_sum_30m_inc",
    "f.out_sum_15m",
    "f.out_sum_30m",
    "f.out_sum_60m",
    "f.out_sum_90m",
    "f.payers_60m",
    "f.senders_15m",
    "f.senders_to_cp_60m",
    "f.small_card_10m",
    "f.tr_max_60m",
]

# --- Outcomes (Rule Language Section 2, "Outcome words") ----------------------

DECISIONS = ["APPROVE", "HOLD", "DECLINE"]

REASONS = [
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
]

OUTCOME_WORDS = {
    "APPROVE": "approve",
    "HOLD": "hold",
    "DECLINE": "decline",
    "ACCOUNT_TAKEOVER": "account takeover",
    "MULE_ACTIVITY": "mule activity",
    "SOCIAL_ENGINEERING_SCAM": "social engineering scam",
    "CARD_TESTING": "card testing",
    "DORMANT_REACTIVATION": "dormant reactivation",
    "NONE": "no fraud reason",
    "freeze": "freeze the account",
    "stop": "don't check any further rules",
    "continue": "keep checking the rest",
}

# Every keyword a rule may read (built-ins + features); event.* is open-ended.
KNOWN_KEYWORDS = set(BUILTIN_KEYWORDS) | set(FEATURE_KEYWORDS)

# --- Plain-language glossary used by the compiler prompt ----------------------
# Maps the desk's phrasing to the exact keyword. Generated from the keyword
# table above; the PDF wording wins wherever the two differ.

KEYWORD_PLAIN_MEANINGS: dict[str, str] = {
    # built-ins
    "account.balance": "What the customer could still spend from account_id just before this event. Money-out events only.",
    "txn.hour": "The hour a clock in Dhaka showed when the event happened, 0-23. Money-out events only.",
    "txn.geo_is_home": "Whether geo is exactly customer.home_geo. Money-out events that carry a geo; missing on the others.",
    "txn.amount_pct_of_monthly_avg": "floor(amount x 100 / max(1, avg_monthly_out)). Money-out events only.",
    "counterparty.is_new": "Whether this is a transfer to a payee this customer has never paid before: first_seen is null. Transfers only; missing on every other event.",
    "counterparty.first_seen_days": "How many days ago, counted on a calendar in Dhaka, the customer first paid this payee. Missing if first_seen is null. Transfers only.",
    "counterparty.confirmed_fraud": "Whether the bank's analysts have confirmed this payee as a fraudster (a FRAUD verdict on an earlier transfer to it). Transfers only.",
    "counterparty.mins_since_beneficiary_add": "Full minutes that had passed, when this event happened, since this customer last added this payee as a beneficiary (beneficiary.account_id equal to counterparty.account_id). Missing if never. Transfers only.",
    # features
    "f.agents_90m": "Number of different values of event.agent_id among the earlier MFS cash-outs of the same account (account_id) in the 90 minutes before this event (both ends included). The current event also counts if it qualifies. 0 if none.",
    "f.bills_20m": "Number of earlier bill payments of the same account (account_id) in the 20 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.card_30m": "Number of earlier card payments of the same card (card_id) in the 30 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.card_cnt_5m": "Number of earlier card payments of the same card (card_id) in the 5 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.card_count_10m": "Number of earlier card payments of the same card (card_id) in the 10 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.card_max_120m": "Largest event.amount among the earlier card payments of the same card (card_id) in the 120 minutes before this event (both ends included). The current event also counts if it qualifies. Missing if none.",
    "f.card_max_30m": "Largest event.amount among the earlier card payments of the same card (card_id) in the 30 minutes before this event (both ends included). The current event does not count. Missing if none.",
    "f.card_txn_15m": "Number of earlier card payments of the same card (card_id) in the 15 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.cash_count_60m": "Number of earlier MFS cash-outs of the same customer (customer.id) in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.cash_max_45m": "Largest event.amount among the earlier MFS cash-outs of the same account (account_id) in the 45 minutes before this event (both ends included). The current event does not count. Missing if none.",
    "f.cashouts_10m": "Number of earlier MFS cash-outs of the same account (account_id) in the 10 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.cp_senders_30m": "Number of different values of event.account_id among the earlier transfers of the same payee account (counterparty.account_id) in the 30 minutes before this event (both ends included). The current event also counts if it qualifies. 0 if none.",
    "f.cust_amt_60m": "Sum of event.amount over the earlier transfers or logins of the same customer (customer.id) in the 60 minutes before this event (both ends included); events without event.amount are skipped. The current event does not count. 0 if none.",
    "f.dev_big_60m": "Number of earlier transfers or MFS cash-outs of the same device (device_id) whose event.amount is at least 10000, in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.dev_fail_30m": "Number of earlier logins of the same device (device_id) whose event.success equals false, in the 30 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.dev_people_60m": "Number of different values of event.customer.id among the earlier logins or transfers of the same device (device_id) in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.devices_60m": "Number of different values of event.device_id among the earlier logins of the same customer (customer.id) in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.failed_25m": "Number of earlier logins of the same customer (customer.id) whose event.success equals false, in the 25 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.failed_logins_20m": "Number of earlier logins of the same customer (customer.id) whose event.success equals false, in the 20 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.failed_logins_30m": "Number of earlier logins of the same customer (customer.id) whose event.success equals false, in the 30 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.failed_logins_45m": "Number of earlier logins of the same customer (customer.id) whose event.success equals false, in the 45 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.failed_logins_60m": "Number of earlier logins of the same customer (customer.id) whose event.success equals false, in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.last_memo": "The event.memo of the latest earlier event among the transfers of the same account (account_id). Missing if there is none, or if that event has no event.memo.",
    "f.last_out_memo": "The event.memo of the latest earlier event among the transfers or MFS cash-outs of the same account (account_id). Missing if there is none, or if that event has no event.memo.",
    "f.last_reset_method": "The event.method of the latest earlier event among the password resets of the same customer (customer.id). Missing if there is none, or if that event has no event.method.",
    "f.mins_since_device_change": "Whole minutes, rounded down, from the latest earlier device change of the same customer (customer.id) to this event. Missing if there is none.",
    "f.mins_since_fail": "Whole minutes, rounded down, from the latest earlier login of the same customer (customer.id) whose event.success equals false to this event. Missing if there is none.",
    "f.mins_since_login": "Whole minutes, rounded down, from the latest earlier login of the same customer (customer.id) whose event.success equals true to this event. Missing if there is none.",
    "f.mins_since_out": "Whole minutes, rounded down, from the latest earlier transfer, MFS cash-out, card payment or bill payment of the same account (account_id) to this event. Missing if there is none.",
    "f.mins_since_reset": "Whole minutes, rounded down, from the latest earlier password reset of the same customer (customer.id) to this event. Missing if there is none.",
    "f.mins_since_sim_swap": "Whole minutes, rounded down, from the latest earlier SIM swap of the same customer (customer.id) to this event. Missing if there is none.",
    "f.new_device": "The event.new_device_id of the latest earlier device change of the same customer (customer.id). Missing if there is none, or if that event has no event.new_device_id.",
    "f.out_cnt_60m": "Number of earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.out_count_10m": "Number of earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 10 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.out_count_15m": "Number of earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 15 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.out_count_20m": "Number of earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 20 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.out_count_25m": "Number of earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 25 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.out_count_30m": "Number of earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 30 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.out_new_sum_90m": "Sum of event.amount over the earlier transfers of the same account (account_id) whose event.counterparty.first_seen is missing or null, in the 90 minutes before this event (both ends included); events without event.amount are skipped. The current event does not count. 0 if none.",
    "f.out_sum_30m_inc": "Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 30 minutes before this event (both ends included); events without event.amount are skipped. The current event also counts if it qualifies. 0 if none.",
    "f.out_sum_15m": "Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 15 minutes before this event (both ends included); events without event.amount are skipped. The current event does not count. 0 if none.",
    "f.out_sum_30m": "Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 30 minutes before this event (both ends included); events without event.amount are skipped. The current event does not count. 0 if none.",
    "f.out_sum_60m": "Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 60 minutes before this event (both ends included); events without event.amount are skipped. The current event does not count. 0 if none.",
    "f.out_sum_90m": "Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments of the same account (account_id) in the 90 minutes before this event (both ends included); events without event.amount are skipped. The current event does not count. 0 if none.",
    "f.payers_60m": "Number of different values of event.account_id among the earlier transfers of the same payee account (counterparty.account_id) in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.senders_15m": "Number of different values of event.account_id among the earlier transfers of the same payee account (counterparty.account_id) in the 15 minutes before this event (both ends included). The current event also counts if it qualifies. 0 if none.",
    "f.senders_to_cp_60m": "Number of different values of event.account_id among the earlier transfers of the same payee account (counterparty.account_id) in the 60 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.small_card_10m": "Number of earlier card payments of the same card (card_id) whose event.amount is at most 100, in the 10 minutes before this event (both ends included). The current event does not count. 0 if none.",
    "f.tr_max_60m": "Largest event.amount among the earlier transfers of the same account (account_id) in the 60 minutes before this event (both ends included). The current event does not count. Missing if none.",
}

# Event-field keywords that are NOT plain "event.<path>" lookups need their
# plain meaning too, so the compiler can map the desk's phrasing.
EVENT_FIELD_PLAIN_MEANINGS: dict[str, str] = {
    "event.type": "The event type, one of the event types above.",
    "event.amount": "The amount in whole Taka (money events).",
    "event.account_id": "The customer's own account at the bank (money events).",
    "event.customer.id": "The customer.",
    "event.customer.segment": "The customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL.",
    "event.customer.age_band": "The customer's age band: 18-25, 26-35, 36-45, 46-59 or 60+.",
    "event.customer.account_age_days": "Days since the customer's account was opened.",
    "event.customer.last_active_days": "Days since the customer was last active before tonight.",
    "event.customer.avg_monthly_out": "The customer's average monthly outgoing amount in Taka.",
    "event.customer.home_geo": "The customer's usual city or district.",
    "event.geo": "Where this event was made (transfer, MFS cash-out, login).",
    "event.device_id": "The device used (transfer, login, password reset).",
    "event.rail": "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL.",
    "event.memo": "Free text the customer wrote on a transfer or MFS cash-out; may be absent or null.",
    "event.counterparty.account_id": "The payee's account (transfer).",
    "event.counterparty.bank": "The payee's bank (transfer).",
    "event.counterparty.name": "The payee's name (transfer).",
    "event.counterparty.first_seen": "The date this customer first paid this payee, or null if never (transfer).",
    "event.agent_id": "The MFS agent who paid the cash out.",
    "event.card_id": "The card used (card payment).",
    "event.merchant.id": "The merchant (card payment).",
    "event.merchant.category": "What the merchant sells, e.g. GROCERY (card payment).",
    "event.merchant.country": "The merchant's country, e.g. BD (card payment).",
    "event.entry_mode": "How the card was used: ONLINE or POS.",
    "event.biller_category": "What kind of bill, e.g. ELECTRICITY (bill payment).",
    "event.source": "Who paid the salary (salary credit).",
    "event.source_country": "Where the remittance came from (incoming remittance).",
    "event.success": "Whether the login worked (login).",
    "event.old_device_id": "The device before the change (device change).",
    "event.new_device_id": "The device after the change (device change).",
    "event.method": "How the password was reset, e.g. SMS_OTP or CALL_CENTER (password reset).",
    "event.beneficiary.account_id": "The account saved as a payee (beneficiary add).",
    "event.beneficiary.bank": "The saved payee's bank (beneficiary add).",
    "event.beneficiary.name": "The saved payee's name (beneficiary add).",
    "event.ref_seq": "The seq of the earlier event the verdict is about (analyst verdict).",
    "event.verdict": "FRAUD or LEGIT (analyst verdict).",
}


def keyword_table_markdown() -> str:
    """Render the full keyword table for the compiler's system prompt."""
    lines: list[str] = []
    lines.append("### Event types")
    for t in EVENT_TYPES:
        lines.append(f"- {t} = {EVENT_TYPE_PLAIN_NAMES[t]}")
    lines.append("")
    lines.append("### Event fields (event.<path> of the current event)")
    for k in EVENT_FIELD_KEYWORDS:
        lines.append(f"- {k}: {EVENT_FIELD_PLAIN_MEANINGS[k]}")
    lines.append("")
    lines.append("### Built-in facts")
    for k in BUILTIN_KEYWORDS:
        lines.append(f"- {k}: {KEYWORD_PLAIN_MEANINGS[k]}")
    lines.append("")
    lines.append("### Features")
    for k in FEATURE_KEYWORDS:
        lines.append(f"- {k}: {KEYWORD_PLAIN_MEANINGS[k]}")
    lines.append("")
    lines.append("### Outcome words")
    for k, v in OUTCOME_WORDS.items():
        lines.append(f"- {k} = \"{v}\"")
    return "\n".join(lines)
