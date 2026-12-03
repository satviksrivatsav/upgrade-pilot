"""`scrub(text)` — remove secrets from text; pure, nothing persisted.

Reuses `app.llm.scrub` known-key + provider-token patterns, adds `.env` /
`*_KEY` / `*_TOKEN` / `*_SECRET` env forms, `key=value`/`key: value`, and
connection-string passwords. Known secret values from the environment are
redacted verbatim. Fail closed.
"""

from __future__ import annotations

import os
import re

# key=value / key: value where key contains key/token/secret/password/...
_KV_SECRET_RE = re.compile(
    r"(?i)\b([A-Za-z0-9_.\-]*"
    r"(?:key|token|secret|password|passwd|pwd|credential|private|auth)"
    r"[A-Za-z0-9_.\-]*)"
    r"(\s*[:=]\s*|\"\s*:\s*\")"
    r'("[^"]*"|\'[^\']*\'|[^\s,;}\)]+)'
)

# `.env` / env-style line: KEY=VALUE (or KEY: value); secret-ish UPPER name
_ENV_LINE_RE = re.compile(
    r"(?im)^(\s*(?:export\s+)?[A-Z][A-Z0-9_]*"
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|CREDENTIAL|PRIVATE|AUTH)[A-Z0-9_]*"
    r"\s*[:=]\s*)(.+)$"
)

# connection string `scheme://user:pass@host...` -> redact userinfo password
_CONNECTION_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^\s/@:]*):([^\s/@]+)@")

REDACTED = "***REDACTED***"

# common provider token shapes (mirror app.llm.scrub; app.secrets is standalone)
_PROVIDER_KEY_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_\-]{8,}"
    r"|sk-or-[A-Za-z0-9_\-]{8,}"
    r"|sk-ant-[A-Za-z0-9_\-]{8,}"
    r"|sk-proj-[A-Za-z0-9_\-]{8,}"
    r"|AIza[0-9A-Za-z_\-]{10,}"
    r"|ya29\.[0-9A-Za-z_\-]+"
    r"|gsk_[A-Za-z0-9_\-]{8,}"
    r"|xai-[A-Za-z0-9_\-]{8,}"
    r"|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)"
)
_PROVIDER_BEARER_RE = re.compile(r"(?i)(Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{4,}")


_SECRET_NAME_PARTS = (
    "key",
    "token",
    "secret",
    "password",
    "passwd",
    "pwd",
    "credential",
    "private",
    "auth",
    "session",
)


def _is_secret_name(name: str) -> bool:
    n = name.lower()
    return any(part in n for part in _SECRET_NAME_PARTS)


def _known_env_secrets() -> list[str]:
    vals: list[str] = []
    for k, v in os.environ.items():
        if _is_secret_name(k) and v and len(v) >= 4:
            vals.append(v)
    return vals


def scrub(text: str, secrets: list[str] | None = None) -> str:
    """Return `text` with secrets redacted; pure, nothing written to disk."""
    if not isinstance(text, str):
        return text
    known = list(secrets or []) + _known_env_secrets()
    out = text
    # redact known secret values verbatim (app.secrets standalone; app.llm scrub separately)
    for k in known:
        if k and len(k) >= 1 and k in out:
            out = out.replace(k, REDACTED)
    out = _PROVIDER_KEY_RE.sub(REDACTED, out)
    out = _PROVIDER_BEARER_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", out)
    out = _CONNECTION_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}:{REDACTED}@", out)
    out = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _ENV_LINE_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    return out
