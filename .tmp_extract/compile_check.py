"""Compile the six test rules with the live LLM path and check the result.

Usage:
    LLM_API_KEY=sk-ant-... .venv/bin/python .tmp_extract/compile_check.py

Prints each rule's text, the compiled JSON the compiler produced, and a
diff against the expected JSON derived by hand from the Keyword Table PDF.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / ".tmp_extract"))

from app.compiler import (  # noqa: E402
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    LLM_PROVIDER,
    COMPILER,
    CompilationError,
)
from test_rules import EXPECTED, RULE_TEXTS  # noqa: E402


def diff_json(expected: object, actual: object, path: str = "") -> list[str]:
    """Report every place the actual JSON differs from the expected JSON."""
    problems: list[str] = []
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            child = f"{path}.{key}" if path else key
            if key not in actual:
                problems.append(f"{child}: missing (expected {expected[key]!r})")
            elif key not in expected:
                problems.append(f"{child}: unexpected (got {actual[key]!r})")
            else:
                problems += diff_json(expected[key], actual[key], child)
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            problems.append(f"{path}: length {len(actual)} != expected {len(expected)}")
        for i, (e, a) in enumerate(zip(expected, actual)):
            problems += diff_json(e, a, f"{path}[{i}]")
    elif expected != actual:
        # bool is a subclass of int in Python: keep them distinct.
        if type(expected) is not type(actual):
            problems.append(
                f"{path}: {actual!r} (type {type(actual).__name__}) "
                f"!= expected {expected!r} (type {type(expected).__name__})"
            )
        else:
            problems.append(f"{path}: {actual!r} != expected {expected!r}")
    return problems


async def main() -> int:
    print(f"provider={LLM_PROVIDER} model={LLM_MODEL} url={LLM_BASE_URL}")
    print(f"api key present: {bool(LLM_API_KEY)}")
    print()

    if not LLM_API_KEY:
        print("!!! No LLM_API_KEY set. Set it in the environment and re-run.")
        return 2

    failures = 0
    for rule_id, text in RULE_TEXTS.items():
        print("=" * 78)
        print(f"RULE {rule_id}")
        print("-" * 78)
        print("TEXT:")
        print(text)
        print("-" * 78)
        try:
            compiled = await COMPILER.compile_rule(rule_id, text)
        except CompilationError as exc:
            print(f"COMPILE FAILED: {exc}")
            print()
            failures += 1
            continue

        print("COMPILED JSON:")
        print(json.dumps(compiled, indent=2, ensure_ascii=False))
        print("-" * 78)

        problems = diff_json(EXPECTED[rule_id], compiled)
        if problems:
            failures += 1
            print(f"MISMATCH ({len(problems)} difference(s)):")
            for p in problems:
                print(f"  - {p}")
        else:
            print("MATCHES the hand-derived expectation")
        print()

    print("=" * 78)
    if failures:
        print(f"RESULT: {failures} of {len(RULE_TEXTS)} rule(s) did not match")
    else:
        print(f"RESULT: all {len(RULE_TEXTS)} rules compiled as expected")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
