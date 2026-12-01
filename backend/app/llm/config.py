"""Per-request BYOK provider configuration + non-secret operator defaults.

No global keys: ``api_key`` comes from the request only and is never read from
a vendor-native environment variable. Only non-secret operator defaults
(``LLM_PROVIDER`` / ``LLM_MODEL`` / ``LLM_BASE_URL`` + per-agent
``LLM_MODEL_<AGENT>``) are read from the environment, by ``app.config``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.config import Settings

DEFAULT_DUMMY_API_KEY = "not-needed"
DEFAULT_PROVIDER = "openai"

# Native Big Three provider names (tier 1 when no custom base_url).
NATIVE_PROVIDERS: frozenset[str] = frozenset(
    {"openai", "anthropic", "google", "gemini", "google-genai", "google_genai"}
)

# provider alias -> canonical native name
_PROVIDER_ALIASES: dict[str, str] = {
    "openai": "openai",
    "azure-openai": "openai",  # native openai client; custom base_url forces tier-2
    "anthropic": "anthropic",
    "claude": "anthropic",
    "google": "google",
    "gemini": "google",
    "google-genai": "google",
    "google_genai": "google",
    "google-generativeai": "google",
    "googleai": "google",
}

# Local hosts that don't need a real key.
_LOCAL_HOST_RE = re.compile(
    r"(?i)^(https?://)?(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|::1|.*\.local)(:\d+)?(/.*)?$"
)


def canonical_provider(provider: str | None) -> str:
    """Canonical provider name; unknown providers pass through lowercased."""
    if not provider:
        return DEFAULT_PROVIDER
    p = provider.strip().lower()
    return _PROVIDER_ALIASES.get(p, p)


def normalize_base_url(url: str | None) -> str | None:
    """Normalize a custom base URL.

    - trim whitespace
    - strip trailing slashes
    - make OpenAI-compatible endpoints ``/v1`` compatible: append ``/v1`` when
      the URL has no path; keep an existing ``/v1`` (or other real path)
    - empty -> ``None``
    """
    if url is None:
        return None
    u = url.strip()
    if not u:
        return None
    u = u.rstrip("/")
    # split scheme://authority + path
    m = re.match(r"^([a-zA-Z][a-zA-Z0-9+.\-]*://[^/]+)(/.*)?$", u)
    if m:
        root, path = m.group(1), m.group(2) or ""
    else:  # pragma: no cover - defensive
        root, path = "", u
    path = path.rstrip("/")
    if path.lower().endswith("/v1"):
        return root + path
    if path == "":
        return root + "/v1"
    return root + path


def is_local_base_url(url: str | None) -> bool:
    if not url:
        return False
    return bool(_LOCAL_HOST_RE.match(url.strip().rstrip("/")))


def resolve_api_key(
    api_key: str | None,
    base_url: str | None,
    *,
    provider: str | None = None,
) -> str:
    """Per-request key; dummy ``not-needed`` when empty (custom/local base_url).

    Never reads a vendor-native environment variable. When no key is given,
    returns the explicit ``not-needed`` dummy (provider clients would otherwise
    source a key from env or raise); no secret is ever sourced implicitly.
    """
    if api_key and api_key.strip():
        return api_key.strip()
    # never read a vendor-native env var; explicit non-empty dummy avoids
    # provider clients raising or silently sourcing a key from the environment
    return DEFAULT_DUMMY_API_KEY


@dataclass
class ProviderConfig:
    """Per-request, per-agent BYOK provider configuration.

    ``api_key`` is supplied per request and is **never** placed in LangGraph
    ``State`` or any checkpoint; it is passed to the provider client only.
    Never stored on disk; never logged (scrubbed).
    """

    provider: str | None = (
        None  # None=unset; canonicalized at build; inherit base in per-agent merge
    )
    model: str = ""
    api_key: str | None = None
    base_url: str | None = None
    # optional non-secret knobs
    max_tokens: int | None = None
    temperature: float | None = None
    timeout: float | None = None
    max_retries: int | None = None
    # extra provider-specific kwargs (no secrets scrubbed on output)
    extra: dict[str, Any] = field(default_factory=dict)
    # per-agent override label
    agent: str | None = None

    def __post_init__(self) -> None:
        # keep `provider` unset-able (None) so per-agent merge can inherit base;
        # canonical native provider resolved at build time. Never read a key here.
        if self.provider is not None:
            self.provider = self.provider.strip().lower() or None
        self.base_url = normalize_base_url(self.base_url)

    @property
    def has_custom_base_url(self) -> bool:
        return bool(self.base_url)

    @property
    def is_native_tier(self) -> bool:
        return (
            canonical_provider(self.provider) in NATIVE_PROVIDERS and not self.base_url
        )

    @property
    def safe_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.base_url, provider=self.provider)

    @property
    def api_key_set(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def redacted(self) -> dict[str, Any]:
        """Loggable form; api_key never included."""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "max_tokens": self.max_tokens,
            "agent": self.agent,
            "api_key": DEFAULT_DUMMY_API_KEY,  # never the real key
            "api_key_set": self.api_key_set,
        }

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        api_key: str | None = None,
        agent: str | None = None,
        **overrides: Any,
    ) -> ProviderConfig:
        """Build from non-secret ``Settings``; key from request only."""
        provider = settings.llm_provider or DEFAULT_PROVIDER
        model = settings.llm_model
        base_url = settings.llm_base_url or None
        if agent:
            per_agent = _per_agent_env_model(agent)
            if per_agent:
                model = per_agent
        return cls(
            provider=overrides.pop("provider", provider),
            model=overrides.pop("model", model),
            api_key=api_key,  # BYOK per-request only
            base_url=overrides.pop("base_url", base_url),
            agent=agent,
            **overrides,
        )


def _per_agent_env_model(agent: str) -> str | None:
    """Non-secret per-agent model override via ``LLM_MODEL_<AGENT>``."""
    import os

    key = "LLM_MODEL_" + re.sub(r"[^A-Za-z0-9]", "_", agent).upper()
    return os.environ.get(key) or None
