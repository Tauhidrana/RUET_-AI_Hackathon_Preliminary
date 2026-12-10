"""Night Watch - the HTTP API.

Two endpoints:

- ``GET /health`` -> 200 ``{"status": "ok"}``
- ``POST /decide`` -> one event in, one response out.

The request body is read RAW and parsed as JSON by hand. FastAPI's default
Pydantic request models would answer 422 for a body that is not a valid event,
which breaks the contract: the API has its own error codes.

Nothing ever answers 500: every handler is wrapped in try/except.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .compiler import COMPILER
from .session import SessionStore
from .validation import (
    INVALID_FIELD,
    MALFORMED_JSON,
    MISSING_FIELD,
    UNKNOWN_SESSION,
    UNKNOWN_TYPE,
    ValidationError,
    validate_envelope,
    validate_event_fields,
)

logger = logging.getLogger("nightwatch")

app = FastAPI(
    title="Night Watch",
    description="Real-time fraud rule-engine HTTP API for Byte City Bank.",
    version="1.0.0",
)

STORE = SessionStore(COMPILER)


def _error(code: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code})


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse(status_code=200, content={"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Handle one event."""
    try:
        # Read the RAW body and parse JSON manually: FastAPI must not touch it.
        raw = await request.body()
        try:
            event = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return _error(MALFORMED_JSON)
        if not isinstance(event, dict):
            return _error(MALFORMED_JSON)

        # Envelope and per-type fields.
        try:
            validate_envelope(event)
            validate_event_fields(event)
        except ValidationError as exc:
            return _error(exc.code, exc.status)

        session_id = event["session_id"]
        session = STORE.get(session_id)

        # The night must exist: SESSION_START must have been processed.
        if session is None or not session.started:
            if session is None and event["seq"] == 1:
                # A brand new night: it is created by the SESSION_START itself.
                session = STORE.get_or_create(session_id)
            else:
                return _error(UNKNOWN_SESSION)

        # The accounts of the night are known only after SESSION_START; the
        # session checks them when the event is submitted.

        status, body = await STORE.submit(event)
        return JSONResponse(status_code=status, content=body)

    except Exception:  # never answer 500
        logger.exception("unexpected error while handling an event")
        return _error(INVALID_FIELD)
