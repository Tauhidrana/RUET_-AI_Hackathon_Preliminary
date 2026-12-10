"""Rule condition evaluator (Rule Language 1.3 - 1.4).

STRICT semantics, exactly as the PDF states them:

- For every operator except ``is_missing`` the leaf is FALSE if the fact is
  missing, null, or of a type the operator or value does not accept. This
  includes ``neq`` and ``not_in``.
- JSON booleans are not numbers, so ``eq``/``neq`` need the same JSON type and
  ``gt``/``gte``/``lt``/``lte`` need a numeric (non-bool) fact.
- ``eq``/``neq``: same JSON type required; strings compare exactly.
- ``in``/``not_in``: an element of a different type never equals the fact.
  An empty array: ``in`` is false, ``not_in`` is true (but ``not_in`` is still
  false when the fact is missing).
- ``contains_any``: NFC normalize + lowercase both sides, substring match;
  the fact must be a string; an empty array is false; an empty-string element
  matches any present string.
- ``is_missing``: the fact is missing or null.
- Unknown fact names count as missing.
"""

from __future__ import annotations

import unicodedata
from typing import Any

# A fact is "missing" when it is absent or null. We use a sentinel so that a
# genuinely-null value and an absent one behave identically, and so that a
# present-but-wrong-type value is distinguishable from a missing one.
MISSING = object()

_MISSING_SENTINEL = MISSING

OPERATORS = {
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
    "contains_any",
    "is_missing",
}


def _json_type(value: Any) -> str:
    """JSON type name of a value. Booleans are their own type."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int) or isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null"


def _same_json_type(left: Any, right: Any) -> bool:
    return _json_type(left) == _json_type(right)


def _is_number(value: Any) -> bool:
    """JSON number, excluding booleans (bool is a subclass of int in Python)."""
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def evaluate(condition: Any, facts: dict[str, Any]) -> bool:
    """Evaluate a compiled condition against a fact mapping."""
    if not isinstance(condition, dict):
        return False

    if "all" in condition:
        children = condition["all"]
        if not isinstance(children, list):
            return False
        # An empty all is true.
        return all(evaluate(child, facts) for child in children)

    if "any" in condition:
        children = condition["any"]
        if not isinstance(children, list):
            return False
        # An empty any is false.
        return any(evaluate(child, facts) for child in children)

    if "not" in condition:
        # "not" flips the child's truth, including a false leaf caused by a
        # missing or mistyped fact.
        return not evaluate(condition["not"], facts)

    if "fact" in condition and "op" in condition:
        fact_name = condition["fact"]
        op = condition["op"]
        value = condition.get("value")
        fact_value = facts.get(fact_name, _MISSING_SENTINEL)
        return _apply_leaf(op, fact_value, value)

    return False


def _apply_leaf(op: str, fact_value: Any, value: Any) -> bool:
    if op == "is_missing":
        # The only operator that is TRUE for a missing or null fact.
        return fact_value is _MISSING_SENTINEL or fact_value is None

    if op not in OPERATORS:
        return False

    # Every other operator is false when the fact is missing or null.
    if fact_value is _MISSING_SENTINEL or fact_value is None:
        return False

    if op in ("eq", "neq"):
        # Same JSON type required. Booleans are not numbers. A type mismatch
        # makes the leaf false for eq AND for neq (PDF 1.4: "eq, neq - same
        # JSON type as the fact").
        if not _same_json_type(fact_value, value):
            return False
        equal = fact_value == value
        return equal if op == "eq" else not equal

    if op in ("gt", "gte", "lt", "lte"):
        if not _is_number(fact_value):
            return False
        if not _is_number(value):
            return False
        if op == "gt":
            return fact_value > value
        if op == "gte":
            return fact_value >= value
        if op == "lt":
            return fact_value < value
        return fact_value <= value

    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        contained = any(_same_json_type(fact_value, item) and fact_value == item for item in value)
        return contained if op == "in" else not contained

    if op == "contains_any":
        if not isinstance(value, list):
            return False
        if not isinstance(fact_value, str):
            return False
        if not value:
            return False
        haystack = _normalize(fact_value)
        for element in value:
            if not isinstance(element, str):
                continue
            if _normalize(element) in haystack:
                return True
        return False

    return False


def collect_fact_names(condition: Any, out: set[str], include_event: bool = False) -> None:
    """Collect the keywords a condition reads.

    ``event.*`` names are collected only when ``include_event`` is true: the
    response's facts block never echoes them, but the evaluator needs them.
    """
    if not isinstance(condition, dict):
        return
    if "all" in condition and isinstance(condition["all"], list):
        for child in condition["all"]:
            collect_fact_names(child, out, include_event)
        return
    if "any" in condition and isinstance(condition["any"], list):
        for child in condition["any"]:
            collect_fact_names(child, out, include_event)
        return
    if "not" in condition:
        collect_fact_names(condition["not"], out, include_event)
        return
    fact = condition.get("fact")
    if not isinstance(fact, str):
        return
    if fact.startswith("event."):
        if include_event:
            out.add(fact)
        return
    out.add(fact)
