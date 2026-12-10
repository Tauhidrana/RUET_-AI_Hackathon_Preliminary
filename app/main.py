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

        # The store validates the envelope, the per-type fields and the
        # accounts of the night, and puts the event in its right place in the
        # order of the night.
        status, body = await STORE.submit(event)
        return JSONResponse(status_code=status, content=body)

    except Exception:  # never answer 500
        logger.exception("unexpected error while handling an event")
        return _error(INVALID_FIELD)
