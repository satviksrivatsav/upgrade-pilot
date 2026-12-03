"""Safe scoped subprocess environment.

Child processes inherit a copy of the environment with secret-named keys
removed (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*PASSWORD*`, provider API keys, …).
`extra` is merged after sanitization. `os.environ` is never mutated; no secret
is passed to children. Fail closed.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from app.secrets.scrub import _CONNECTION_RE, _is_secret_name

# explicit provider secret keys (substring match on lowercased name already
# covers these; kept for clarity / fail-closed)
_EXPLICIT_DROP = {
    "openai_api_key",
    "anthropic_api_key",
    "google_api_key",
    "google_genai_api_key",
    "llm_api_key",
    "aws_secret_access_key",
    "aws_session_token",
    "gh_token",
    "github_token",
    "git_askpass",
    "ssh_passphrase",
}


def safe_subprocess_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Sanitized environment for subprocess.run; secret-named keys removed."""
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        kl = k.lower()
        if kl in _EXPLICIT_DROP or _is_secret_name(kl):
            continue
        if not isinstance(v, str):
            continue
        if _CONNECTION_RE.search(v):
            continue
        env[k] = v
    if extra:
        for k, v in extra.items():
            # fail closed: re-sanitize; never re-add a secret-named key/value
            kl = k.lower()
            if kl in _EXPLICIT_DROP or _is_secret_name(kl):
                continue
            if not isinstance(v, str):
                continue
            if _CONNECTION_RE.search(v):
                continue
            env[k] = v
    return env
