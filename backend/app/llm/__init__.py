"""`app.llm` — provider-independent Bring-Your-Own-Key (BYOK) AI backend.

Clean separation: **all provider instantiation in `app.llm.factory`**;
`app.graph` / `app.graphs` 100% vendor-agnostic; no vendor SDK in core;
`langchain-core` only (+ optional `native` extras, lazily imported, guarded).

- `ChatModel` = `langchain_core.language_models.chat_models.BaseChatModel`
- `ProviderConfig` per-request BYOK (no global keys; no vendor-native env)
- `build_chat_model` 3-tier factory (native-three / universal OpenAI-compatible
  / multi-key `.with_fallbacks`); per-agent override
- `structured(output_schema, messages, *, model=...)`; token caps; retry/backoff
- `complete`; secrets `scrub`; header `redact`; ASGI `RedactKeysMiddleware`
- per-request `RunnableConfig` injection `config["configurable"]["llm"]`
- cached offline `ModelRegistry`; arbitrary custom model ids
- deterministic `FakeChatModel`
- no model identity leakage in app outputs
"""

from __future__ import annotations

from app.llm.config import ProviderConfig, normalize_base_url
from app.llm.factory import build_chat_model
from app.llm.fake import FakeChatModel
from app.llm.injection import (
    LLM_CONFIG_KEY,
    build_runnable_config,
    get_llm,
    inject_llm,
    llm_from_request,
)
from app.llm.middleware import RedactKeysMiddleware, add_redaction_middleware
from app.llm.provider import ChatModel, complete
from app.llm.redact import redact, redact_headers
from app.llm.registry import ModelInfo, ModelRegistry, load_catalog
from app.llm.retry import retry_async, retry_with_backoff
from app.llm.scrub import scrub, scrub_identity, scrub_secrets
from app.llm.structured import structured
from app.llm.tokens import apply_max_tokens, count_tokens

__all__ = [
    "LLM_CONFIG_KEY",
    "ChatModel",
    "FakeChatModel",
    "ModelInfo",
    "ModelRegistry",
    "ProviderConfig",
    "RedactKeysMiddleware",
    "add_redaction_middleware",
    "apply_max_tokens",
    "build_chat_model",
    "build_runnable_config",
    "complete",
    "count_tokens",
    "get_llm",
    "inject_llm",
    "llm_from_request",
    "load_catalog",
    "normalize_base_url",
    "redact",
    "redact_headers",
    "retry_async",
    "retry_with_backoff",
    "scrub",
    "scrub_identity",
    "scrub_secrets",
    "structured",
]

# `app.llm` submodules re-exported for `app.llm.factory` isolation checks
from app.llm import factory, provider  # noqa: F401
