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

import importlib.util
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
    "install_instrumentors",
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


# Task 10 / spec §14: guarded OTel instrumentors. No-op when disabled; no
# double-instrumentation; instrumentation failure logged, never raised.
_installed_instrumentors: set[str] = set()

# native vendor instrumentors: only when the client module is importable.
_NATIVE_INSTRUMENTORS: tuple[tuple[str, str, str], ...] = (
    ("openai", "instrument_openai", "native_openai"),
    ("anthropic", "instrument_anthropic", "native_anthropic"),
    ("google.genai", "instrument_google_genai", "native_google_genai"),
)

_LANGSMITH_MIN_VERSION = "0.4.25"


def _find_spec(module: str) -> bool:
    """`importlib.util.find_spec`; never raises."""
    try:
        return importlib.util.find_spec(module) is not None
    except Exception:  # noqa: BLE001 - instrumentation never breaks startup
        return False


def _once(key: str) -> bool:
    """Mark `key` installed; return True the first time only."""
    if key in _installed_instrumentors:
        return False
    _installed_instrumentors.add(key)
    return True


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _store_engine(store: object) -> object | None:
    """Best-effort SQLAlchemy engine off a `RunStore` (or compatible)."""
    if store is None:
        return None
    for attr in ("_engine", "engine", "sync_engine"):
        engine = getattr(store, attr, None)
        if engine is not None:
            return engine
    return None


def _version_at_least(package: str, minimum: str) -> bool:
    try:
        from importlib.metadata import version

        from packaging.version import Version

        return Version(version(package)) >= Version(minimum)
    except Exception:  # noqa: BLE001
        return False


def _install_langsmith_bridge() -> bool:
    """Optional LangSmith OTel bridge; no-op unless enabled + installed.

    Only when `langsmith>=0.4.25` is importable AND `LANGSMITH_TRACING=true`
    + `LANGSMITH_OTEL_ENABLED=true` + `LANGSMITH_OTEL_ONLY=true`. LangSmith
    reads those envs itself; nothing extra is called. There is **no**
    `instrument_langchain` in logfire 6.1.0; the manual `app.llm` layer stays
    authoritative. Guarded; never raises; no secrets.
    """
    try:
        if os.environ.get("LANGSMITH_TRACING", "").strip().lower() != "true":
            return False
        if os.environ.get("LANGSMITH_OTEL_ENABLED", "").strip().lower() != "true":
            return False
        if os.environ.get("LANGSMITH_OTEL_ONLY", "").strip().lower() != "true":
            return False
        if not _find_spec("langsmith"):
            return False
        if not _version_at_least("langsmith", _LANGSMITH_MIN_VERSION):
            return False
        _once("langsmith")
        return True
    except Exception:  # noqa: BLE001
        _safe_log("langsmith_bridge")
        return False


def install_instrumentors(app, *, store, settings) -> None:
    """Guarded additive OTel instrumentation (Task 10 / spec §14).

    `instrument_httpx()`; `instrument_sqlalchemy(engine=<store engine>)`;
    optional `instrument_pydantic`/`instrument_system_metrics` when enabled;
    optional native `instrument_openai`/`instrument_anthropic`/
    `instrument_google_genai` only when `importlib.util.find_spec` finds the
    client; optional LangSmith OTel bridge. Every call wrapped `_safe`
    (logged, never raised); no-op when disabled; **no double-instrumentation**;
    **no `instrument_langchain`**; manual `app.llm` layer authoritative; no
    secrets. `app` accepted for call-site symmetry.
    """
    try:
        obs = ObservabilitySettings.from_settings(settings)  # type: ignore[arg-type]
        if not obs.enabled:
            return
    except Exception:  # noqa: BLE001 - never break startup
        # fall through: still attempt guarded instrumentation? no — no-op.
        _safe_log("instrumentors_settings")
        return

    if _once("httpx"):
        _safe("instrument_httpx", logfire.instrument_httpx)

    engine = _safe("store_engine", _store_engine, store)
    if engine is not None and _once("sqlalchemy"):
        _safe("instrument_sqlalchemy", logfire.instrument_sqlalchemy, engine=engine)

    if _env_flag("UPGRADE_PILOT_INSTRUMENT_PYDANTIC") and _once("pydantic"):
        _safe("instrument_pydantic", logfire.instrument_pydantic)

    if _env_flag("UPGRADE_PILOT_INSTRUMENT_SYSTEM_METRICS") and _once("system_metrics"):
        _safe("instrument_system_metrics", logfire.instrument_system_metrics)

    for module, fn_name, key in _NATIVE_INSTRUMENTORS:
        if not _find_spec(module):
            continue
        if not _once(key):
            continue
        fn = getattr(logfire, fn_name, None)
        if fn is None:
            continue
        _safe(fn_name, fn)

    _safe("langsmith_bridge", _install_langsmith_bridge)


def force_flush(timeout_millis: int = 3000) -> None:
    """Guarded `logfire.force_flush`; never raises."""
    _safe("force_flush", logfire.force_flush, timeout_millis)


def shutdown(timeout_millis: int = 30000) -> None:
    """Guarded `logfire.shutdown`; never raises."""
    _safe("shutdown", logfire.shutdown, timeout_millis)
