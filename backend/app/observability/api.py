"""API-level structured logging (spec §14 Task 4).

`log_event(name, *, level="info", **attrs)` — structured kwargs only, **never
an f-string message**; scrubbed via `app.observability.scrub`; guarded so
instrumentation never breaks an endpoint. `observe_endpoint(route)` decorator
opens one `logfire.span("api.<route>")`, logs `api.request.start`, on success
`api.request.complete` with `status`, on `asyncio.CancelledError`
`api.request.cancelled` + re-raise, on `Exception` `logfire.exception` +
`api.request.failed` + re-raise. `asyncio.CancelledError` is never swallowed.
Step helpers for `_drive`, `_harvest`, `_build`. Semantic events + bounded
attributes (`run_id`, `repo_path`, `dep`, `from_version`, `to_version`,
`direction`, `gate`, `decision`, `status`, `kind`, ...); no secrets.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import logfire

from app.observability.scrub import scrub_attributes, scrub_text

__all__ = [
    "api_span",
    "build_log",
    "drive_log",
    "harvest_log",
    "log_event",
    "observe_endpoint",
]

logger = logging.getLogger("app.observability.api")

_LEVELS = {
    "info": "info",
    "warn": "warn",
    "warning": "warn",
    "error": "error",
    "exception": "exception",
}


def _safe_log(action: str) -> None:
    try:
        logger.error("observability: %s failed; continuing", action)  # no secrets
    except Exception:  # noqa: BLE001 - last-resort; nothing else to do
        return


def log_event(name: str, /, *, level: str = "info", **attrs: Any) -> None:
    """Structured log; `name` is the literal msg_template (no f-strings).

    Attributes scrubbed; unknown keys dropped by Logfire; never raises.
    """
    try:
        fn_name = _LEVELS.get(level.lower(), "info")
        fn = getattr(logfire, fn_name)
        fn(name, **scrub_attributes(attrs))
    except Exception:  # noqa: BLE001 - instrumentation never breaks a request
        _safe_log("log_event")


def _scrubbed(name: str, attrs: dict[str, Any]) -> dict[str, Any]:
    try:
        return scrub_attributes(attrs)
    except Exception:  # noqa: BLE001
        return {}


@contextlib.contextmanager
def api_span(route: str, **attrs: Any) -> Iterator[None]:
    """Guarded `logfire.span("api.<route>")`; never breaks the endpoint."""
    try:
        span = logfire.span(f"api.{route}", **_scrubbed(route, attrs))
    except Exception:  # noqa: BLE001
        _safe_log("span")
        yield
        return
    try:
        span.__enter__()
    except Exception:  # noqa: BLE001
        _safe_log("span")
        yield
        return
    try:
        yield
    except BaseException:
        # close WITHOUT recording raw exception; scrubbed logfire.exception
        # is emitted by the caller. re-raise (not swallowed).
        _safe_close(span)
        raise
    else:
        _safe_close(span)


def observe_endpoint(route: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator: span + start/outcome/failure logging; re-raises everything.

    Works for async endpoints; `functools.wraps` preserves signature so
    FastAPI dependency injection / response_model keep working. Instrumentation
    itself is guarded and can never break the endpoint.
    """

    def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        async def _wrapper(*args: Any, **kwargs: Any) -> Any:
            log_event("api.request.start", route=route)
            try:
                with api_span(route):
                    result = await fn(*args, **kwargs)
            except asyncio.CancelledError:
                # cancellation not swallowed; close span + log + re-raise
                log_event("api.request.cancelled", route=route, status="cancelled")
                raise
            except Exception:
                _safe_exception(route)
                log_event(
                    "api.request.failed", route=route, status="failed", kind="error"
                )
                raise
            log_event("api.request.complete", route=route, status="ok")
            return result

        return _wrapper

    return _decorator


def _safe_close(span: Any) -> None:
    try:
        span.__exit__(None, None, None)
    except Exception:  # noqa: BLE001
        _safe_log("span_close")


def _safe_exception(route: str) -> None:
    """`logfire.exception`, scrubbed; raw exception NOT rendered; never raises."""
    import sys

    try:
        exc = sys.exc_info()[1]
        msg = scrub_text(str(exc)) if exc is not None else ""
        logfire.exception(
            "api.request.failed",
            route=route,
            kind="error",
            error=msg,
            _exc_info=False,
        )
    except Exception:  # noqa: BLE001
        _safe_log("exception")


# --- step helpers for _drive / _harvest / _build -----------------------------
@contextlib.asynccontextmanager
async def drive_span(run_id: str, **attrs: Any) -> AsyncIterator[None]:
    """`drive.start` / `drive.end` + guarded span around `_drive`."""
    log_event("drive.start", run_id=run_id, **attrs)
    try:
        with api_span("drive", run_id=run_id, **attrs):
            yield
    except asyncio.CancelledError:
        log_event("run.cancelled", run_id=run_id, kind="cancelled", status="cancelled")
        raise
    except Exception:
        log_event("run.error", run_id=run_id, kind="error", status="error")
        raise
    finally:
        log_event("drive.end", run_id=run_id, **attrs)


def drive_log(name: str, run_id: str, **attrs: Any) -> None:
    """Guarded step log for `_drive` (drive.start/drive.end/...)."""
    log_event(name, run_id=run_id, **attrs)


def harvest_log(run_id: str, **attrs: Any) -> None:
    """`harvest` step (append events + persist report)."""
    log_event("harvest", run_id=run_id, **attrs)


def build_log(run_id: str, **attrs: Any) -> None:
    """`build` step (construct graph)."""
    log_event("build", run_id=run_id, **attrs)
