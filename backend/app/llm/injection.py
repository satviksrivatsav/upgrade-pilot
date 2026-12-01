"""FastAPI `Depends()` injection + `RunnableConfig` builder.

**Per-request isolation via `RunnableConfig`.** A compiled `StateGraph` is
built once at startup with **no** hardcoded LLM; the per-request model is
injected as `config["configurable"]["llm"]`, and `api_key` is never put in
LangGraph `State`, never persisted to a checkpointer, and `api_key` itself is
not placed in `configurable`.

A FastAPI `Depends()` helper yields a per-request `BaseChatModel`; nothing is
shared across concurrent users; no vendor-native env key is read.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig

from app.llm.config import ProviderConfig
from app.llm.factory import build_chat_model

LLM_CONFIG_KEY = "llm"
# aliases
LLM_CONFIGURABLE_KEY = LLM_CONFIG_KEY

# request headers a BYOK key may arrive on (redacted in logs by middleware)
API_KEY_HEADERS = ("x-api-key", "authorization", "x-llm-api-key")


def build_runnable_config(
    llm: BaseChatModel,
    *,
    thread_id: str | None = None,
    configurable: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    recursion_limit: int | None = None,
    run_name: str | None = None,
) -> RunnableConfig:
    """Build a `RunnableConfig` injecting the model at `configurable.llm`.

    Only the model object goes in `configurable`; **no `api_key`** is placed
    in `State` or `configurable`; nothing checkpoint-unsafe is added.
    """
    conf: dict[str, Any] = dict(configurable or {})
    conf[LLM_CONFIG_KEY] = llm
    if thread_id is not None:
        conf["thread_id"] = thread_id
    cfg: RunnableConfig = {"configurable": conf}
    if tags is not None:
        cfg["tags"] = tags
    if metadata is not None:
        cfg["metadata"] = metadata
    if recursion_limit is not None:
        cfg["recursion_limit"] = recursion_limit
    if run_name is not None:
        cfg["run_name"] = run_name
    return cfg


def get_llm_from_config(config: RunnableConfig | dict[str, Any]) -> BaseChatModel:
    """Read the injected per-request model from `config["configurable"]["llm"]`."""
    conf = (config or {}).get("configurable", {}) or {}
    model = conf.get(LLM_CONFIG_KEY)
    if model is None:
        raise ValueError(
            "no LLM injected: expected config['configurable']['llm'] "
            "(a langchain_core BaseChatModel); inject per-request via Depends"
        )
    return model


# --- FastAPI dependency ---------------------------------------------------
async def get_llm(
    request: Any = None,
    *,
    provider_config: ProviderConfig | None = None,
) -> BaseChatModel:
    """FastAPI `Depends()` helper producing a per-request `BaseChatModel`.

    Provider config is per-request; `api_key` comes from the request only
    (BYOK; never a vendor-native env var; never global). Non-secret operator
    defaults (`LLM_PROVIDER`/`LLM_MODEL`/`LLM_BASE_URL` on `Settings`) are
    used when no per-request provider config is supplied. A BYOK key may be
    supplied on the `X-Api-Key` request header; it is **not** logged.
    """
    if provider_config is None:
        provider_config = _provider_config_from_request(request)
    return build_chat_model(provider_config)


def get_llm_model() -> Callable[..., Awaitable[BaseChatModel]]:
    """Return a `Depends`-able callable (`Depends(get_llm_model())`)."""
    return get_llm


def _provider_config_from_request(request: Any) -> ProviderConfig:
    """Build a per-request `ProviderConfig`; BYOK key from request headers only."""
    api_key: str | None = None
    settings_provider = ""
    settings_model = ""
    settings_base_url = ""
    if request is not None:
        headers = getattr(request, "headers", {}) or {}
        getter = headers.get if hasattr(headers, "get") else lambda k, d=None: d
        for name in ("x-llm-api-key", "x-api-key"):
            v = getter(name)
            if v:
                api_key = v
                break
        app = getattr(request, "app", None)
        state = getattr(app, "state", None)
        settings = getattr(state, "settings", None)
        if settings is not None:
            settings_provider = getattr(settings, "llm_provider", "") or ""
            settings_model = getattr(settings, "llm_model", "") or ""
            settings_base_url = getattr(settings, "llm_base_url", "") or ""
    return ProviderConfig(
        provider=settings_provider or "openai",
        model=settings_model,
        api_key=api_key,  # per-request only; never env
        base_url=settings_base_url or None,
    )


def llm_from_request(
    *,
    model: BaseChatModel | None = None,
    provider_config: ProviderConfig | None = None,
    thread_id: str | None = None,
    configurable: dict[str, Any] | None = None,
) -> RunnableConfig:
    """Convenience: resolve a per-request model + build `RunnableConfig`."""
    resolved = (
        model
        if model is not None
        else build_chat_model(provider_config or ProviderConfig())
    )
    return build_runnable_config(
        resolved, thread_id=thread_id, configurable=configurable
    )


def inject_llm(
    config: RunnableConfig | dict[str, Any], llm: BaseChatModel
) -> RunnableConfig:
    """Return a copy of `config` with `configurable.llm` set."""
    base = dict(config or {})
    conf = dict(base.get("configurable", {}) or {})
    conf[LLM_CONFIG_KEY] = llm
    base["configurable"] = conf
    return base  # type: ignore[return-value]
