#!/usr/bin/env python3
"""Replay a Night file against a running Night Watch service.

Usage:

    python tests/replay_night.py --base http://127.0.0.1:8000
    python tests/replay_night.py --base http://127.0.0.1:8000 --night docs/Night_Watch_Night_0.json

The replay follows the delivery plan of the night file:

- a delivery in a wave of kind ``seq`` is sent on its own, and the next
  delivery starts only after it has been answered;
- a delivery in a wave of kind ``ooo`` is sent concurrently with the other
  deliveries of that wave, in the order the wave lists, about 30 ms apart.

Every answer is compared with the expected one, field by field: the status,
decision, reason_codes, matched_rules, actions, balance_after and every key of
facts. The explanation is not graded, so it is ignored.

The script exits 0 when every delivery matched, and 1 otherwise.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_NIGHT = ROOT / "docs" / "Night_Watch_Night_0.json"

# How far apart the deliveries of an out-of-order wave are sent.
STAGGER_S = 0.030

# Fields that are graded in a response body.
GRADED_FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


class ReplayError(Exception):
    pass


def load_night(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def build_waves(night: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Group the deliveries into waves, in the order the grader sends them.

    The night file lists the deliveries in the order they are sent, each with
    a wave tag. A wave of kind ``seq`` is one delivery on its own; a wave of
    kind ``ooo`` is a group of deliveries sent concurrently.
    """
    deliveries = night.get("deliveries", [])
    by_seq = {d["event"]["seq"]: d for d in deliveries}

    # The night file's "waves" array is the authority on the delivery plan:
    # each entry names a wave kind and, for an out-of-order wave, the order
    # of its deliveries.
    wave_specs = night.get("waves") or []

    waves: list[list[dict[str, Any]]] = []
    used: set[int] = set()

    for spec in wave_specs:
        if spec.get("kind") != "ooo":
            continue
        # The order list holds the seqs of this wave, in the order they are
        # sent.
        members = [by_seq[seq] for seq in spec.get("order", []) if seq in by_seq]
        if members:
            waves.append(members)
            used.update(id(m) for m in members)

    # Deliveries that no wave names are sent on their own, in file order.
    for delivery in deliveries:
        if id(delivery) in used:
            continue
        waves.append([delivery])

    # Keep the file order of the waves: a wave may only be sent after the
    # deliveries that come before it in the file.
    order = {id(d): i for i, d in enumerate(deliveries)}
    waves.sort(key=lambda w: min(order[id(d)] for d in w))
    return waves


def order_of_wave(wave: list[dict[str, Any]], night: dict[str, Any]) -> list[dict[str, Any]]:
    """Order the deliveries of an out-of-order wave by the wave's order list."""
    kind = wave[0].get("wave", "seq")
    if kind != "ooo":
        return wave

    wave_spec = next(
        (w for w in night.get("waves", []) if w.get("kind") == "ooo"),
        None,
    )
    if wave_spec is None:
        return wave

    # The wave's order lists the seqs of the wave, in the order they are
    # sent.
    by_seq = {d["event"]["seq"]: d for d in wave}
    ordered: list[dict[str, Any]] = []
    for seq in wave_spec.get("order", []):
        if seq in by_seq:
            ordered.append(by_seq[seq])
    # Anything the order list does not mention keeps its file order.
    for delivery in wave:
        if delivery not in ordered:
            ordered.append(delivery)
    return ordered


def compare(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Return the list of differences between the expected and actual bodies."""
    differences: list[str] = []

    for field in GRADED_FIELDS:
        if field not in expected:
            continue
        if expected[field] != actual.get(field):
            differences.append(
                f"    {field}: expected {expected[field]!r}, got {actual.get(field)!r}"
            )

    expected_facts = expected.get("facts")
    if expected_facts is not None:
        actual_facts = actual.get("facts") or {}
        for key, value in expected_facts.items():
            if actual_facts.get(key) != value:
                differences.append(
                    f"    facts[{key}]: expected {value!r}, got {actual_facts.get(key)!r}"
                )

    return differences


async def post(client: httpx.AsyncClient, base: str, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    response = await client.post(f"{base.rstrip('/')}/decide", json=event)
    try:
        body = response.json()
    except ValueError:
        body = {"__non_json__": response.text}
    return response.status_code, body


async def replay(night: dict[str, Any], base: str, client: httpx.AsyncClient) -> tuple[int, int]:
    waves = build_waves(night)
    passed = 0
    failed = 0

    for wave in waves:
        ordered = order_of_wave(wave, night)

        if len(ordered) == 1:
            delivery = ordered[0]
            status, body = await post(client, base, delivery["event"])
            ok, diffs = check(delivery, status, body)
            report(delivery, ok, diffs, passed, failed)
            passed += int(ok)
            failed += int(not ok)
            continue

        # An out-of-order wave: send the deliveries concurrently, in the
        # order the wave gives, about 30 ms apart.
        async def send(delivery: dict[str, Any]) -> tuple[dict[str, Any], int, dict[str, Any]]:
            await asyncio.sleep(STAGGER_S)
            status, body = await post(client, base, delivery["event"])
            return delivery, status, body

        results = await asyncio.gather(*(send(d) for d in ordered))

        for delivery, status, body in results:
            ok, diffs = check(delivery, status, body)
            report(delivery, ok, diffs, passed, failed)
            passed += int(ok)
            failed += int(not ok)

    return passed, failed


def check(delivery: dict[str, Any], status: int, body: dict[str, Any]) -> tuple[bool, list[str]]:
    expected_status = delivery.get("status", 200)
    expected_body = delivery.get("body") or {}

    if status != expected_status:
        return False, [f"    status: expected {expected_status}, got {status} (body {body!r})"]

    if "error" in expected_body:
        if body.get("error") != expected_body["error"]:
            return False, [
                f"    error: expected {expected_body['error']!r}, got {body.get('error')!r}"
            ]
        return True, []

    differences = compare(expected_body, body)
    return (not differences), differences


def report(delivery: dict[str, Any], ok: bool, diffs: list[str], passed: int, failed: int) -> None:
    event = delivery["event"]
    label = f"seq {event['seq']:>3} {event['type']}"
    if ok:
        print(f"  ok    {label}")
    else:
        print(f"  FAIL  {label}")
        for line in diffs:
            print(line)


async def main() -> int:
    parser = argparse.ArgumentParser(description="Replay a Night against a Night Watch service.")
    parser.add_argument("--base", required=True, help="the base URL of the service")
    parser.add_argument(
        "--night",
        default=str(DEFAULT_NIGHT),
        help="the night file to replay (default: docs/Night_Watch_Night_0.json)",
    )
    args = parser.parse_args()

    path = Path(args.night)
    if not path.exists():
        print(f"night file not found: {path}", file=sys.stderr)
        return 2

    night = load_night(path)
    print(f"Replaying night {night.get('night', '?')} from {path}")
    print(f"Base URL: {args.base}")

    timeout = httpx.Timeout(20.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        # A health check first, so a dead service is reported clearly.
        try:
            health = await client.get(f"{args.base.rstrip('/')}/health")
            if health.status_code != 200:
                print(f"service is not healthy: GET /health -> {health.status_code}", file=sys.stderr)
                return 2
        except httpx.HTTPError as exc:
            print(f"could not reach the service: {exc}", file=sys.stderr)
            return 2

        passed, failed = await replay(night, args.base, client)

    total = passed + failed
    print()
    print(f"{passed}/{total} deliveries matched.")
    if failed:
        print(f"{failed} delivery/deliveries did NOT match.")
        return 1
    print("All deliveries matched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
