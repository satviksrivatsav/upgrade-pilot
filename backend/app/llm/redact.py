"""Redaction of sensitive headers and key material.

Used by ASGI middleware to keep keys out of access logs and exception
tracebacks. Originals are never mutated; a redacted copy is returned.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.llm.scrub import REDACTED, scrub
from app.secrets.scrub import scrub as _secrets_scrub

SENSITIVE_HEADERS: tuple[str, ...] = (
    "Authorization",
    "X-Api-Key",
    "X-API-KEY",
    "Proxy-Authorization",
    "Cookie",
    "Set-Cookie",
    "X-Auth-Token",
    "Api-Key",
    "Openai-Api-Key",
    "Anthropic-Api-Key",
    "X-Goog-Api-Key",
)

_SENSITIVE_LOWER = frozenset(h.lower() for h in SENSITIVE_HEADERS)
REDACTED_HEADER_VALUE = REDACTED


def _is_sensitive(name: str) -> bool:
    low = name.lower()
    return (
        low in _SENSITIVE_LOWER
        or "api-key" in low
        or "apikey" in low
        or "authorization" in low
        or low.endswith("-key")
        or "secret" in low
        or "token" in low
    )


def redact_headers(headers: Mapping[str, str] | Any) -> dict[str, str]:
    """Return a copy of headers with sensitive values replaced.

    Handles a plain mapping, an ASGI raw header list, or any object exposing
    ``.items()``. Original is untouched.
    """
    out: dict[str, str] = {}
    items: list[tuple[str, str]]
    if hasattr(headers, "raw"):  # starlette Headers
        items = [
            (k.decode("latin-1"), v.decode("latin-1"))
            for k, v in headers.raw  # type: ignore[attr-defined]
        ]
    elif (
        isinstance(headers, (list, tuple))
        and headers
        and isinstance(headers[0], (list, tuple))
    ):
        items = []
        for pair in headers:  # type: ignore[union-attr]
            k, v = pair
            if isinstance(k, bytes):
                k = k.decode("latin-1")
            if isinstance(v, bytes):
                v = v.decode("latin-1")
            items.append((k, v))
    elif hasattr(headers, "items"):
        items = [(str(k), str(v)) for k, v in headers.items()]  # type: ignore[union-attr]
    else:
        items = [(str(k), str(v)) for k, v in dict(headers).items()]  # type: ignore[arg-type]

    for name, value in items:
        out[name] = REDACTED_HEADER_VALUE if _is_sensitive(name) else value
    return out


def redact(value: Any) -> Any:
    """Redact sensitive headers + scrub secrets anywhere in ``value``."""
    if isinstance(value, Mapping) and any(_is_sensitive(str(k)) for k in value):
        return {
            k: (REDACTED_HEADER_VALUE if _is_sensitive(str(k)) else redact(v))
            for k, v in value.items()
        }
    out = scrub(value)
    # Task 22: app.secrets.scrub applied to logs (`.env`, *_KEY/_TOKEN/_SECRET, conn strings)
    if isinstance(out, str):
        out = _secrets_scrub(out)
    return out
