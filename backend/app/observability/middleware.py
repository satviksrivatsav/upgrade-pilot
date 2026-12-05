"""Pure-ASGI observability middleware (spec §14).

`RequestLogMiddleware` emits `http.request.start` / `http.request.complete`
(method / route / status) and on exception `logfire.exception` + re-raise; it
skips non-HTTP scopes (WebSocket) and is **SSE-safe** (never buffers; observes
`send` pass-through). `HttpMetricsMiddleware` (Task 5) records low-cardinality
HTTP metrics. Every emission is guarded — instrumentation never breaks a
request. No header value, secret, or raw payload is logged; scrubbed attributes
only; root `RedactFilter` still scrubs.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Iterator, MutableMapping, Sequence
from typing import Any

import logfire

from app.observability.scrub import scrub_attributes, scrub_text
from app.observability.tracing import span

__all__ = ["HttpMetricsMiddleware", "RequestLogMiddleware", "subprocess_span"]

logger = logging.getLogger("app.observability.middleware")

# ASGI types
Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

HTTP_ROUTE_UNMATCHED = "unmatched"


def _safe(action: str, fn, *args, **kwargs):
    """Run `fn`; on any error log a scrubbed message, never raise/swallow."""
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - instrumentation never breaks a request
        _safe_log(action)
        return None


def _safe_log(action: str) -> None:
    try:
        logger.error("observability: %s failed; continuing", action)  # no secrets
    except Exception:  # noqa: BLE001 - last-resort; nothing else to do
        return


def _route_of(scope: Scope, fallback: str) -> str:
    """Matched route template (`scope['route'].path`); fallback `unmatched`/path."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        return path
    return fallback or HTTP_ROUTE_UNMATCHED


def _emit(name: str, **attrs: Any) -> None:
    """Guarded `logfire.info` with scrubbed attributes; never an f-string msg."""
    _safe("log", logfire.info, name, **scrub_attributes(attrs))


class RequestLogMiddleware:
    """Pure-ASGI request logger. Skip non-HTTP; SSE-safe; never breaks request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method") or "")
        path = str(scope.get("path") or "")
        route_start = _route_of(scope, path)
        status_code: int | None = None

        async def send_wrapper(message: MutableMapping[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status = message.get("status")
                if isinstance(status, int):
                    status_code = status
            await send(message)

        _emit("http.request.start", method=method, route=route_start, path=path)
        try:
            await self.app(scope, receive, send_wrapper)
        except asyncio.CancelledError:
            # cancellation is not swallowed; re-raise (spans closed by OTel)
            raise
        except Exception:
            _safe(
                "exception",
                logfire.exception,
                "http.request.error",
                **scrub_attributes(
                    {"method": method, "route": _route_of(scope, path), "path": path}
                ),
            )
            raise
        _emit(
            "http.request.complete",
            method=method,
            route=_route_of(scope, path),
            path=path,
            status=status_code,
        )


class _SubprocessRec:
    """Mutable handle for the subprocess exit code (set inside the `with`)."""

    def __init__(self) -> None:
        self.returncode: int | None = None


def _scrub_argv(argv: Sequence[str]) -> list[str]:
    """Scrubbed argv (secret shapes redacted); never raises; env not logged."""
    out: list[str] = []
    for a in argv:
        try:
            out.append(scrub_text(str(a)))
        except Exception:  # noqa: BLE001
            out.append("<unscrubbed>")
    return out


@contextlib.contextmanager
def subprocess_span(
    tool: str, argv: Sequence[str], **attrs: Any
) -> Iterator[_SubprocessRec]:
    """Guarded `subprocess` span + `subprocess.start`/`subprocess.complete`.

    Task 10 / spec §14. Scrubbed argv; records return code + duration; **no
    env values / secrets**; `safe_subprocess_env` (caller) unchanged; never
    raises; `asyncio.CancelledError`/`Exception` re-raised (span closed +
    scrubbed log by `app.observability.tracing.span`).
    """
    rec = _SubprocessRec()
    scrubbed_argv = _scrub_argv(argv)
    scrubbed_attrs = _safe("scrub_attrs", scrub_attributes, attrs) or {}
    start = time.perf_counter()
    _emit("subprocess.start", tool=tool, argv=scrubbed_argv, **scrubbed_attrs)
    with span("subprocess", tool=tool, argv=scrubbed_argv, **scrubbed_attrs):
        try:
            yield rec
        finally:
            duration = time.perf_counter() - start
            _emit(
                "subprocess.complete",
                tool=tool,
                argv=scrubbed_argv,
                returncode=rec.returncode,
                duration=duration,
                **scrubbed_attrs,
            )


class HttpMetricsMiddleware:
    """Pure-ASGI HTTP metrics (Task 5). Skip non-HTTP; never swallows.

    Measures duration with `time.perf_counter`, reads the matched template
    from `scope["route"].path` (fallback `"unmatched"`), increments
    `upgrade_pilot.http.server.requests`, records `.duration`, increments
    `.errors` on 5xx/exception, adjusts `.in_flight` around the call.
    Low-cardinality attrs only. Guarded `_safe`; exceptions re-raised, never
    swallowed; `asyncio.CancelledError` not swallowed. SSE-safe (no buffering).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        from app.observability.metrics import _set_in_flight_delta, record_http_request

        method = str(scope.get("method") or "")
        status_code: int | None = None
        error_type: str | None = None

        async def send_wrapper(message: MutableMapping[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status = message.get("status")
                if isinstance(status, int):
                    status_code = status
            await send(message)

        _safe("http.in_flight", _set_in_flight_delta, +1)
        start = _perf_counter()
        try:
            await self.app(scope, receive, send_wrapper)
        except asyncio.CancelledError:
            error_type = "cancelled"
            raise
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            duration = _perf_counter() - start
            route = _route_of(scope, HTTP_ROUTE_UNMATCHED)
            effective_status = status_code
            if error_type is not None and effective_status is None:
                effective_status = 500
            _safe(
                "http.metrics",
                record_http_request,
                method,
                route,
                effective_status,
                duration,
                error_type,
            )
            _safe("http.in_flight", _set_in_flight_delta, -1)


def _perf_counter() -> float:
    import time

    return time.perf_counter()
