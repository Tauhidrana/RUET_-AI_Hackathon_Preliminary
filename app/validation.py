"""Request validation for Night Watch.

Every rejection is one of the documented error codes (Problem Statement 8.4):

- 400 MALFORMED_JSON  - body is not JSON, or not a JSON object
- 400 MISSING_FIELD   - a required field is absent, or present with value null
- 400 INVALID_FIELD   - wrong type or impossible value
- 400 UNKNOWN_TYPE    - type is not one of the event types
- 400 UNKNOWN_SESSION - the session_id has had no SESSION_START
- 400 UNKNOWN_ACCOUNT - money event's account_id, or an INTERNAL transfer's
                         counterparty.account_id, is not in config.accounts

An invalid event changes no state, is not stored, and does not take its seq's
turn, so validation happens before the event enters the sequencer.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .keywords import EVENT_TYPES

# --- Error codes ------------------------------------------------------------

MALFORMED_JSON = "MALFORMED_JSON"
MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"
UNKNOWN_SESSION = "UNKNOWN_SESSION"
UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"
PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
STALE_SEQ = "STALE_SEQ"
COMPILATION_FAILED = "COMPILATION_FAILED"


class ValidationError(Exception):
    """A request that must be rejected with a specific error code."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


# --- Enums ------------------------------------------------------------------

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
VERDICTS = {"FRAUD", "LEGIT"}

MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_EVENT_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

# Timestamp format from Problem Statement 7.2: YYYY-MM-DDTHH:MM:SS+06:00.
_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$",
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- Primitive checks --------------------------------------------------------


def is_int(value: Any) -> bool:
    """JSON integer check. Booleans are NOT integers (JSON has 3 types)."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_str(value: Any) -> bool:
    return isinstance(value, str)


def is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def parse_timestamp(value: Any, field: str = "timestamp") -> datetime:
    """Parse a ``YYYY-MM-DDTHH:MM:SS+06:00`` timestamp."""
    if not is_str(value) or not _TS_RE.match(value):
        raise ValidationError(INVALID_FIELD)
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValidationError(INVALID_FIELD) from None


def _require(obj: dict, key: str) -> Any:
    """Field must be present and non-null."""
    if key not in obj:
        raise ValidationError(MISSING_FIELD)
    value = obj[key]
    if value is None:
        raise ValidationError(MISSING_FIELD)
    return value


def _require_str(obj: dict, key: str) -> str:
    value = _require(obj, key)
    if not is_str(value):
        raise ValidationError(INVALID_FIELD)
    return value


def _require_int(obj: dict, key: str) -> int:
    value = _require(obj, key)
    if not is_int(value):
        raise ValidationError(INVALID_FIELD)
    return value


def _require_bool(obj: dict, key: str) -> bool:
    value = _require(obj, key)
    if not is_bool(value):
        raise ValidationError(INVALID_FIELD)
    return value


def _require_amount(obj: dict, key: str = "amount") -> int:
    value = _require(obj, key)
    if not is_int(value):
        raise ValidationError(INVALID_FIELD)
    if value <= 0:
        raise ValidationError(INVALID_FIELD)
    return value


def _require_enum(obj: dict, key: str, allowed: set[str]) -> str:
    value = _require(obj, key)
    if not is_str(value) or value not in allowed:
        raise ValidationError(INVALID_FIELD)
    return value


def _require_block(obj: dict, key: str) -> dict:
    value = _require(obj, key)
    if not isinstance(value, dict):
        raise ValidationError(INVALID_FIELD)
    return value


# --- Envelope ----------------------------------------------------------------


def validate_envelope(event: Any) -> dict:
    """Validate the envelope every event carries.

    Returns the event dict; raises ValidationError otherwise.
    """
    if not isinstance(event, dict):
        raise ValidationError(MALFORMED_JSON)

    session_id = _require_str(event, "session_id")
    if not session_id:
        raise ValidationError(INVALID_FIELD)

    seq = _require_int(event, "seq")
    if seq < 1:
        raise ValidationError(INVALID_FIELD)

    event_type = _require_str(event, "type")
    if event_type not in EVENT_TYPES:
        raise ValidationError(UNKNOWN_TYPE)

    parse_timestamp(_require(event, "ts"), "ts")
    parse_timestamp(_require(event, "received_at"), "received_at")

    return event


# --- Customer block ----------------------------------------------------------

_CUSTOMER_ENUMS = {
    "segment": SEGMENTS,
    "age_band": AGE_BANDS,
}


def validate_customer(event: dict) -> None:
    customer = _require_block(event, "customer")
    _require_str(customer, "id")
    for key, allowed in _CUSTOMER_ENUMS.items():
        _require_enum(customer, key, allowed)
    _require_int(customer, "account_age_days")
    _require_int(customer, "last_active_days")
    _require_int(customer, "avg_monthly_out")
    _require_str(customer, "home_geo")


# --- Per-type required fields ------------------------------------------------


def validate_event_fields(event: dict) -> None:
    """Validate the fields required by this event's type (7.3, 7.4)."""
    event_type = event["type"]

    if event_type == "ANALYST_VERDICT":
        ref_seq = _require_int(event, "ref_seq")
        if ref_seq < 1:
            raise ValidationError(INVALID_FIELD)
        _require_enum(event, "verdict", VERDICTS)

    elif event_type == "BENEFICIARY_ADD":
        validate_customer(event)
        beneficiary = _require_block(event, "beneficiary")
        _require_str(beneficiary, "account_id")
        _require_str(beneficiary, "bank")
        _require_str(beneficiary, "name")

    elif event_type == "BILL_PAY":
        validate_customer(event)
        _require_str(event, "account_id")
        _require_amount(event)
        _require_str(event, "biller_category")

    elif event_type == "CARD_TXN":
        validate_customer(event)
        _require_str(event, "account_id")
        _require_amount(event)
        _require_str(event, "card_id")
        merchant = _require_block(event, "merchant")
        _require_str(merchant, "id")
        _require_str(merchant, "category")
        _require_str(merchant, "country")
        _require_enum(event, "entry_mode", ENTRY_MODES)

    elif event_type == "DEVICE_CHANGE":
        validate_customer(event)
        _require_str(event, "old_device_id")
        _require_str(event, "new_device_id")

    elif event_type == "LOGIN":
        validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        _require_bool(event, "success")

    elif event_type == "MFS_CASHOUT":
        validate_customer(event)
        _require_str(event, "account_id")
        _require_amount(event)
        _require_str(event, "agent_id")
        _require_str(event, "geo")
        # memo is optional and may be null.
        if "memo" in event and event["memo"] is not None and not is_str(event["memo"]):
            raise ValidationError(INVALID_FIELD)

    elif event_type == "PASSWORD_RESET":
        validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "method")

    elif event_type == "REMITTANCE_IN":
        validate_customer(event)
        _require_str(event, "account_id")
        _require_amount(event)
        _require_str(event, "source_country")

    elif event_type == "RULES_UPDATE":
        rules = _require(event, "rules")
        if not isinstance(rules, dict):
            raise ValidationError(INVALID_FIELD)

    elif event_type == "SALARY_CREDIT":
        validate_customer(event)
        _require_str(event, "account_id")
        _require_amount(event)
        _require_str(event, "source")

    elif event_type == "SESSION_END":
        pass

    elif event_type == "SESSION_START":
        config = _require_block(event, "config")
        parse_timestamp(_require(config, "night_start"), "night_start")
        parse_timestamp(_require(config, "night_end"), "night_end")
        capacity = _require_int(config, "hold_capacity_per_hour")
        if capacity < 0:
            raise ValidationError(INVALID_FIELD)
        gap = _require_int(config, "gap_timeout_ms")
        if gap < 0:
            raise ValidationError(INVALID_FIELD)
        accounts = _require(config, "accounts")
        if not isinstance(accounts, list):
            raise ValidationError(INVALID_FIELD)
        for account in accounts:
            if not isinstance(account, dict):
                raise ValidationError(INVALID_FIELD)
            _require_str(account, "account_id")
            _require_str(account, "customer_id")
            balance = _require_int(account, "balance")
            if balance < 0:
                raise ValidationError(INVALID_FIELD)
        rules = _require(config, "rules")
        if not isinstance(rules, dict):
            raise ValidationError(INVALID_FIELD)

    elif event_type == "SIM_SWAP":
        validate_customer(event)

    elif event_type == "TRANSFER":
        validate_customer(event)
        _require_str(event, "account_id")
        _require_amount(event)
        _require_enum(event, "rail", RAILS)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        counterparty = _require_block(event, "counterparty")
        _require_str(counterparty, "account_id")
        _require_str(counterparty, "bank")
        _require_str(counterparty, "name")
        # first_seen: the key is required, the value is null or YYYY-MM-DD.
        if "first_seen" not in counterparty:
            raise ValidationError(MISSING_FIELD)
        first_seen = counterparty["first_seen"]
        if first_seen is not None:
            if not is_str(first_seen) or not _DATE_RE.match(first_seen):
                raise ValidationError(INVALID_FIELD)
        # memo is optional and may be null.
        if "memo" in event and event["memo"] is not None and not is_str(event["memo"]):
            raise ValidationError(INVALID_FIELD)


# --- Account checks ----------------------------------------------------------


def validate_accounts_known(event: dict, known_accounts: set[str]) -> None:
    """Money events must name an account of the night; INTERNAL transfers must
    name a receiving account of the night (Problem Statement 8.4)."""
    event_type = event["type"]
    if event_type in MONEY_EVENT_TYPES:
        if event["account_id"] not in known_accounts:
            raise ValidationError(UNKNOWN_ACCOUNT)
    if event_type == "TRANSFER" and event["rail"] == "INTERNAL":
        if event["counterparty"]["account_id"] not in known_accounts:
            raise ValidationError(UNKNOWN_ACCOUNT)
