"""Optional, offline-safe Pydantic Logfire observability layer (spec §14).

Purely additive: importing this package has no side effects, configures
nothing, and opens no network connection. Logfire is configured once at
process startup via :func:`app.observability.setup.configure_observability`;
when disabled or tokenless every hook is a guarded no-op.

Public surface is lazily re-exported (PEP 562) so `logfire` itself is only
imported on first attribute access, never at package import time.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ObservabilitySettings",
    "configure_observability",
    "force_flush",
    "log_event",
    "scrub_attributes",
    "scrubbing_options",
    "shutdown",
    "span",
    "traced",
]

_LAZY_ATTRS: dict[str, tuple[str, str]] = {
    "ObservabilitySettings": ("app.observability.settings", "ObservabilitySettings"),
    "configure_observability": ("app.observability.setup", "configure_observability"),
    "force_flush": ("app.observability.setup", "force_flush"),
    "shutdown": ("app.observability.setup", "shutdown"),
    "scrubbing_options": ("app.observability.scrub", "scrubbing_options"),
    "scrub_attributes": ("app.observability.scrub", "scrub_attributes"),
    "log_event": ("app.observability.api", "log_event"),
    "span": ("app.observability.tracing", "span"),
    "traced": ("app.observability.tracing", "traced"),
}


def __getattr__(name: str) -> Any:
    """Lazily resolve public attributes; unknown names raise `AttributeError`."""
    try:
        module_name, attr = _LAZY_ATTRS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    import importlib

    value = getattr(importlib.import_module(module_name), attr)
    globals()[name] = value
    return value
