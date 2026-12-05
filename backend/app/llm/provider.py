"""Provider-agnostic chat model surface.

`ChatModel` is a re-export of `langchain_core` `BaseChatModel`. No vendor SDK
is imported here; provider instantiation lives exclusively in
`app.llm.factory`. `complete` is a scrubbed, retrying, token-capped text
helper that returns *only* output text — no provider/model metadata (no model
identity leakage), no secrets.

Observability (spec §14 Task 7): guarded **lazy** hooks into
`app.observability.llm`. One span per LLM call + per retry attempt; `gen_ai.*`
+ `llm.*` attrs; no secrets; no `app.llm` output change. `app.llm` imports
observability only through guarded, lazy hooks; `app.llm.factory` stays sole
provider instantiator. Optional `callbacks` (forwarded as
`config={"callbacks": callbacks}`) + `observer` params default `None`; default
path identical. `asyncio.CancelledError` not swallowed.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage

from app.llm.config import ProviderConfig
from app.llm.retry import retry_async
from app.llm.scrub import scrub, scrub_identity, scrub_messages

# Provider-agnostic alias.
ChatModel = BaseChatModel

__all__ = [
    "BaseChatModel",
    "ChatModel",
    "ProviderConfig",
    "complete",
    "complete_sync",
    "message_text",
]

logger = logging.getLogger("app.llm.provider")


def _as_messages(messages: Sequence[Any] | str) -> list[BaseMessage]:
    if isinstance(messages, str):
        return [HumanMessage(content=messages)]
    out: list[BaseMessage] = []
    for m in messages:
        if isinstance(m, BaseMessage):
            out.append(m)
        else:
            out.append(HumanMessage(content=str(m)))
    return out


def message_text(message: BaseMessage | Any) -> str:
    """Extract plain text from a message, dropping all metadata."""
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return str(content)


def _apply_callbacks(call_kwargs: dict[str, Any], callbacks: Any) -> None:
    """Forward `callbacks` as `config={"callbacks": callbacks}`; merge config."""
    if callbacks is None:
        return
    existing = call_kwargs.get("config")
    cfg: dict[str, Any] = dict(existing) if isinstance(existing, Mapping) else {}
    cfg["callbacks"] = callbacks
    call_kwargs["config"] = cfg


# --- guarded lazy observability hooks ---------------------------------------
def _load_trace():
    """Guarded lazy import; on failure log via logging.exception, continue."""
    try:
        from app.observability.llm import trace_llm_call, trace_retry_attempt

        return trace_llm_call, trace_retry_attempt
    except Exception:
        logger.exception(
            "app.observability.llm unavailable; continuing without LLM spans"
        )
        return None, None


def _load_trace_sync():
    try:
        from app.observability.llm import trace_llm_call_sync, trace_retry_attempt

        return trace_llm_call_sync, trace_retry_attempt
    except Exception:
        logger.exception(
            "app.observability.llm unavailable; continuing without LLM spans"
        )
        return None, None


async def complete(
    model: ChatModel,
    messages: Sequence[Any] | str,
    *,
    max_tokens: int | None = None,
    max_retries: int | None = None,
    base_delay: float = 0.5,
    sleep: Any = None,
    scrub_secrets: Sequence[str] | None = None,
    temperature: float | None = None,
    callbacks: Any = None,
    observer: Any = None,
    **kwargs: Any,
) -> str:
    """Invoke a provider-agnostic model and return scrubbed plain text.

    - retry with backoff (``max_retries``)
    - token cap (``max_tokens`` forwarded + model output cap)
    - secrets scrubbing on output + model identity scrubbing
    - **no provider/model metadata returned** (no identity leakage)
    - per-request model passed in; no global key, nothing read from env
    - optional ``callbacks`` forwarded as ``config={"callbacks": callbacks}``;
      optional ``observer`` forwarded to ``retry_async`` (default identical)
    - guarded observability span per call + per retry attempt (no output change)
    """
    secrets = list(scrub_secrets or [])
    msgs = scrub_messages(_as_messages(messages), secrets=secrets)  # #1 scrub prompts
    call_kwargs: dict[str, Any] = dict(kwargs)
    if max_tokens is not None:
        call_kwargs["max_tokens"] = max_tokens
    if temperature is not None:
        call_kwargs["temperature"] = temperature
    _apply_callbacks(call_kwargs, callbacks)

    retries = 3 if max_retries is None else max_retries

    trace_llm_call, trace_retry_attempt = _load_trace()

    async def _do(span: Any) -> str:
        attempts = 0

        async def _invoke() -> BaseMessage:
            nonlocal attempts
            n = attempts
            attempts += 1
            if trace_retry_attempt is not None:
                async with trace_retry_attempt(n, operation="complete", model=model):
                    return await model.ainvoke(msgs, **call_kwargs)
            return await model.ainvoke(msgs, **call_kwargs)

        message = await retry_async(
            _invoke,
            max_retries=retries,
            base_delay=base_delay,
            sleep=sleep,
            observer=observer,
        )
        if span is not None:
            try:
                span.set_retry_count(max(0, attempts - 1))
                span.set_result(message)
            except Exception:
                logger.exception("llm span update failed; continuing")
        text = message_text(message)
        text = scrub(text, secrets=secrets)
        text = scrub_identity(text, model=model)
        return text

    if trace_llm_call is None:
        return await _do(None)

    async with trace_llm_call(
        operation="complete",
        model=model,
        structured=False,
        max_tokens=max_tokens,
        temperature=temperature,
        message_count=len(msgs),
        prompt_messages=msgs,
        secrets=secrets,
    ) as span:
        return await _do(span)


def complete_sync(
    model: ChatModel,
    messages: Sequence[Any] | str,
    *,
    max_tokens: int | None = None,
    scrub_secrets: Sequence[str] | None = None,
    callbacks: Any = None,
    **kwargs: Any,
) -> str:
    """Synchronous variant of :func:`complete` (no retry).

    Optional ``callbacks`` forwarded as ``config={"callbacks": callbacks}``;
    guarded observability span; no output change.
    """
    secrets = list(scrub_secrets or [])
    msgs = scrub_messages(_as_messages(messages), secrets=secrets)  # #1 scrub prompts
    call_kwargs: dict[str, Any] = dict(kwargs)
    if max_tokens is not None:
        call_kwargs["max_tokens"] = max_tokens
    _apply_callbacks(call_kwargs, callbacks)

    trace_llm_call_sync, _trace_retry_attempt = _load_trace_sync()

    def _do(span: Any) -> str:
        message = model.invoke(msgs, **call_kwargs)
        if span is not None:
            try:
                span.set_result(message)
            except Exception:
                logger.exception("llm span update failed; continuing")
        text = message_text(message)
        return scrub_identity(scrub(text, secrets=secrets), model=model)

    if trace_llm_call_sync is None:
        return _do(None)

    with trace_llm_call_sync(
        operation="complete_sync",
        model=model,
        structured=False,
        max_tokens=max_tokens,
        message_count=len(msgs),
        prompt_messages=msgs,
        secrets=secrets,
    ) as span:
        return _do(span)
