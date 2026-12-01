"""Provider-agnostic chat model surface.

`ChatModel` is a re-export of `langchain_core` `BaseChatModel`. No vendor SDK
is imported here; provider instantiation lives exclusively in
`app.llm.factory`. `complete` is a scrubbed, retrying, token-capped text
helper that returns *only* output text — no provider/model metadata (no model
identity leakage), no secrets.
"""

from __future__ import annotations

from collections.abc import Sequence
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
    **kwargs: Any,
) -> str:
    """Invoke a provider-agnostic model and return scrubbed plain text.

    - retry with backoff (``max_retries``)
    - token cap (``max_tokens`` forwarded + model output cap)
    - secrets scrubbing on output + model identity scrubbing
    - **no provider/model metadata returned** (no identity leakage)
    - per-request model passed in; no global key, nothing read from env
    """
    secrets = list(scrub_secrets or [])
    msgs = scrub_messages(_as_messages(messages), secrets=secrets)  # #1 scrub prompts
    call_kwargs: dict[str, Any] = dict(kwargs)
    if max_tokens is not None:
        call_kwargs["max_tokens"] = max_tokens
    if temperature is not None:
        call_kwargs["temperature"] = temperature

    retries = 3 if max_retries is None else max_retries

    async def _invoke() -> BaseMessage:
        return await model.ainvoke(msgs, **call_kwargs)

    message = await retry_async(
        _invoke,
        max_retries=retries,
        base_delay=base_delay,
        sleep=sleep,
    )
    text = message_text(message)
    text = scrub(text, secrets=secrets)
    text = scrub_identity(text, model=model)
    return text


def complete_sync(
    model: ChatModel,
    messages: Sequence[Any] | str,
    *,
    max_tokens: int | None = None,
    scrub_secrets: Sequence[str] | None = None,
    **kwargs: Any,
) -> str:
    """Synchronous variant of :func:`complete` (no retry)."""
    secrets = list(scrub_secrets or [])
    msgs = scrub_messages(_as_messages(messages), secrets=secrets)  # #1 scrub prompts
    call_kwargs: dict[str, Any] = dict(kwargs)
    if max_tokens is not None:
        call_kwargs["max_tokens"] = max_tokens
    message = model.invoke(msgs, **call_kwargs)
    text = message_text(message)
    return scrub_identity(scrub(text, secrets=secrets), model=model)
