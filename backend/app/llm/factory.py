"""3-Tier provider-agnostic `BaseChatModel` factory.

**Clean separation:** ALL provider instantiation lives here. `app.graph` /
`app.graphs` and every other `app.llm` module stay vendor-agnostic.

Tier 1 — Native Big Three (when no custom `base_url`):
    `ChatOpenAI`, `ChatAnthropic`, `ChatGoogleGenerativeAI`, preserving native
    features (prompt caching, reasoning blocks, native tool calling, structured
    outputs). Vendor packages are **optional extras**, lazily imported, with
    `ImportError` guarded.

Tier 2 — Universal OpenAI-compatible fallback: any custom `base_url` or
    third-party provider (OpenRouter, Ollama, vLLM, Groq, DeepSeek, Together,
    ...) routed through `ChatOpenAI(base_url=..., api_key=...)`. Base URL
    normalized (trailing slashes stripped; `/v1` compatible); dummy
    `api_key="not-needed"` when empty. Structured output on custom endpoints
    uses `method="function_calling"` / `"json_mode"`, not strict `json_schema`.

Tier 3 — Multi-key failover: multiple provider configs chained via
    `.with_fallbacks([...])`.

**Per-request isolation:** zero global keys; per-request `api_key` only; never reads any vendor-native key from the environment; nothing is read in request paths from env.
Model + key are passed at call time via `RunnableConfig`, never in LangGraph
`State`, never persisted to a checkpointer.
"""

from __future__ import annotations

import dataclasses
import importlib
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from app.llm.config import (
    DEFAULT_DUMMY_API_KEY,
    NATIVE_PROVIDERS,
    ProviderConfig,
    canonical_provider,
    normalize_base_url,
    resolve_api_key,
)

# Lazily-loaded optional vendor classes. ``None`` until first use; monkeypatch
# these attributes in tests to avoid needing the packages installed.
ChatOpenAI: Any = None
ChatAnthropic: Any = None
ChatGoogleGenerativeAI: Any = None

_VENDOR_MODULES = {
    "ChatOpenAI": ("langchain_openai", "ChatOpenAI"),
    "ChatAnthropic": ("langchain_anthropic", "ChatAnthropic"),
    "ChatGoogleGenerativeAI": ("langchain_google_genai", "ChatGoogleGenerativeAI"),
}


def _vendor_cls(attr: str) -> Any:
    """Return the vendor class, lazily importing; guard ``ImportError``."""
    cls = globals().get(attr)
    if cls is not None:
        return cls
    module_name, class_name = _VENDOR_MODULES[attr]
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:  # optional extra not installed
        raise ImportError(
            f"{module_name} is required for this provider. Install the optional "
            f"'native' extra (pip install upgrade-pilot[native]) or route a "
            f"custom base_url through the universal OpenAI-compatible tier. "
            f"Core + FakeChatModel work offline without vendor packages."
        ) from exc
    cls = getattr(module, class_name)
    globals()[attr] = cls
    return cls


def _resolve_one(config: ProviderConfig, *, agent: str | None) -> ProviderConfig:
    """Apply per-agent label; return a NEW config; never mutate caller (#4)."""
    if agent and config.agent != agent:
        return dataclasses.replace(config, agent=agent)
    return config


def _apply_agent(
    base: ProviderConfig,
    agent: str | None,
    per_agent: dict[str, ProviderConfig] | None,
) -> ProviderConfig:
    """Merge per-agent override; only SET fields override; no mutation (#4).

    Per-agent **model** override (locked §11) does NOT reset provider/base_url/
    key; `provider=None` (unset) inherits base. Caller's config is never
    mutated (no cross-request bleed under concurrency).
    """
    if agent and per_agent:
        override = per_agent.get(agent)
        if override is not None:
            merged = ProviderConfig(
                provider=override.provider if override.provider else base.provider,
                model=override.model if override.model else base.model,
                api_key=override.api_key
                if override.api_key is not None
                else base.api_key,
                base_url=override.base_url
                if override.base_url is not None
                else base.base_url,
                max_tokens=override.max_tokens
                if override.max_tokens is not None
                else base.max_tokens,
                temperature=override.temperature
                if override.temperature is not None
                else base.temperature,
                timeout=override.timeout
                if override.timeout is not None
                else base.timeout,
                max_retries=override.max_retries
                if override.max_retries is not None
                else base.max_retries,
                extra={**base.extra, **override.extra},
                agent=agent,
            )
            return merged
    if agent is not None and base.agent != agent:
        return dataclasses.replace(base, agent=agent)
    return base


# secret-ish keys that `extra` must never override (#5)
_SECRET_EXTRA_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "api-key",
        "openai_api_key",
        "openai-api-key",
        "anthropic_api_key",
        "google_api_key",
        "google_genai_api_key",
        "key",
        "token",
        "secret",
        "password",
        "authorization",
        "x-api-key",
        "x_api_key",
        "access_token",
        "refresh_token",
    }
)


def _clean_extra(extra: dict[str, Any]) -> dict[str, Any]:
    """Drop secret-ish keys from `extra`; explicit per-request key wins (#5).

    `extra={"api_key": None|""|...}` can never blank/override the key or
    trigger a provider env fallback; nothing secret sourced implicitly.
    """
    out: dict[str, Any] = {}
    for k, v in extra.items():
        if str(k).lower() in _SECRET_EXTRA_KEYS:
            continue
        out[k] = v
    return out


def _build_one(config: ProviderConfig) -> BaseChatModel:
    provider = canonical_provider(config.provider)
    model = config.model or ""
    base_url = normalize_base_url(config.base_url)
    api_key = resolve_api_key(config.api_key, base_url, provider=provider)
    max_tokens = config.max_tokens
    extra = _clean_extra(config.extra or {})

    # ---- Tier 2: universal OpenAI-compatible fallback -------------------
    # custom base_url OR any non-native provider
    native = provider in NATIVE_PROVIDERS and not base_url
    if not native:
        cls = _vendor_cls("ChatOpenAI")
        kwargs: dict[str, Any] = {
            **extra,
            "model": model,
            "api_key": api_key or DEFAULT_DUMMY_API_KEY,
        }
        if base_url:
            kwargs["base_url"] = base_url
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if config.temperature is not None:
            kwargs["temperature"] = config.temperature
        if config.timeout is not None:
            kwargs["timeout"] = config.timeout
        if config.max_retries is not None:
            kwargs["max_retries"] = config.max_retries
        return cls(**kwargs)

    # ---- Tier 1: native Big Three ---------------------------------------
    if provider == "anthropic":
        cls = _vendor_cls("ChatAnthropic")
        kwargs = {
            **extra,
            "model": model,
            "api_key": api_key or DEFAULT_DUMMY_API_KEY,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if config.temperature is not None:
            kwargs["temperature"] = config.temperature
        if config.timeout is not None:
            kwargs["timeout"] = config.timeout
        if config.max_retries is not None:
            kwargs["max_retries"] = config.max_retries
        return cls(**kwargs)

    if provider == "google":
        cls = _vendor_cls("ChatGoogleGenerativeAI")
        kwargs = {
            **extra,
            "model": model,
            "google_api_key": api_key or DEFAULT_DUMMY_API_KEY,
        }
        if max_tokens is not None:
            kwargs["max_output_tokens"] = max_tokens
        if config.temperature is not None:
            kwargs["temperature"] = config.temperature
        if config.timeout is not None:
            kwargs["timeout"] = config.timeout
        if config.max_retries is not None:
            kwargs["max_retries"] = config.max_retries
        return cls(**kwargs)

    # native OpenAI
    cls = _vendor_cls("ChatOpenAI")
    kwargs = {
        **extra,
        "model": model,
        "api_key": api_key or DEFAULT_DUMMY_API_KEY,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if config.temperature is not None:
        kwargs["temperature"] = config.temperature
    if config.timeout is not None:
        kwargs["timeout"] = config.timeout
    if config.max_retries is not None:
        kwargs["max_retries"] = config.max_retries
    return cls(**kwargs)


def build_chat_model(
    config: ProviderConfig
    | list[ProviderConfig]
    | tuple[ProviderConfig, ...]
    | dict[str, Any]
    | None = None,
    *,
    agent: str | None = None,
    per_agent: dict[str, ProviderConfig] | None = None,
    fallbacks: list[ProviderConfig] | None = None,
    **overrides: Any,
) -> BaseChatModel:
    """Build a provider-agnostic `BaseChatModel` (or failover chain).

    - single `ProviderConfig` -> a `BaseChatModel`
    - list of configs (multi-key) -> `.with_fallbacks([...])`
    - `agent` + `per_agent` -> per-agent model/provider override
    - `fallbacks` -> extra configs appended as fallbacks

    Per-request; nothing stored on the module; no vendor-native env read.
    """
    configs: list[ProviderConfig] = []
    if config is None:
        configs.append(ProviderConfig(**overrides))
    elif isinstance(config, ProviderConfig):
        if overrides:
            base = config
            merged = ProviderConfig(
                provider=overrides.pop("provider", base.provider),
                model=overrides.pop("model", base.model),
                api_key=overrides.pop("api_key", base.api_key),
                base_url=overrides.pop("base_url", base.base_url),
                max_tokens=overrides.pop("max_tokens", base.max_tokens),
                temperature=overrides.pop("temperature", base.temperature),
                timeout=overrides.pop("timeout", base.timeout),
                max_retries=overrides.pop("max_retries", base.max_retries),
                extra={**base.extra, **overrides.pop("extra", {}), **overrides},
                agent=base.agent,
            )
            configs.append(merged)
        else:
            configs.append(config)
    elif isinstance(config, dict):
        configs.append(ProviderConfig(**{**config, **overrides}))
    else:  # list/tuple of configs -> multi-key failover
        for c in config:
            configs.append(c if isinstance(c, ProviderConfig) else ProviderConfig(**c))

    if fallbacks:
        configs.extend(fallbacks)

    resolved: list[BaseChatModel] = []
    for i, c in enumerate(configs):
        effective = _apply_agent(c, agent, per_agent)
        effective = _resolve_one(effective, agent=agent)
        resolved.append(_build_one(effective))

    primary = resolved[0]
    rest = resolved[1:]
    if rest:
        return primary.with_fallbacks(rest)
    return primary


# --- per-agent convenience ------------------------------------------------
def build_chat_model_for_agent(
    agent: str,
    config: ProviderConfig | list[ProviderConfig],
    *,
    per_agent: dict[str, ProviderConfig] | None = None,
) -> BaseChatModel:
    return build_chat_model(config, agent=agent, per_agent=per_agent)
