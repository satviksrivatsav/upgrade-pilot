"""Secret scrubbing for observability attributes + Logfire `ScrubbingOptions`.

Builds on the locked scrubbing in `app.llm.scrub` + `app.secrets.scrub`
(Task 22 / §11); adds observability-specific key-name redaction and returns
Logfire `ScrubbingOptions` with extra secret-shape patterns. Pure; inputs are
never mutated; no secret is stored. BYOK key + `LOGFIRE_TOKEN` never reach
telemetry.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import logfire

from app.llm.scrub import REDACTED, scrub
from app.secrets.scrub import scrub as _secrets_scrub

__all__ = [
    "REDACTED",
    "SECRET_PATTERNS",
    "scrub_attributes",
    "scrub_text",
    "scrubbing_options",
]

# Regex fragments (case-insensitive applied at match time) covering secret
# shapes in attribute *names* and string *values*. Logfire scrubs its own
# defaults too; these are additive.
SECRET_PATTERNS: tuple[str, ...] = (
    # key-name suffixes: *_KEY, *_TOKEN, *_SECRET (matched case-insensitively)
    r"(?:^|[_\-.])key$",
    r"(?:^|[_\-.])key(?=[^a-z0-9]|$)",
    r"_key\b",
    r"(?:^|[_\-.])token$",
    r"(?:^|[_\-.])token\b",
    r"_token\b",
    r"(?:^|[_\-.])secret$",
    r"(?:^|[_\-.])secret\b",
    r"_secret\b",
    r"secret_key",
    # explicit sensitive header / field names
    r"authorization",
    r"proxy-authorization",
    r"x-api-key",
    r"x-llm-api-key",
    r"api[_-]key",
    r"apikey",
    r"password",
    r"passwd",
    r"passphrase",
    r"access[_-]token",
    r"refresh[_-]token",
    r"bearer\s+[A-Za-z0-9._\-+/=]+",
    r"LOGFIRE_TOKEN",
    # `.env` files
    r"\.env(?:\.[A-Za-z0-9_]+)?\b",
    # connection strings: scheme://user:pass@host... + creds in URL
    r"[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@",
    r"[a-z][a-z0-9+.\-]*://[^/\s@]*@",
    (
        r"(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|sqlite|mssql|oracle)"
        r"(\+[a-z0-9]+)?://"
    ),
)

_SENSITIVE_KEY = re.compile(
    r"(?i)(?:authorization|proxy-authorization|x-api-key|x-llm-api-key|api[_-]?key"
    r"|password|passwd|passphrase|secret|token|_key$|(?:^|_)key$|bearer)"
)


def scrub_text(text: str, secrets: list[str] | None = None) -> str:
    """Scrub known secret shapes + explicit secrets from a string."""
    out = scrub(str(text), secrets=secrets or [])
    out = _secrets_scrub(out, secrets=secrets or [])
    return out


def _is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key))


def _scrub_value(value: Any, secrets: list[str] | None) -> Any:
    if isinstance(value, str):
        return scrub_text(value, secrets)
    if isinstance(value, Mapping):
        return scrub_attributes(value, secrets=secrets)
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v, secrets) for v in value]
    if isinstance(value, (set, frozenset)):
        return [_scrub_value(v, secrets) for v in value]
    return value


def scrub_attributes(
    attributes: Mapping[str, Any] | None, *, secrets: list[str] | None = None
) -> dict[str, Any]:
    """Return a scrubbed *copy*; sensitive keys -> REDACTED; input untouched."""
    if not attributes:
        return {}
    out: dict[str, Any] = {}
    for key, value in attributes.items():
        name = str(key)
        if _is_sensitive_key(name):
            out[name] = REDACTED
        else:
            out[name] = _scrub_value(value, secrets)
    return out


def scrubbing_options() -> logfire.ScrubbingOptions:
    """Logfire `ScrubbingOptions` with additive secret-shape patterns."""
    return logfire.ScrubbingOptions(extra_patterns=list(SECRET_PATTERNS))
