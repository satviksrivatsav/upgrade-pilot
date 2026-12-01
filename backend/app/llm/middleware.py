"""ASGI / FastAPI middleware redacting key headers + scrubbing tracebacks.

Sensitive headers (`Authorization`, `X-Api-Key`, ...) are removed from access
logs and exception tracebacks; key material is scrubbed from log output and
error responses. Originals are never mutated; the app still receives raw
headers (it can opt to read BYOK keys) — only *logs/tracebacks* are redacted.
"""

from __future__ import annotations

import logging
import sys
import traceback
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from app.llm.redact import SENSITIVE_HEADERS, redact_headers
from app.llm.scrub import scrub

logger = logging.getLogger("app.llm.middleware")

# ASGI types
Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def redact_scope_headers(scope: Scope) -> dict[str, Any]:
    """Return a sanitized copy of an ASGI scope (sensitive headers redacted)."""
    safe = dict(scope)
    raw = scope.get("headers", []) or []
    sensitive_lower = {h.lower() for h in SENSITIVE_HEADERS}
    out_headers: list[tuple[Any, Any]] = []
    for k, v in raw:
        name = k.decode("latin-1") if isinstance(k, bytes) else str(k)
        if name.lower() in sensitive_lower:
            out_headers.append((k, b"<redacted>"))
        else:
            out_headers.append((k, v))
    safe["headers"] = out_headers
    return safe


def scrub_traceback(text: str, secrets: list[str] | None = None) -> str:
    """Scrub secrets + sensitive header values from a traceback string."""
    return scrub(text, secrets=secrets or [])


def format_exc_scrubbed(secrets: list[str] | None = None) -> str:
    return scrub_traceback(
        "".join(traceback.format_exception(*sys.exc_info())), secrets
    )


class RedactFilter(logging.Filter):
    """`logging.Filter` scrubbing secrets + sensitive headers + tracebacks.

    Scrubs `msg`/`args`, `exc_text`, **and `exc_info`** (renders + scrubs the
    traceback, clears `exc_info` so no raw exception/secret is emitted).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = scrub(record.getMessage())
        record.args = ()
        if record.exc_info:
            record.exc_text = scrub(
                "".join(traceback.format_exception(*record.exc_info))
            )
            record.exc_info = None  # #3: don't let formatter re-render raw
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True


class RedactSensitiveHeadersMiddleware:
    """Pure-ASGI middleware.

    - captures a redacted snapshot of headers for any logging
    - on unhandled exception, logs a **scrubbed** traceback and returns a
      scrubbed 500 (key material never leaks to logs/tracebacks/response)
    - never mutates the downstream scope; the app still sees raw headers
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_wrapper(message: MutableMapping[str, Any]) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                # scrub sensitive response headers
                headers = list(message.get("headers", []) or [])
                sensitive_lower = {h.lower() for h in SENSITIVE_HEADERS}
                headers = [
                    (k, v)
                    for k, v in headers
                    if (
                        k.decode("latin-1").lower()
                        if isinstance(k, bytes)
                        else str(k).lower()
                    )
                    not in sensitive_lower
                ]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:  # noqa: BLE001 - scrub + re-emit safe 500
            tb = format_exc_scrubbed()
            safe_headers = redact_headers(
                {
                    k.decode("latin-1") if isinstance(k, bytes) else str(k): (
                        v.decode("latin-1") if isinstance(v, bytes) else str(v)
                    )
                    for k, v in (scope.get("headers", []) or [])
                }
            )
            logger.error(
                "unhandled exception on %s %s; sensitive headers redacted; headers=%s\n%s",
                scope.get("method"),
                scope.get("path"),
                safe_headers,
                tb,
            )
            if not response_started:
                body = (
                    b'{"detail":"Internal Server Error","error":'
                    + _json_str(scrub(str(exc)))
                    + b"}"
                )
                await send(
                    {
                        "type": "http.response.start",
                        "status": 500,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await send({"type": "http.response.body", "body": body})
            # do not re-raise: traceback already scrubbed + logged; no key leak


def _json_str(s: str) -> bytes:
    import json

    return json.dumps(s).encode("utf-8")


# aliases
RedactKeysMiddleware = RedactSensitiveHeadersMiddleware
SensitiveHeaderRedactionMiddleware = RedactSensitiveHeadersMiddleware


def add_redaction_middleware(app: Any) -> Any:
    """`app.add_middleware(...)` + install scrubbing log filter."""
    app.add_middleware(RedactSensitiveHeadersMiddleware)
    install_log_redaction()
    return app


def install_log_redaction(logger_name: str | None = None) -> RedactFilter:
    """Attach `RedactFilter` to the root (or named) logger + lastResort."""
    filt = RedactFilter()
    target = logging.getLogger(logger_name) if logger_name else logging.getLogger()
    target.addFilter(filt)
    for handler in target.handlers:
        handler.addFilter(filt)
    return filt
