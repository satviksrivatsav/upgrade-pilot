"""`ObservabilitySettings` — additive, offline-safe Logfire configuration.

Reads `app.config.Settings` (additive `logfire_*` / `llm_capture_payloads`
fields) plus `LOGFIRE_*` environment. `LOGFIRE_TOKEN` is **not** a field here;
it is read from the environment inside `app.observability.setup` only and never
stored, logged, or put on `app.state`. Frozen; explicit defaults; local no-op
when disabled or tokenless.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from app.config import Settings

SendToLogfire = bool | Literal["if-token-present"]

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off", ""})

__all__ = ["ObservabilitySettings", "SendToLogfire"]


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    norm = value.strip().lower()
    if norm in _TRUE:
        return True
    if norm in _FALSE:
        return False
    raise ValueError(f"{name} must be a boolean, got {value!r}")


def parse_send_to_logfire(value: object, default: SendToLogfire) -> SendToLogfire:
    """`if-token-present` passthrough; bools; `LOGFIRE_SEND_TO_LOGFIRE` env."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm == "if-token-present":
            return "if-token-present"
        if norm in _TRUE:
            return True
        if norm in _FALSE:
            return False
    return default


@dataclass(frozen=True)
class ObservabilitySettings:
    """Frozen observability config; no secrets; `send_to_logfire=False` in tests."""

    enabled: bool = True
    send_to_logfire: SendToLogfire = "if-token-present"
    environment: str | None = None
    service_name: str = "upgrade-pilot"
    service_version: str | None = None
    console: bool = False
    capture_payloads: bool = False
    data_dir: Path = Path(".logfire")

    @classmethod
    def from_settings(cls, settings: Settings) -> ObservabilitySettings:
        """Build from `app.config.Settings` + `LOGFIRE_*` environment."""
        enabled = getattr(settings, "logfire_enabled", None)
        if enabled is None:
            enabled = _env_bool(
                "LOGFIRE_ENABLED",
                _env_bool("UPGRADE_PILOT_OBSERVABILITY_ENABLED", True),
            )
        # `app.config.Settings` reads `LOGFIRE_SEND_TO_LOGFIRE` itself and
        # explicit args win over env; only fall back to env when no value is
        # present on `settings` at all (never re-read env over an explicit one).
        send = getattr(settings, "logfire_send_to_logfire", None)
        if send is None:
            send = os.environ.get("LOGFIRE_SEND_TO_LOGFIRE", "if-token-present")
        send = parse_send_to_logfire(send, "if-token-present")
        environment = getattr(settings, "logfire_environment", "") or None
        environment = os.environ.get("LOGFIRE_ENVIRONMENT", environment or "") or None
        service_name = (
            getattr(settings, "logfire_service_name", "")
            or os.environ.get("LOGFIRE_SERVICE_NAME", "")
            or "upgrade-pilot"
        )
        service_version = (
            getattr(settings, "logfire_service_version", "")
            or os.environ.get("LOGFIRE_SERVICE_VERSION", "")
            or None
        )
        console = bool(
            getattr(
                settings,
                "logfire_console",
                _env_bool("LOGFIRE_CONSOLE", False),
            )
        )
        capture_payloads = bool(
            getattr(
                settings,
                "llm_capture_payloads",
                _env_bool("UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS", False),
            )
        )
        data_dir = Path(os.environ.get("LOGFIRE_DATA_DIR", ".logfire"))
        return cls(
            enabled=bool(enabled),
            send_to_logfire=send,
            environment=environment,
            service_name=service_name,
            service_version=service_version,
            console=console,
            capture_payloads=capture_payloads,
            data_dir=data_dir,
        )
