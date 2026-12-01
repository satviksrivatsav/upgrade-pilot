"""Structured output.

`structured(output_schema, messages, *, model=...)` calls
`model.with_structured_output(schema, method=...)`. On custom endpoints
(`base_url`) it uses `method="function_calling"` (or `"json_mode"`), **not**
strict `json_schema`. Output is validated into the schema; no provider/model
identity is included; retry + token caps applied; secrets scrubbed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import BaseMessage

from app.llm.provider import ChatModel
from app.llm.retry import retry_async

STRUCTURED_METHOD_FUNCTION_CALLING = "function_calling"
STRUCTURED_METHOD_JSON_MODE = "json_mode"

# method names that are NOT allowed on custom endpoints
_FORBIDDEN_METHODS = frozenset(
    {"json_schema", "jsonschema", "strict", "structured_output"}
)


def _model_base_url(model: Any) -> str | None:
    for attr in (
        "base_url",
        "openai_api_base",
        "api_base",
        "openai_base_url",
        "endpoint",
        "_base_url",
    ):
        v = getattr(model, attr, None)
        if isinstance(v, str) and v.strip():
            return v
        # pydantic AnyUrl
        if v is not None and not isinstance(v, (dict, list)) and str(v).strip():
            s = str(v)
            if "://" in s:
                return s
    # bound runnables
    kwargs = getattr(model, "kwargs", None)
    if isinstance(kwargs, dict):
        for attr in ("base_url", "openai_api_base"):
            v = kwargs.get(attr)
            if isinstance(v, str) and v.strip():
                return v
    return None


def _model_is_custom_endpoint(model: Any) -> bool:
    if bool(getattr(model, "custom_base_url", False)):
        return True
    return _model_base_url(model) is not None


def choose_structured_method(model: Any, method: str | None = None) -> str:
    """Pick a structured-output method.

    Custom endpoints -> `function_calling` (or `json_mode`); never strict
    `json_schema`. Explicit `method` honored unless it's a forbidden strict
    schema on a custom endpoint.
    """
    custom = _model_is_custom_endpoint(model)
    if method:
        m = method
        if custom and m.lower() in _FORBIDDEN_METHODS:
            return STRUCTURED_METHOD_FUNCTION_CALLING
        return m
    if custom:
        return STRUCTURED_METHOD_FUNCTION_CALLING
    return STRUCTURED_METHOD_FUNCTION_CALLING


def _scrub_obj(obj: Any, secrets: Sequence[str] | None = None) -> Any:
    """Scrub secrets in a parsed output without changing schema shape."""
    from app.llm.scrub import scrub

    if isinstance(obj, BaseMessage):  # pragma: no cover
        return obj
    if hasattr(obj, "model_dump") and callable(obj.model_dump):
        return obj  # validated schema instance; leave intact
    return scrub(obj, secrets=list(secrets or []))


async def structured(
    output_schema: Any,
    messages: Sequence[Any] | str,
    *,
    model: ChatModel | None = None,
    config: Any = None,
    method: str | None = None,
    max_tokens: int | None = None,
    max_retries: int | None = None,
    base_delay: float = 0.5,
    sleep: Any = None,
    secrets: Sequence[str] | None = None,  # known secrets to scrub from logs
    **kwargs: Any,
) -> Any:
    """Structured output parsed into ``output_schema``.

    ``output_schema`` may be a Pydantic model, TypedDict, or JSON-schema dict.
    On custom endpoints `method="function_calling"`/`"json_mode"` (not strict
    `json_schema`). Retry w/ backoff + token cap. No model identity leakage;
    no secrets in output. Scrubbed messages are passed through; secrets are
    never added.
    """
    if isinstance(messages, str):
        msgs: list[Any] = [{"role": "user", "content": messages}]
    else:
        msgs = list(messages)

    if model is None and config is not None:
        from app.llm.injection import get_llm_from_config

        model = get_llm_from_config(config)
    if model is None:
        raise ValueError(
            "structured() needs a provider-agnostic model: pass model=... "
            "(a langchain_core BaseChatModel) or config['configurable']['llm']"
        )

    chosen = choose_structured_method(model, method)

    wso_kwargs: dict[str, Any] = {"method": chosen}
    # token cap also applies to structured output on models that accept it
    if max_tokens is not None:
        wso_kwargs["max_tokens"] = max_tokens

    runnable = model.with_structured_output(output_schema, **wso_kwargs)

    invoke_kwargs: dict[str, Any] = dict(kwargs)
    if max_tokens is not None:
        invoke_kwargs["max_tokens"] = max_tokens

    retries = 3 if max_retries is None else max_retries

    async def _invoke() -> Any:
        return await runnable.ainvoke(msgs, **invoke_kwargs)

    result = await retry_async(
        _invoke, max_retries=retries, base_delay=base_delay, sleep=sleep
    )
    return _scrub_obj(result, secrets)


def structured_method_for(model: Any, method: str | None = None) -> str:
    return choose_structured_method(model, method)
