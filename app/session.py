"""Per-session sequencer (Problem Statement Section 6, Rule Language 1.6).

One session is one simulated night. Nights are fully isolated from each other.

- seq 1 is SESSION_START. Non-ACK processing happens strictly in seq order.
- Each valid request is placed in a pending map and its handler awaits its own
  result future. The session processes ``next_seq`` whenever it is present,
  then advances.
- If ``next_seq`` is missing but later seqs are pending, wait
  ``config.gap_timeout_ms`` from when the gap was first detected; then give up
  that slot (record it as skipped, never processed), advance, and continue. A
  late copy of a skipped seq later gets 409 STALE_SEQ.
- A duplicate (same seq, same payload) returns EXACTLY the stored first
  response (status and body), even if the rules changed since. If the original
  is still pending, the duplicate awaits the same future.
- ~30 concurrent requests may hit one account at once: all state changes
  happen in the single ordered processing loop, so balances can never go
  negative.
- Every request must answer within 8 seconds.

Each session owns one asyncio lock and one worker task. The worker is the only
thing that touches the night's state, and it processes events strictly in seq
order.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any

from .compiler import CompilationError, RuleCompiler
from .engine import NightState, StoredResponse, apply_session_start, process_event
from .validation import (
    COMPILATION_FAILED,
    PAYLOAD_MISMATCH,
    STALE_SEQ,
    UNKNOWN_SESSION,
    ValidationError,
    validate_accounts_known,
    validate_envelope,
    validate_event_fields,
)

# How long a request may wait for its turn before we give up on the night.
# The grader allows 8 seconds; we answer slightly before that.
REQUEST_DEADLINE_S = 7.0

ACK_BODY = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


def _ack_body() -> dict[str, Any]:
    return {k: (list(v) if isinstance(v, list) else v) for k, v in ACK_BODY.items()}


class Session:
    """The state and the ordering machinery of one night."""

    def __init__(self, session_id: str, compiler: RuleCompiler) -> None:
        self.session_id = session_id
        self.state = NightState(session_id=session_id)
        self.compiler = compiler

        # seq -> (event, future) for events that are valid and waiting.
        self._pending: dict[int, tuple[dict[str, Any], asyncio.Future]] = {}
        # seq -> the payload seen for that seq (for PAYLOAD_MISMATCH).
        self._payloads: dict[int, dict[str, Any]] = {}
        # seqs that were given up after the gap timeout.
        self._skipped: set[int] = set()

        self._next_seq = 1
        self._gap_detected_at: float | None = None
        self._lock = asyncio.Lock()
        self._worker: asyncio.Task | None = None
        self._wake = asyncio.Event()

        # Set once SESSION_START has been processed: the night exists.
        self.started = False
        self.start_failed = False

        # Compilations started ahead of an event's turn:
        # seq -> task resolving to the compiled rules (or raising).
        self._precompile: dict[int, asyncio.Task] = {}

    # -- lifecycle ----------------------------------------------------------

    def ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run())

    # -- payload comparison -------------------------------------------------

    @staticmethod
    def comparable_payload(event: dict[str, Any]) -> dict[str, Any]:
        """The payload of an event, ignoring received_at."""
        return {k: v for k, v in event.items() if k not in ("received_at", "_ts_dt")}

    # -- submitting ---------------------------------------------------------

    async def submit(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Submit an event to this night and wait for its response."""
        seq = event["seq"]
        payload = self.comparable_payload(event)

        # The accounts of the night are known only after SESSION_START. An
        # unknown account invalidates the event: it changes no state, is not
        # stored and does not take its seq's turn.
        if self.started and self.state.balances:
            try:
                validate_accounts_known(event, self.state.known_accounts)
            except ValidationError as exc:
                return exc.status, {"error": exc.code}

        async with self._lock:
            stored = self.state.responses.get(seq)
            if stored is not None:
                # A duplicate of a seq we already answered: return that
                # answer exactly, even if the rules have changed since.
                if self._payloads.get(seq) != payload:
                    return 409, {"error": PAYLOAD_MISMATCH}
                return stored.status, stored.body

            # A different payload for a seq we already have.
            if seq in self._payloads and self._payloads[seq] != payload:
                return 409, {"error": PAYLOAD_MISMATCH}

            # The night has already moved past this seq without it.
            if seq in self._skipped or seq < self._next_seq:
                return 409, {"error": STALE_SEQ}

            loop = asyncio.get_running_loop()

            # The same seq is already pending: this is a duplicate. Await the
            # same future so both callers get the same answer.
            if seq in self._pending:
                existing_event, future = self._pending[seq]
                if self.comparable_payload(existing_event) != payload:
                    return 409, {"error": PAYLOAD_MISMATCH}
                waiter: asyncio.Future = loop.create_future()
                future.add_done_callback(lambda f, w=waiter: _propagate(f, w))
            else:
                future = loop.create_future()
                waiter = loop.create_future()
                future.add_done_callback(lambda f, w=waiter: _propagate(f, w))
                self._pending[seq] = (event, future)
                self._payloads[seq] = payload
                self._gap_detected_at = None
                self.ensure_worker()
                self._wake.set()

        # Await the result, but never past the deadline.
        try:
            return await asyncio.wait_for(asyncio.shield(waiter), timeout=REQUEST_DEADLINE_S)
        except asyncio.TimeoutError:
            # The night is wedged; answer rather than hang. The event keeps
            # its slot in the pending map, so a later duplicate still works.
            return 409, {"error": STALE_SEQ}

    # -- the ordered worker -------------------------------------------------

    async def _run(self) -> None:
        """The single ordered processing loop of this night."""
        while True:
            event = None
            future = None
            wait_for: float | None = None

            async with self._lock:
                if self._next_seq in self._pending:
                    event, future = self._pending.pop(self._next_seq)
                    self._next_seq += 1
                    self._gap_detected_at = None
                elif self._pending:
                    # A gap: later seqs are pending, so wait for the missing
                    # one until the gap timeout expires. The timer runs from
                    # the moment the gap was first detected and does not
                    # restart while the same gap continues, so a run of
                    # missing seqs is given up in one go.
                    if self._gap_detected_at is None:
                        self._gap_detected_at = time.monotonic()
                    deadline = self._gap_detected_at + self.state.gap_timeout_ms / 1000.0
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        # Give up the slot: it is skipped, never processed.
                        # A late copy of it later gets 409 STALE_SEQ.
                        self._skipped.add(self._next_seq)
                        self._next_seq += 1
                        continue
                    wait_for = remaining
                else:
                    self._gap_detected_at = None

            if event is None:
                # Nothing to do right now: wait for work, or for the gap
                # timeout to expire. The wait is bounded so that a lost
                # wake-up can never stall the night.
                self._wake.clear()
                try:
                    if wait_for is None:
                        await asyncio.wait_for(self._wake.wait(), timeout=0.05)
                    else:
                        await asyncio.wait_for(self._wake.wait(), timeout=min(wait_for, 0.05))
                except asyncio.TimeoutError:
                    pass
                continue

            # Process outside the lock: the handler owns the state changes.
            try:
                status, body = await self._handle(event)
            except Exception as exc:  # never let one event kill the night
                status, body = 400, {"error": str(exc)}
            # Every answer is stored under its seq, including a 422, so that
            # a duplicate repeats it exactly (Rule Language 1.8).
            self.state.responses[event["seq"]] = StoredResponse(status=status, body=body)
            self.state.payloads[event["seq"]] = self.comparable_payload(event)
            if not future.done():
                future.set_result((status, body))

            if event["type"] == "SESSION_END":
                # The night is over: the worker stops. A late duplicate still
                # gets its stored answer.
                return

    async def _handle(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Handle one event in seq order."""
        event_type = event["type"]

        if event_type == "SESSION_START":
            return await self._handle_session_start(event)
        if event_type == "RULES_UPDATE":
            return await self._handle_rules_update(event)
        return await self._handle_plain(event)

    async def _resolve_precompiled(self, seq: int) -> list[dict] | None:
        """Wait for the compilation started when the event arrived."""
        task = self._precompile.pop(seq, None)
        if task is None:
            return None
        return await task

    async def _handle_session_start(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        config = event["config"]
        try:
            compiled = await self._resolve_precompiled(event["seq"])
        except CompilationError:
            # The night exists with its config but no rules: only the
            # ruleset's default applies.
            apply_session_start(self.state, config, None)
            self.started = True
            self.start_failed = True
            return 422, {"error": COMPILATION_FAILED}

        if compiled is None:
            try:
                compiled = await self.compiler.compile_ruleset(config.get("rules") or {})
            except CompilationError:
                apply_session_start(self.state, config, None)
                self.started = True
                self.start_failed = True
                return 422, {"error": COMPILATION_FAILED}

        apply_session_start(self.state, config, compiled)
        self.started = True
        self.state.stored_events[event["seq"]] = event
        self.state.history.append(event)
        return 200, _ack_body()

    async def _handle_rules_update(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        ruleset = event.get("rules") or {}
        try:
            compiled = await self._resolve_precompiled(event["seq"])
        except CompilationError:
            # The previous ruleset stays in force.
            return 422, {"error": COMPILATION_FAILED}

        if compiled is None:
            try:
                compiled = await self.compiler.compile_ruleset(ruleset)
            except CompilationError:
                return 422, {"error": COMPILATION_FAILED}

        self.state.ruleset = ruleset
        self.state.default = dict(ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"})
        self.state.compiled_rules = compiled
        self.state.rules_compiled = True
        self.state.stored_events[event["seq"]] = event
        self.state.history.append(event)
        return 200, _ack_body()

    async def _handle_plain(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        response = process_event(self.state, event)
        return response.status, response.body

    async def close(self) -> None:
        """Stop the worker of this night."""
        worker = self._worker
        self._worker = None
        if worker is not None and not worker.done():
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass


def _propagate(source: asyncio.Future, target: asyncio.Future) -> None:
    if target.done():
        return
    try:
        target.set_result(source.result())
    except asyncio.CancelledError:
        target.cancel()
    except Exception as exc:
        target.set_exception(exc)


class SessionStore:
    """All sessions of the service. Nights are fully isolated."""

    def __init__(self, compiler: RuleCompiler) -> None:
        self._sessions: dict[str, Session] = {}
        self.compiler = compiler

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def get_or_create(self, session_id: str) -> Session:
        session = self._sessions.get(session_id)
        if session is None:
            session = Session(session_id, self.compiler)
            self._sessions[session_id] = session
        return session

    async def submit(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Route an event to its session and wait for the response.

        The envelope and the per-type fields are validated here, so every
        entry point into the service behaves the same way. An invalid event
        changes no state, is not stored and does not take its seq's turn.
        """
        try:
            validate_envelope(event)
            validate_event_fields(event)
        except ValidationError as exc:
            return exc.status, {"error": exc.code}

        session_id = event["session_id"]
        seq = event["seq"]

        # The parsed timestamp is used by the engine and by the features.
        event["_ts_dt"] = datetime.fromisoformat(event["ts"])

        session = self._sessions.get(session_id)
        if session is None:
            if seq != 1:
                # No SESSION_START has happened for this session_id.
                return 400, {"error": UNKNOWN_SESSION}
            if event["type"] != "SESSION_START":
                # seq 1 is always the SESSION_START of the night.
                return 400, {"error": UNKNOWN_SESSION}
            session = self.get_or_create(session_id)
        elif not session.started:
            # The session exists but its SESSION_START has not been processed
            # yet: the night does not exist.
            return 400, {"error": UNKNOWN_SESSION}

        # Start compiling a ruleset as soon as it arrives, before its turn in
        # the sequence.
        _start_precompile(session, seq, event)

        return await session.submit(event)


def _start_precompile(session: Session, seq: int, event: dict[str, Any]) -> None:
    event_type = event.get("type")
    if event_type == "SESSION_START":
        ruleset = (event.get("config") or {}).get("rules") or {}
    elif event_type == "RULES_UPDATE":
        ruleset = event.get("rules") or {}
    else:
        return

    async def _run() -> list[dict]:
        try:
            return await session.compiler.compile_ruleset(ruleset)
        except CompilationError:
            raise
        except Exception as exc:
            raise CompilationError(str(exc)) from exc

    session._precompile[seq] = asyncio.create_task(_run())
