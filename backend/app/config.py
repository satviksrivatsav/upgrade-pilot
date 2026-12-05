"""Environment-backed settings for the Upgrade Pilot service."""

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _env_str(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return default if value is None else int(value)


def _env_send_to_logfire(
    name: str, default: bool | Literal["if-token-present"]
) -> bool | Literal["if-token-present"]:
    value = os.environ.get(name)
    if value is None:
        return default
    norm = value.strip().lower()
    if norm == "if-token-present":
        return "if-token-present"
    return _env_bool(name, default if isinstance(default, bool) else True)


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean, got {value!r}")


def _env_path(name: str, default: str) -> Callable[[], Path]:
    return lambda: Path(_env_str(name, default))


@dataclass(frozen=True)
class Settings:
    """Service settings, read from the environment at construction time.

    Explicitly passed values win over environment variables; every field has a
    local-friendly default so the app works without configuration.
    """

    database_url: str = field(
        default_factory=lambda: _env_str(
            "DATABASE_URL", "sqlite+aiosqlite:///./upgrade-pilot.db"
        )
    )
    artifacts_root: Path = field(
        default_factory=_env_path("ARTIFACTS_ROOT", ".upgrade-pilot/artifacts")
    )
    tmp_root: Path = field(
        default_factory=_env_path(
            "TMP_ROOT", str(Path(tempfile.gettempdir()) / "upgrade-pilot-tmp")
        )
    )
    retry_budget: int = field(default_factory=lambda: _env_int("RETRY_BUDGET", 2))
    evidence_loop_budget: int = field(
        default_factory=lambda: _env_int("EVIDENCE_LOOP_BUDGET", 2)
    )
    c_strict: bool = field(default_factory=lambda: _env_bool("C_STRICT", False))
    add_tests: bool = field(default_factory=lambda: _env_bool("ADD_TESTS", False))
    llm_provider: str = field(default_factory=lambda: _env_str("LLM_PROVIDER", ""))
    llm_model: str = field(default_factory=lambda: _env_str("LLM_MODEL", ""))
    llm_base_url: str = field(default_factory=lambda: _env_str("LLM_BASE_URL", ""))
    # NOTE: no global LLM API key. BYOK per-request only (app.llm.ProviderConfig);
    # key is never read from a vendor-native env var nor stored in Settings.
    # --- Task 2 / spec §14: additive observability (Pydantic Logfire) ---
    # `LOGFIRE_TOKEN` is NOT a Settings field; read from env inside observability.
    logfire_enabled: bool = field(
        default_factory=lambda: _env_bool(
            "LOGFIRE_ENABLED", _env_bool("UPGRADE_PILOT_OBSERVABILITY_ENABLED", True)
        )
    )
    logfire_environment: str = field(
        default_factory=lambda: _env_str("LOGFIRE_ENVIRONMENT", "")
    )
    logfire_service_name: str = field(
        default_factory=lambda: _env_str("LOGFIRE_SERVICE_NAME", "upgrade-pilot")
    )
    logfire_service_version: str = field(
        default_factory=lambda: _env_str("LOGFIRE_SERVICE_VERSION", "")
    )
    logfire_send_to_logfire: bool | Literal["if-token-present"] = field(
        default_factory=lambda: _env_send_to_logfire(
            "LOGFIRE_SEND_TO_LOGFIRE", "if-token-present"
        )
    )
    logfire_console: bool = field(
        default_factory=lambda: _env_bool("LOGFIRE_CONSOLE", False)
    )
    llm_capture_payloads: bool = field(
        default_factory=lambda: _env_bool("UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS", False)
    )

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from the current environment."""
        return cls()
