"""Configure-once, scrubbed, offline-safe Logfire setup (spec §14).

`configure_observability(settings)` is called once at process startup before
any `instrument_*`. Everything is guarded: instrumentation/configuration
failure is **logged and never raised**; disabled or tokenless is a no-op;
no network is required. `LOGFIRE_TOKEN` is read from the environment *inside*
this module only — never stored on `Settings`/`app.state`, never logged.
`force_flush()`/`shutdown()` are guarded. Logs are scrubbed via
`app.llm.scrub` + `app.secrets.scrub` + Logfire `ScrubbingOptions`.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import logfire

from app.observability.scrub import scrub_text, scrubbing_options
from app.observability.settings import ObservabilitySettings

if TYPE_CHECKING:
    from app.config import Settings

__all__ = [
    "configure_observability",
    "force_flush",
    "install_fastapi_instrumentation",
    "scrubbing_options",
    "shutdown",
]

logger = logging.getLogger("app.observability")

# Process-wide configure-once guard. Capfire/tests reset explicitly; `force=True`
# re-configures. Not a secret; no token stored.
_configured: bool = False


def _safe(action: str, fn, *args, **kwargs):
    """Run `fn`; on any error log a scrubbed message, never raise/swallow."""
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - instrumentation never breaks a request/run
        _safe_log(action)
        return None


def _safe_log(action: str) -> None:
    """Log a *scrubbed* observability failure; never raise/swallow silently."""
    import sys
    import traceback

    try:
        exc_info = sys.exc_info()
        scrubbed_tb = ""
        if exc_info[1] is not None:
            scrubbed_tb = scrub_text("".join(traceback.format_exception(*exc_info)))
        logger.error(
            "observability: %s failed; continuing without Logfire %s",
            action,
            scrubbed_tb,
        )  # no raw exc_info; message already scrubbed; RedactFilter also active
    except Exception:  # noqa: BLE001 - last-resort; nothing else to do
        return


def _install_logging_handler() -> None:
    """Add `logfire.LogfireLoggingHandler` to root once (no duplicate handlers)."""
    root = logging.getLogger()
    if not any(isinstance(h, logfire.LogfireLoggingHandler) for h in root.handlers):
        root.addHandler(logfire.LogfireLoggingHandler())


def configure_observability(settings: Settings, *, force: bool = False) -> None:
    """Configure Logfire once; guarded; no-op when disabled/tokenless.

    `token = os.environ.get("LOGFIRE_TOKEN") or None` read here only.
    """
    global _configured
    try:
        obs = ObservabilitySettings.from_settings(settings)
    except Exception:  # noqa: BLE001
        _safe_log("settings")
        return
    if not obs.enabled:
        logger.debug("observability disabled; Logfire is a no-op")
        return
    if _configured and not force:
        return
    token = os.environ.get("LOGFIRE_TOKEN") or None
    try:
        logfire.configure(
            send_to_logfire=obs.send_to_logfire,
            token=token,
            service_name=obs.service_name,
            service_version=obs.service_version,
            environment=obs.environment,
            console=bool(obs.console) or False,
            scrubbing=scrubbing_options(),
            data_dir=str(obs.data_dir),
            metrics=logfire.MetricsOptions(),
            inspect_arguments=False,
        )
        _install_logging_handler()
        _configured = True
    except Exception:  # noqa: BLE001
        _safe_log("configure")


def install_fastapi_instrumentation(app, settings: Settings) -> None:
    """Configure-once then instrument FastAPI + add request-log middleware.

    `configure_observability(settings)` (idempotent) first, then
    `logfire.instrument_fastapi(app, capture_headers=False,
    excluded_urls="openapi.json,docs,redoc")`. `/health` is NOT excluded.
    Existing `add_redaction_middleware(app)` call site is untouched; we only
    *add* `RequestLogMiddleware`. Everything guarded `_safe` — never breaks
    app startup or a request. No header capture; root `RedactFilter` scrubs.
    """
    configure_observability(settings)
    _safe(
        "instrument_fastapi",
        logfire.instrument_fastapi,
        app,
        capture_headers=False,
        excluded_urls="openapi.json,docs,redoc",
    )
    try:
        from app.observability.middleware import RequestLogMiddleware

        app.add_middleware(RequestLogMiddleware)
    except Exception:  # noqa: BLE001 - instrumentation never breaks startup
        _safe_log("add_middleware")


def force_flush(timeout_millis: int = 3000) -> None:
    """Guarded `logfire.force_flush`; never raises."""
    _safe("force_flush", logfire.force_flush, timeout_millis)


def shutdown(timeout_millis: int = 30000) -> None:
    """Guarded `logfire.shutdown`; never raises."""
    _safe("shutdown", logfire.shutdown, timeout_millis)
