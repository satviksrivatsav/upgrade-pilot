"""Secrets scrubbing.

A scrubbing hook applied to prompts, artifacts and logs. Secrets are removed
in place with a stable placeholder; nothing is ever written to disk and no
secret is stored globally. Regexes catch common key shapes; an explicit
``secrets`` list removes known values verbatim. ``scrub`` is pure.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

REDACTED = "***REDACTED***"
IDENTITY_REDACTED = "***MODEL***"

# --- known provider key shapes -------------------------------------------
_KEY_PATTERNS: tuple[re.Pattern[str], ...] = (
    # OpenAI / OpenRouter / many OpenAI-compatible keys
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bsk-or-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}\b"),  # Anthropic
    re.compile(r"\bsk-proj-[A-Za-z0-9_\-]{8,}\b"),
    # Google API keys
    re.compile(r"\bAIza[0-9A-Za-z_\-]{10,}\b"),
    re.compile(r"\bya29\.[0-9A-Za-z_\-]+\b"),  # Google OAuth access token
    # Groq / Together / DeepSeek style
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bxai-[A-Za-z0-9_\-]{8,}\b"),
    # Bearer / basic auth tokens
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{4,}"),
    re.compile(r"(?i)\bBasic\s+[A-Za-z0-9._\-+/=]{4,}"),
    # JWTs
    re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b"),
)

# --- key=value / header / json forms -------------------------------------
_KV_SENSITIVE = (
    "api_key",
    "apikey",
    "api-key",
    "x-api-key",
    "x_api_key",
    "authorization",
    "proxy-authorization",
    "openai_api_key",
    "anthropic_api_key",
    "google_api_key",
    "google_genai_api_key",
    "openai-api-key",
    "secret",
    "secret_key",
    "access_token",
    "refresh_token",
    "token",
    "password",
    "passwd",
    "client_secret",
    "private_key",
    "llm_api_key",
)

_KV_RE = re.compile(
    r"(?i)\b(" + "|".join(re.escape(k) for k in _KV_SENSITIVE) + r")\b"
    r"(\s*[:=]\s*|\"\s*:\s*|\s+\"\s*:\s*\")"  # separator
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\)]+)",  # value
)

_ENV_RE = re.compile(
    r"(?im)^(\s*(?:"
    + "|".join(re.escape(k.upper()) for k in _KV_SENSITIVE)
    + r")\s*=\s*)(.+)$"
)

_HEADER_RE = re.compile(
    r"(?im)^(\s*(?:Authorization|X-Api-Key|X-API-KEY|Proxy-Authorization|Cookie|Set-Cookie)\s*:\s*)(.+)$"
)


def _scrub_str(text: str, secrets: Iterable[str]) -> str:
    out = text
    # Task 22: known env secrets (app.secrets) + caller knowns; longest-first
    from app.secrets.scrub import _known_env_secrets

    known = list(secrets) + _known_env_secrets()
    for secret in sorted(set(known), key=len, reverse=True):
        if secret and isinstance(secret, str) and secret in out:
            out = out.replace(secret, REDACTED)
    for pattern in _KEY_PATTERNS:
        out = pattern.sub(REDACTED, out)
    out = _KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _ENV_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    out = _HEADER_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    # Task 22: app.secrets scrub applied to LLM prompts (.env, *_KEY/_TOKEN/_SECRET, conn strings)
    from app.secrets.scrub import (
        _CONNECTION_RE,
        _ENV_LINE_RE,
        _KV_SECRET_RE,
        _PROVIDER_KEY_RE,
    )

    out = _PROVIDER_KEY_RE.sub(REDACTED, out)
    out = _CONNECTION_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}:{REDACTED}@", out)
    out = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _ENV_LINE_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    return out


def scrub(
    value: Any,
    secrets: Iterable[str] | None = None,
    *,
    extra_secrets: Iterable[str] | None = None,
) -> Any:
    """Return a copy of ``value`` with secrets removed.

    Works on strings, mappings and iterables; non-string scalars are returned
    unchanged. ``secrets`` / ``extra_secrets`` are known values to redact
    verbatim. No secret is persisted and nothing is written to disk.
    """
    known: list[str] = []
    if secrets:
        known.extend(secrets)
    if extra_secrets:
        known.extend(extra_secrets)

    if isinstance(value, str):
        return _scrub_str(value, known)
    if isinstance(value, Mapping):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            key_l = str(k).lower()
            if key_l in _KV_SENSITIVE or any(
                s in key_l
                for s in (
                    "api_key",
                    "apikey",
                    "secret",
                    "token",
                    "password",
                    "authorization",
                    "key",
                )
            ):
                out[k] = REDACTED if v is not None else v
            else:
                out[k] = scrub(v, known)
        return out
    if isinstance(value, (list, tuple, set)):
        scrubbed = [scrub(v, known) for v in value]
        if isinstance(value, tuple):
            return tuple(scrubbed)
        if isinstance(value, set):
            return set(scrubbed)
        return scrubbed
    return value


def scrub_secrets(text: str, secrets: Iterable[str] | None = None) -> str:
    """Scrub a string; explicit known secrets removed verbatim."""
    return _scrub_str(text, secrets or ())


def scrub_identity(
    text: str,
    *,
    model: Any | None = None,
    model_names: Iterable[str] | None = None,
    provider_names: Iterable[str] | None = None,
) -> str:
    """Remove model/provider identity from app output text.

    No model identity leakage: literal model ids / provider names found on the
    model object (or passed in) are redacted. Output carries no metadata.
    """
    names: list[str] = []
    if model_names:
        names.extend(str(n) for n in model_names if n)
    if provider_names:
        names.extend(str(n) for n in provider_names if n)
    if model is not None:
        for attr in (
            "model_name",
            "model",
            "model_id",
            "name",
            "provider",
            "provider_name",
            "openai_api_base",
            "base_url",
        ):
            v = getattr(model, attr, None)
            if isinstance(v, str) and v:
                names.append(v)
    out = text
    for name in sorted(set(names), key=len, reverse=True):
        if name and name.lower() in out.lower():
            out = re.sub(re.escape(name), IDENTITY_REDACTED, out, flags=re.IGNORECASE)
    return out


def scrub_message(message: Any, secrets: Iterable[str] | None = None) -> Any:
    """Scrub a message, preserving type/role; content + kwargs scrubbed.

    Works on langchain_core `BaseMessage` (returns a copy; original untouched)
    and on plain dicts/strings. No secret reaches the model.
    """
    known = list(secrets or [])
    try:
        from langchain_core.messages import BaseMessage
    except ImportError:  # pragma: no cover - langchain-core is a hard dep
        BaseMessage = ()  # type: ignore[assignment]
    if BaseMessage and isinstance(message, BaseMessage):
        content = scrub(message.content, known)
        additional = scrub(getattr(message, "additional_kwargs", {}) or {}, known)
        update: dict[str, Any] = {"content": content, "additional_kwargs": additional}
        model_copy = getattr(message, "model_copy", None)
        if callable(model_copy):
            return model_copy(update=update)
        return message
    return scrub(message, known)


def scrub_messages(messages: Any, secrets: Iterable[str] | None = None) -> Any:
    """Scrub every message in a sequence (or a single message/string)."""
    known = list(secrets or [])
    if isinstance(messages, (list, tuple)):
        scrubbed = [scrub_message(m, known) for m in messages]
        return tuple(scrubbed) if isinstance(messages, tuple) else scrubbed
    return scrub_message(messages, known)


# scrub registered secrets hook (Task 22 reuses this name)
scrub_hook = scrub
