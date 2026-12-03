"""`scrub(text)` — remove secrets from text; pure, nothing persisted.

`.env`, `*_KEY`/`*_TOKEN`/`*_SECRET`, passwords, provider tokens, connection
strings; known secret values from the environment redacted verbatim; JSON
documents scrubbed structurally and remain valid. Standalone (no app.llm
dependency). Fail closed. `app.llm.scrub` reuses these patterns for prompts.
"""

from __future__ import annotations

import json
import os
import re

REDACTED = "***REDACTED***"

# key=value / key: value where key contains key/token/secret/password/...
# value excludes quotes/separators so surrounding JSON/quoting stays intact.
_KV_SECRET_RE = re.compile(
    r"(?i)\b([A-Za-z0-9_.\-]*"
    r"(?:key|token|secret|password|passwd|credential|private|authorization)"
    r"[A-Za-z0-9_.\-]*)"
    r"(\s*[:=]\s*|\"\s*:\s*\")"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]\"']+)"
)

# `.env` / env-style line: KEY=VALUE (or KEY: value); secret-ish UPPER name
_ENV_LINE_RE = re.compile(
    r"(?im)^(\s*(?:export\s+)?[A-Z][A-Z0-9_]*"
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE|AUTHORIZATION)[A-Z0-9_]*"
    r"\s*[:=]\s*)(.+)$"
)

# connection string `scheme://user:pass@host...` -> redact userinfo password
_CONNECTION_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^\s/@:]*):([^\s/@]+)@")

# common provider token shapes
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

_SECRET_EXACT = frozenset(
    {
        "key",
        "token",
        "secret",
        "password",
        "passwd",
        "passphrase",
        "credential",
        "credentials",
        "api_key",
        "apikey",
        "secret_key",
        "private_key",
        "access_token",
        "refresh_token",
        "auth_token",
        "session_token",
        "client_secret",
        "private",
        "authorization",
    }
)
_SECRET_SUFFIXES = (
    "_key",
    "_token",
    "_secret",
    "_password",
    "_passwd",
    "_pwd",
    "_credential",
    "_credentials",
    "_passphrase",
    "_api_key",
    "_secret_key",
    "_private_key",
    "_access_token",
    "_refresh_token",
    "_auth_token",
    "_session_token",
    "_client_secret",
)
_SECRET_SUBSTR = (
    "api_key",
    "apikey",
    "secret_key",
    "private_key",
    "access_token",
    "refresh_token",
    "auth_token",
    "client_secret",
    "secret_access_key",
)


def _is_secret_name(name: str) -> bool:
    """Secret-named env/key? `*_KEY`/`*_TOKEN`/`*_SECRET`, passwords; not `PWD`."""
    n = name.lower().strip()
    if not n:
        return False
    if n in _SECRET_EXACT:
        return True
    if any(n.endswith(sfx) for sfx in _SECRET_SUFFIXES):
        return True
    if any(sub in n for sub in _SECRET_SUBSTR):
        return True
    # `*_KEY`,`*_TOKEN`,`*_SECRET` exactly at start after a separator
    return bool(
        re.search(r"(?:^|[_\-.])(key|token|secret|password|passwd|passphrase)$", n)
    )


def _known_env_secrets() -> list[str]:
    vals: list[str] = []
    for k, v in os.environ.items():
        if _is_secret_name(k) and v and len(v) >= 4:
            vals.append(v)
    return vals


def _scrub_regex(s: str) -> str:
    out = _PROVIDER_KEY_RE.sub(REDACTED, s)
    out = _PROVIDER_BEARER_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", out)
    out = _CONNECTION_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}:{REDACTED}@", out)
    out = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _ENV_LINE_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    return out


def _scrub_json(obj: object) -> object:
    if isinstance(obj, str):
        return _scrub_regex(obj)
    if isinstance(obj, dict):
        return {
            k: (REDACTED if _is_secret_name(str(k)) else _scrub_json(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_scrub_json(v) for v in obj]
    return obj


def scrub(text: str, secrets: list[str] | None = None) -> str:
    """Return `text` with secrets redacted; pure, nothing written to disk.

    Known secret values verbatim; provider shapes; `.env`; `*_KEY`/`*_TOKEN`/
    `*_SECRET`; connection strings; **JSON-aware** (valid JSON stays valid).
    """
    if not isinstance(text, str):
        return text
    known = sorted({*(secrets or []), *_known_env_secrets()}, key=len, reverse=True)
    out = text
    for k in known:
        if k and k in out:
            out = out.replace(k, REDACTED)
    stripped = out.strip()
    if stripped[:1] in ("{", "["):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            return json.dumps(_scrub_json(parsed), ensure_ascii=False)
    return _scrub_regex(out)
