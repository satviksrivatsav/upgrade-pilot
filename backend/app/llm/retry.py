"""Retry with exponential backoff.

Core stays dependency-light: a small async/sync retry implemented locally.
``sleep`` is injectable for deterministic tests. Nothing is silent: the last
error is re-raised; callers see attempt counts.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

T = TypeVar("T")

DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_DELAY = 0.5
DEFAULT_FACTOR = 2.0
DEFAULT_MAX_DELAY = 30.0
DEFAULT_JITTER = 0.0

SleepAsync = Callable[[float], Awaitable[None]]
SleepSync = Callable[[float], None]


def backoff_delay(
    attempt: int,
    *,
    base: float = DEFAULT_BASE_DELAY,
    factor: float = DEFAULT_FACTOR,
    max_delay: float = DEFAULT_MAX_DELAY,
    jitter: float = DEFAULT_JITTER,
    rng: random.Random | None = None,
) -> float:
    """Delay before retry ``attempt`` (0-based): base * factor**attempt, capped.

    Optional full-jitter ``[0, delay]``. Deterministic when ``jitter=0``.
    """
    attempt = max(attempt, 0)
    delay = base * (factor**attempt)
    delay = min(delay, max_delay)
    if jitter > 0.0:
        r = rng or random
        delay = (
            r.uniform(0.0, delay * jitter) if jitter != 1.0 else r.uniform(0.0, delay)
        )
    return max(0.0, delay)


def _notify(observer: Any, method: str, **kwargs: Any) -> None:
    """Guarded observer notification; never raises; no-op when not supplied."""
    if observer is None:
        return
    fn = getattr(observer, method, None)
    if fn is None:
        return
    try:
        fn(**kwargs)
    except Exception:
        import logging

        logging.getLogger("app.llm.retry").exception(
            "retry observer %s failed; continuing", method
        )


def _should_retry(
    exc: BaseException,
    retryable: Callable[[BaseException], bool] | tuple[type[BaseException], ...] | None,
) -> bool:
    if retryable is None:
        return True
    if callable(retryable) and not isinstance(retryable, type):
        return bool(retryable(exc))
    if isinstance(retryable, tuple):
        return isinstance(exc, retryable)
    if isinstance(retryable, type):
        return isinstance(exc, retryable)
    return True


async def retry_async[T](
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_BASE_DELAY,
    factor: float = DEFAULT_FACTOR,
    max_delay: float = DEFAULT_MAX_DELAY,
    jitter: float = DEFAULT_JITTER,
    retryable: Callable[[BaseException], bool]
    | tuple[type[BaseException], ...]
    | None = None,
    sleep: SleepAsync | None = None,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
    observer: Any = None,
) -> T:
    """Run ``fn`` retrying up to ``max_retries`` times with backoff.

    Total attempts = 1 + max_retries. Re-raises the last error (never silent).
    ``sleep`` defaults to ``asyncio.sleep``; inject a no-op for tests.

    Optional ``observer`` hook (default ``None``; called only when supplied;
    default path identical; guarded — observer errors never break retry).
    Observer methods (all optional): ``attempt_started(attempt=...)``,
    ``attempt_failed(attempt=..., error=..., retryable=...)``,
    ``attempt_succeeded(attempt=...)``. ``asyncio.CancelledError`` not caught.
    """
    sleeper = sleep or asyncio.sleep
    last_exc: BaseException | None = None
    for attempt in range(max_retries + 1):
        _notify(observer, "attempt_started", attempt=attempt)
        try:
            result = await fn()
        except Exception as exc:
            last_exc = exc
            retry_now = attempt < max_retries and _should_retry(exc, retryable)
            _notify(
                observer,
                "attempt_failed",
                attempt=attempt,
                error=exc,
                retryable=retry_now,
            )
            if attempt >= max_retries or not retry_now:
                raise
            delay = backoff_delay(
                attempt,
                base=base_delay,
                factor=factor,
                max_delay=max_delay,
                jitter=jitter,
            )
            if on_retry is not None:
                on_retry(attempt, exc, delay)
            await sleeper(delay)
            continue
        _notify(observer, "attempt_succeeded", attempt=attempt)
        return result
    assert last_exc is not None  # pragma: no cover
    raise last_exc


# alias
retry_with_backoff = retry_async


def retry[T](
    fn: Callable[[], T],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_BASE_DELAY,
    factor: float = DEFAULT_FACTOR,
    max_delay: float = DEFAULT_MAX_DELAY,
    jitter: float = DEFAULT_JITTER,
    retryable: Callable[[BaseException], bool]
    | tuple[type[BaseException], ...]
    | None = None,
    sleep: SleepSync | None = None,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    """Synchronous variant of :func:`retry_async`."""
    sleeper = sleep or time.sleep
    last_exc: BaseException | None = None
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt >= max_retries or not _should_retry(exc, retryable):
                raise
            delay = backoff_delay(
                attempt,
                base=base_delay,
                factor=factor,
                max_delay=max_delay,
                jitter=jitter,
            )
            if on_retry is not None:
                on_retry(attempt, exc, delay)
            sleeper(delay)
    assert last_exc is not None  # pragma: no cover
    raise last_exc


def retry_kwargs(max_retries: int | None, **extra: Any) -> dict[str, Any]:
    """Build retry kwargs from optional config."""
    out: dict[str, Any] = dict(extra)
    if max_retries is not None:
        out["max_retries"] = max_retries
    return out
