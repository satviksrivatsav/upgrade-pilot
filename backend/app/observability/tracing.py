"""LangGraph pipeline spans + run correlation (spec §14 Task 9).

Built on `logfire.span`. Purely additive; **no routing/contract change**;
instrumentation failure is logged and **never breaks** a node/request/run;
**`asyncio.CancelledError` is re-raised, never swallowed**; cancellation +
error paths still close spans and emit (scrubbed) logs; attributes scrubbed
(`app.observability.scrub`); no secrets; no `run_id` requirement on metrics.

- `span(name, **attrs)` — **sync + async** context manager; never raises.
- `traced(name, **attrs)` — decorator (**sync + async**, `functools.wraps`);
  logs `logfire.exception` + re-raises `Exception`; logs cancellation +
  re-raises `asyncio.CancelledError`.
- `graph_node_span(node_name, state)` — `graph.node.<name>`; `run_id` from
  `state` when available.
- `traced_node(name, fn)` — wrap a LangGraph node once at registration;
  composes with `_timed_node` (`traced_node(name, _timed_node(name, fn))`);
  no routing change.
- `run_span(run_id, **attrs)` — `run` span; run-id correlation; nested spans
  (api → `_drive` → graph node → llm → provider); trace-context propagation.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
from collections.abc import Callable, Mapping
from typing import Any, Self, TypeVar

import logfire

from app.observability.scrub import scrub_attributes, scrub_text

__all__ = [
    "graph_node_span",
    "run_span",
    "span",
    "traced",
    "traced_node",
]

logger = logging.getLogger("app.observability.tracing")

F = TypeVar("F", bound=Callable[..., Any])

_KIND = "kind"


def _safe_log(action: str) -> None:
    """Log a scrubbed observability failure; never raise/swallow silently."""
    try:
        logger.error("observability: %s failed; continuing", action)  # no secrets
    except Exception:  # noqa: BLE001 - last-resort; nothing else to do
        return


def _safe_exception(name: str, exc: BaseException) -> None:
    """Guarded scrubbed `logfire.exception`; raw exception NOT rendered."""
    try:
        logfire.exception(
            "span.error",
            span_name=name,
            kind="error",
            error_type=type(exc).__name__,
            error=scrub_text(str(exc)),
            _exc_info=False,
        )
    except Exception:  # noqa: BLE001 - instrumentation never breaks a run
        _safe_log("exception")


def _safe_log_cancelled(name: str) -> None:
    """Guarded cancellation log; `asyncio.CancelledError` still propagates."""
    try:
        logfire.info(
            "span.cancelled",
            span_name=name,
            kind="cancelled",
            status="cancelled",
        )
    except Exception:  # noqa: BLE001
        _safe_log("cancelled")


def _is_cancelled(
    exc_type: type[BaseException] | None, exc: BaseException | None
) -> bool:
    if isinstance(exc, asyncio.CancelledError):
        return True
    return exc_type is not None and issubclass(exc_type, asyncio.CancelledError)


class _Span:
    """Guarded sync + async context manager wrapping `logfire.span`."""

    def __init__(self, name: str, attrs: dict[str, Any]) -> None:
        self._name = name
        self._attrs = attrs
        self._cm: Any = None

    def _start(self) -> None:
        try:
            cm = logfire.span(self._name, **scrub_attributes(self._attrs))
            cm.__enter__()
            self._cm = cm
        except Exception:  # noqa: BLE001 - instrumentation never breaks a run
            _safe_log("span_start")
            self._cm = None

    def _stop(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _tb: Any,
    ) -> bool:
        # error/cancellation logging (scrubbed; guarded); never swallows.
        try:
            if exc is not None:
                if _is_cancelled(exc_type, exc):
                    _safe_log_cancelled(self._name)
                else:
                    _safe_exception(self._name, exc)
        except Exception:  # noqa: BLE001
            _safe_log("span_error_log")
        # close span WITHOUT recording raw exception
        cm = self._cm
        self._cm = None
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                _safe_log("span_close")
        return False  # never suppress

    # sync protocol
    def __enter__(self) -> Self:
        self._start()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return self._stop(exc_type, exc, tb)

    # async protocol
    async def __aenter__(self) -> Self:
        self._start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return self._stop(exc_type, exc, tb)


def span(name: str, **attrs: Any) -> _Span:
    """Sync + async context manager; guarded `logfire.span`; never raises."""
    return _Span(name, dict(attrs))


def traced(name: str, **attrs: Any) -> Callable[[F], F]:
    """Decorator (sync + async, `functools.wraps`) wrapping `fn` in `span`."""

    def _decorator(fn: F) -> F:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
                with span(name, **attrs):
                    return await fn(*args, **kwargs)

            return _async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            with span(name, **attrs):
                return fn(*args, **kwargs)

        return _sync_wrapper  # type: ignore[return-value]

    return _decorator


def _run_id_of(state: Any) -> str | None:
    """Extract `run_id` from a LangGraph state (mapping or attribute)."""
    try:
        if isinstance(state, Mapping):
            value = state.get("run_id")
        else:
            value = getattr(state, "run_id", None)
    except Exception:  # noqa: BLE001 - never break a node
        return None
    if isinstance(value, str) and value:
        return value
    return None


def graph_node_span(node_name: str, state: Any) -> _Span:
    """`graph.node.<name>` span; `run_id` from `state` when available."""
    attrs: dict[str, Any] = {_KIND: "node", "node": node_name}
    run_id = _run_id_of(state)
    if run_id is not None:
        attrs["run_id"] = run_id
    return span(f"graph.node.{node_name}", **attrs)


def _state_of(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    if args:
        return args[0]
    return kwargs.get("state")


def traced_node(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a LangGraph node once at registration; `graph.node.<name>` span.

    Sync + async nodes; `functools.wraps`; no routing change; never swallows;
    `asyncio.CancelledError` re-raised; `run_id` from state when available.
    Composes with `_timed_node`: `traced_node(name, _timed_node(name, fn))`.
    """
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
            with graph_node_span(name, _state_of(args, kwargs)):
                return await fn(*args, **kwargs)

        return _async_wrapper

    @functools.wraps(fn)
    def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        with graph_node_span(name, _state_of(args, kwargs)):
            return fn(*args, **kwargs)

    return _sync_wrapper


def run_span(run_id: str, **attrs: Any) -> _Span:
    """`run` span; run-id correlation; sync + async CM; never raises."""
    return span("run", run_id=run_id, **attrs)
