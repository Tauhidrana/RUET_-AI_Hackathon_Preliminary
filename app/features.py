"""Feature registry for Night Watch (Rule Language Section 2, "Features").

Every feature of the contest is a keyword of the PDF's keyword table. This
module holds the registry that says, for each feature:

- which event types count,
- the key that must be shared with the current event,
- the window in minutes (both ends of the window included),
- the filter applied to a candidate event,
- the aggregate (count / sum / max / distinct count / latest / minutes since),
- whether the current event counts too.

How a feature is computed (Rule Language 1.6):

1. History is every valid, non-duplicate event already processed in this night,
   in seq order, whatever decision it got.
3. A past event counts only if it has the same value as the current event at
   the feature's key. If the current event has no value there, the feature is
   missing; a past event with no value there never counts.
4. "In the W minutes before this event" means its ts lies in [t-W, t].
6. Features are only computed for events that reach the rule engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Sequence

MISSING = object()

# Event types that carry money out of an account (Problem Statement 10.1).
OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

# Aggregates.
COUNT = "count"
SUM = "sum"
MAX = "max"
DISTINCT = "distinct"
LATEST = "latest"
MINS_SINCE = "mins_since"


@dataclass(frozen=True)
class FeatureSpec:
    """One row of the keyword table."""

    name: str
    types: tuple[str, ...]
    key: str | None  # dotted path into the event, e.g. "account_id"
    window: int | None  # minutes; None = no window (latest-event features)
    aggregate: str
    count_current: bool = False
    # Field the aggregate reads (amount / memo / method / new_device_id).
    value_path: str | None = None
    # Filter applied to a candidate event.
    filter: Callable[[dict], bool] | None = None
    # Distinct aggregate: which field the distinct values come from.
    distinct_path: str | None = None
    # Mins-since aggregate: which field decides whether the event qualifies.
    qualify: Callable[[dict], bool] | None = None
    # Mins-since / latest: the field the value is taken from.
    latest_path: str | None = None
    default_missing: bool = True  # counts/sums default to 0, others to missing


# --- Filters -----------------------------------------------------------------


def _filter_amount_at_most(limit: int) -> Callable[[dict], bool]:
    def _f(event: dict) -> bool:
        amount = _get(event, "amount")
        return _is_number(amount) and amount <= limit

    return _f


def _filter_amount_at_least(limit: int) -> Callable[[dict], bool]:
    def _f(event: dict) -> bool:
        amount = _get(event, "amount")
        return _is_number(amount) and amount >= limit

    return _f


def _filter_success_false(event: dict) -> bool:
    return _get(event, "success") is False


def _filter_success_true(event: dict) -> bool:
    return _get(event, "success") is True


def _filter_first_seen_missing(event: dict) -> bool:
    """first_seen is missing or null."""
    value = _get(event, "counterparty.first_seen")
    return value is MISSING or value is None


# --- Helpers -----------------------------------------------------------------


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))


def _get(event: dict, path: str) -> Any:
    """Dotted-path lookup. Missing or null both read as MISSING."""
    current: Any = event
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return MISSING
        current = current[part]
    if current is None:
        return MISSING
    return current


def _event_ts(event: dict) -> datetime:
    return event["_ts_dt"]


def _in_window(candidate_ts: datetime, event_ts: datetime, window: int | None) -> bool:
    """Both ends of the window included: [t - W, t]."""
    if window is None:
        return True
    return (event_ts - timedelta(minutes=window)) <= candidate_ts <= event_ts


def _same_key(candidate: dict, current: dict, key: str | None) -> bool:
    """The candidate counts only if its key value equals the current event's.

    If the current event has no value at the key, the feature is missing; a
    past event with no value there never counts.
    """
    if key is None:
        return True
    current_value = _get(current, key)
    if current_value is MISSING:
        return False
    candidate_value = _get(candidate, key)
    if candidate_value is MISSING:
        return False
    # Values of different types differ.
    if type(current_value) is not type(candidate_value):
        return False
    return current_value == candidate_value


def _distinct_key(value: Any) -> Any:
    """Hashable, type-aware identity for distinct counts."""
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float)):
        return ("num", value)
    if isinstance(value, str):
        return ("str", value)
    return ("other", repr(value))


# --- Registry construction ----------------------------------------------------


def _window_counts(name: str, types: tuple[str, ...], window: int, count_current: bool = False) -> FeatureSpec:
    return FeatureSpec(
        name=name,
        types=types,
        key="account_id",
        window=window,
        aggregate=COUNT,
        count_current=count_current,
        default_missing=False,
    )


def _build_registry() -> dict[str, FeatureSpec]:
    specs: list[FeatureSpec] = []

    # Outgoing payments of an account.
    for window in (10, 15, 20, 25, 30):
        specs.append(
            FeatureSpec(
                name=f"f.out_count_{window}m",
                types=OUT_TYPES,
                key="account_id",
                window=window,
                aggregate=COUNT,
                count_current=False,
                default_missing=False,
            )
        )
    specs.append(
        FeatureSpec(
            name="f.out_cnt_60m",
            types=OUT_TYPES,
            key="account_id",
            window=60,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    for window in (15, 30, 60, 90):
        specs.append(
            FeatureSpec(
                name=f"f.out_sum_{window}m",
                types=OUT_TYPES,
                key="account_id",
                window=window,
                aggregate=SUM,
                count_current=False,
                default_missing=False,
            )
        )
    specs.append(
        FeatureSpec(
            name="f.out_sum_30m_inc",
            types=OUT_TYPES,
            key="account_id",
            window=30,
            aggregate=SUM,
            count_current=True,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.out_new_sum_90m",
            types=("TRANSFER",),
            key="account_id",
            window=90,
            aggregate=SUM,
            count_current=False,
            filter=_filter_first_seen_missing,
            default_missing=False,
        )
    )

    # Bill payments.
    specs.append(
        FeatureSpec(
            name="f.bills_20m",
            types=("BILL_PAY",),
            key="account_id",
            window=20,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )

    # Card payments.
    specs.append(
        FeatureSpec(
            name="f.card_30m",
            types=("CARD_TXN",),
            key="card_id",
            window=30,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.card_cnt_5m",
            types=("CARD_TXN",),
            key="card_id",
            window=5,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.card_count_10m",
            types=("CARD_TXN",),
            key="card_id",
            window=10,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.card_txn_15m",
            types=("CARD_TXN",),
            key="card_id",
            window=15,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.small_card_10m",
            types=("CARD_TXN",),
            key="card_id",
            window=10,
            aggregate=COUNT,
            count_current=False,
            filter=_filter_amount_at_most(100),
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.card_max_120m",
            types=("CARD_TXN",),
            key="card_id",
            window=120,
            aggregate=MAX,
            count_current=True,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.card_max_30m",
            types=("CARD_TXN",),
            key="card_id",
            window=30,
            aggregate=MAX,
            count_current=False,
            default_missing=True,
        )
    )

    # MFS cash-outs.
    specs.append(
        FeatureSpec(
            name="f.cash_count_60m",
            types=("MFS_CASHOUT",),
            key="customer.id",
            window=60,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.cashouts_10m",
            types=("MFS_CASHOUT",),
            key="account_id",
            window=10,
            aggregate=COUNT,
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.cash_max_45m",
            types=("MFS_CASHOUT",),
            key="account_id",
            window=45,
            aggregate=MAX,
            count_current=False,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.agents_90m",
            types=("MFS_CASHOUT",),
            key="account_id",
            window=90,
            aggregate=DISTINCT,
            distinct_path="agent_id",
            count_current=True,
            default_missing=False,
        )
    )

    # Transfers.
    specs.append(
        FeatureSpec(
            name="f.tr_max_60m",
            types=("TRANSFER",),
            key="account_id",
            window=60,
            aggregate=MAX,
            count_current=False,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.cust_amt_60m",
            types=("TRANSFER", "LOGIN"),
            key="customer.id",
            window=60,
            aggregate=SUM,
            count_current=False,
            default_missing=False,
        )
    )

    # Devices.
    specs.append(
        FeatureSpec(
            name="f.dev_big_60m",
            types=("TRANSFER", "MFS_CASHOUT"),
            key="device_id",
            window=60,
            aggregate=COUNT,
            count_current=False,
            filter=_filter_amount_at_least(10000),
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.dev_fail_30m",
            types=("LOGIN",),
            key="device_id",
            window=30,
            aggregate=COUNT,
            count_current=False,
            filter=_filter_success_false,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.dev_people_60m",
            types=("LOGIN", "TRANSFER"),
            key="device_id",
            window=60,
            aggregate=DISTINCT,
            distinct_path="customer.id",
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.devices_60m",
            types=("LOGIN",),
            key="customer.id",
            window=60,
            aggregate=DISTINCT,
            distinct_path="device_id",
            count_current=False,
            default_missing=False,
        )
    )

    # Failed logins.
    specs.append(
        FeatureSpec(
            name="f.failed_25m",
            types=("LOGIN",),
            key="customer.id",
            window=25,
            aggregate=COUNT,
            count_current=False,
            filter=_filter_success_false,
            default_missing=False,
        )
    )
    for window in (20, 30, 45, 60):
        specs.append(
            FeatureSpec(
                name=f"f.failed_logins_{window}m",
                types=("LOGIN",),
                key="customer.id",
                window=window,
                aggregate=COUNT,
                count_current=False,
                filter=_filter_success_false,
                default_missing=False,
            )
        )

    # Payee-side sender counts.
    specs.append(
        FeatureSpec(
            name="f.payers_60m",
            types=("TRANSFER",),
            key="counterparty.account_id",
            window=60,
            aggregate=DISTINCT,
            distinct_path="account_id",
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.senders_15m",
            types=("TRANSFER",),
            key="counterparty.account_id",
            window=15,
            aggregate=DISTINCT,
            distinct_path="account_id",
            count_current=True,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.senders_to_cp_60m",
            types=("TRANSFER",),
            key="counterparty.account_id",
            window=60,
            aggregate=DISTINCT,
            distinct_path="account_id",
            count_current=False,
            default_missing=False,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.cp_senders_30m",
            types=("TRANSFER",),
            key="counterparty.account_id",
            window=30,
            aggregate=DISTINCT,
            distinct_path="account_id",
            count_current=True,
            default_missing=False,
        )
    )

    # Latest-event features (no window).
    specs.append(
        FeatureSpec(
            name="f.mins_since_sim_swap",
            types=("SIM_SWAP",),
            key="customer.id",
            window=None,
            aggregate=MINS_SINCE,
            qualify=None,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.mins_since_device_change",
            types=("DEVICE_CHANGE",),
            key="customer.id",
            window=None,
            aggregate=MINS_SINCE,
            qualify=None,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.mins_since_fail",
            types=("LOGIN",),
            key="customer.id",
            window=None,
            aggregate=MINS_SINCE,
            qualify=_filter_success_false,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.mins_since_login",
            types=("LOGIN",),
            key="customer.id",
            window=None,
            aggregate=MINS_SINCE,
            qualify=_filter_success_true,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.mins_since_reset",
            types=("PASSWORD_RESET",),
            key="customer.id",
            window=None,
            aggregate=MINS_SINCE,
            qualify=None,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.mins_since_out",
            types=OUT_TYPES,
            key="account_id",
            window=None,
            aggregate=MINS_SINCE,
            qualify=None,
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.last_memo",
            types=("TRANSFER",),
            key="account_id",
            window=None,
            aggregate=LATEST,
            latest_path="memo",
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.last_out_memo",
            types=("TRANSFER", "MFS_CASHOUT"),
            key="account_id",
            window=None,
            aggregate=LATEST,
            latest_path="memo",
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.last_reset_method",
            types=("PASSWORD_RESET",),
            key="customer.id",
            window=None,
            aggregate=LATEST,
            latest_path="method",
            default_missing=True,
        )
    )
    specs.append(
        FeatureSpec(
            name="f.new_device",
            types=("DEVICE_CHANGE",),
            key="customer.id",
            window=None,
            aggregate=LATEST,
            latest_path="new_device_id",
            default_missing=True,
        )
    )

    return {spec.name: spec for spec in specs}


REGISTRY: dict[str, FeatureSpec] = _build_registry()


# --- Computation -------------------------------------------------------------


def compute_feature(
    spec: FeatureSpec,
    current: dict,
    history: Sequence[dict],
) -> Any:
    """Compute one feature for the current event against the night's history.

    ``current`` and every history event carry a parsed ``_ts_dt``.
    """
    current_ts = _event_ts(current)

    # The current event's key must exist for the feature to be computable.
    if spec.key is not None and _get(current, spec.key) is MISSING:
        # "If the current event has no value there, the feature is missing."
        return MISSING

    candidates: list[dict] = []
    for past in history:
        if past["type"] not in spec.types:
            continue
        if not _same_key(past, current, spec.key):
            continue
        if not _in_window(past["_ts_dt"], current_ts, spec.window):
            continue
        if spec.filter is not None and not spec.filter(past):
            continue
        candidates.append(past)

    # "The current event also counts if it qualifies."
    if spec.count_current:
        if current["type"] in spec.types and _in_window(current_ts, current_ts, spec.window):
            if spec.filter is None or spec.filter(current):
                candidates.append(current)

    if spec.aggregate == COUNT:
        return len(candidates)

    if spec.aggregate == SUM:
        total = 0
        for candidate in candidates:
            amount = _get(candidate, "amount")
            if _is_number(amount):
                total += amount
        return total

    if spec.aggregate == MAX:
        amounts = [c for c in (_get(cand, "amount") for cand in candidates) if _is_number(c)]
        if not amounts:
            return MISSING
        return max(amounts)

    if spec.aggregate == DISTINCT:
        distinct_path = spec.distinct_path or ""
        seen: set[Any] = set()
        for candidate in candidates:
            value = _get(candidate, distinct_path)
            if value is MISSING:
                continue
            seen.add(_distinct_key(value))
        return len(seen)

    if spec.aggregate == MINS_SINCE:
        latest: dict | None = None
        for candidate in candidates:
            if spec.qualify is not None and not spec.qualify(candidate):
                continue
            if latest is None or candidate["_ts_dt"] >= latest["_ts_dt"]:
                latest = candidate
        if latest is None:
            return MISSING
        delta = current_ts - latest["_ts_dt"]
        return int(delta.total_seconds() // 60)

    if spec.aggregate == LATEST:
        latest = None
        for candidate in candidates:
            if spec.qualify is not None and not spec.qualify(candidate):
                continue
            if latest is None or candidate["_ts_dt"] >= latest["_ts_dt"]:
                latest = candidate
        if latest is None:
            return MISSING
        value = _get(latest, spec.latest_path or "")
        if value is MISSING:
            return MISSING
        return value

    return MISSING


def compute_features(
    names: Iterable[str],
    current: dict,
    history: Sequence[dict],
) -> dict[str, Any]:
    """Compute every requested feature name for the current event."""
    result: dict[str, Any] = {}
    for name in names:
        spec = REGISTRY.get(name)
        if spec is None:
            # Not in the keyword table: a missing fact.
            result[name] = None
            continue
        value = compute_feature(spec, current, history)
        result[name] = None if value is MISSING else value
    return result
