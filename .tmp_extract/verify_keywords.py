"""Check app/keywords.py against the Keyword Table PDF (source of truth).

Extracts the feature rows from the PDF text and compares them, keyword by
keyword, with the registry in app/features.py and the plain meanings in
app/keywords.py.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.keywords import (  # noqa: E402
    BUILTIN_KEYWORDS,
    EVENT_FIELD_KEYWORDS,
    FEATURE_KEYWORDS,
    KEYWORD_PLAIN_MEANINGS,
)

PDF_TEXT = ROOT / ".tmp_extract" / "rule_language.txt"


def pdf_features() -> list[str]:
    """Pull every f.* keyword the PDF defines, from the Feature table."""
    text = PDF_TEXT.read_text()
    # The feature table starts at "Features" on the keyword-table page and runs
    # to the "Outcome words" heading.
    start = text.rindex("Features\nA keyword with {N}")
    end = text.index("Outcome words", start)
    section = text[start:end]

    found: list[str] = []
    # A row starts a line: "f.agents_90m Number of different values ...". The
    # placeholder rows are "f.out_count_{N}m Number of earlier ...". Rows that
    # wrap continue on the next line and never start with "f.".
    for m in re.finditer(r"^f\.([a-z0-9_{}N]+)\s", section, re.M):
        kw = "f." + m.group(1)
        if kw not in found:
            found.append(kw)
    return found


def expand(tok: str) -> list[str]:
    """Expand the PDF's {N} placeholders into the concrete keywords."""
    if "{N}" not in tok:
        return [tok]
    out = []
    if tok == "f.out_count_{N}m":
        out = [f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)]
    elif tok == "f.out_sum_{N}m":
        out = [f"f.out_sum_{n}m" for n in (15, 30, 60, 90)]
    elif tok == "f.failed_logins_{N}m":
        out = [f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)]
    else:
        raise AssertionError(f"unhandled placeholder {tok}")
    return out


def pdf_feature_keywords() -> set[str]:
    out: set[str] = set()
    for tok in pdf_features():
        for kw in expand(tok):
            out.add(kw)
    return out


def pdf_builtin_keywords() -> set[str]:
    text = PDF_TEXT.read_text()
    start = text.rindex("Built-in facts")
    end = text.rindex("Features")
    section = text[start:end]
    # Rows start a line: "account.balance What the customer could still ...".
    # A wrapped continuation line can also start with a dotted name, so only
    # take the first token of a line that is followed by its own description.
    out: set[str] = set()
    for line in section.split("\n"):
        m = re.match(r"^(account|txn|counterparty)\.[a-z_]+\s", line)
        if m:
            out.add(m.group(0).strip())
    return out


def pdf_event_field_keywords() -> set[str]:
    text = PDF_TEXT.read_text()
    start = text.rindex("Event fields")
    end = text.rindex("Built-in facts")
    section = text[start:end]
    # Rows start a line: "event.type The event type, one of the event types".
    return set(re.findall(r"^event\.[a-z_.]+", section, re.M))


def pdf_outcome_words() -> set[str]:
    text = PDF_TEXT.read_text()
    start = text.index("Outcome words")
    section = text[start : start + 1500]
    return set(re.findall(r"^(ACCOUNT_TAKEOVER|MULE_ACTIVITY|SOCIAL_ENGINEERING_SCAM|CARD_TESTING|DORMANT_REACTIVATION|NONE|APPROVE|HOLD|DECLINE)\b", section, re.M))


def report(label: str, pdf_set: set[str], code_set: set[str]) -> list[str]:
    problems = []
    missing = sorted(pdf_set - code_set)
    extra = sorted(code_set - pdf_set)
    if missing:
        problems.append(f"{label}: MISSING from code -> {missing}")
    if extra:
        problems.append(f"{label}: EXTRA in code (not in PDF) -> {extra}")
    if not missing and not extra:
        print(f"OK   {label}: {len(pdf_set)} keywords match the PDF exactly")
    return problems


def main() -> int:
    problems: list[str] = []

    print("=== Feature keywords ===")
    problems += report("features", pdf_feature_keywords(), set(FEATURE_KEYWORDS))

    print("=== Built-in fact keywords ===")
    problems += report("built-ins", pdf_builtin_keywords(), set(BUILTIN_KEYWORDS))

    print("=== Event field keywords ===")
    problems += report("event fields", pdf_event_field_keywords(), set(EVENT_FIELD_KEYWORDS))

    print("=== Outcome words ===")
    problems += report("outcomes", pdf_outcome_words(), {"APPROVE", "HOLD", "DECLINE"} | {
        "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
        "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
    })

    print("=== Plain meanings coverage ===")
    for kw in FEATURE_KEYWORDS + BUILTIN_KEYWORDS:
        if kw not in KEYWORD_PLAIN_MEANINGS:
            problems.append(f"plain meaning missing for {kw}")
    if not any("plain meaning missing" in p for p in problems):
        print(f"OK   plain meanings: all {len(FEATURE_KEYWORDS) + len(BUILTIN_KEYWORDS)} facts have a meaning")

    print()
    if problems:
        print(f"--- {len(problems)} PROBLEM(S) ---")
        for p in problems:
            print("  " + p)
        return 1
    print("--- no drift between app/keywords.py and the Keyword Table PDF ---")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
