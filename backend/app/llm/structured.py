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
from app.llm.scrub import scrub, scrub_identity, scrub_messages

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


def _scrub_obj(
    obj: Any, secrets: Sequence[str] | None = None, model: Any = None
) -> Any:
    """#2: scrub secrets + model identity in output; re-validate schema.

    A Pydantic schema instance is dumped (`mode="json"`), scrubbed (secrets +
    `scrub_identity`), and re-validated; intact if nothing needed removal.
    No secret in artifacts; no model identity leakage.
    """
    known = list(secrets or [])

    def _deep(o: Any) -> Any:
        scrubbed = scrub(o, secrets=known)
        return _walk_identity(scrubbed, model)

    if isinstance(obj, BaseMessage):  # pragma: no cover
        return obj
    model_dump = getattr(obj, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump(mode="json")
        scrubbed = _deep(dumped)
        validator = getattr(type(obj), "model_validate", None)
        if callable(validator):
            return validator(scrubbed)
        return scrubbed
    return _deep(obj)


def _walk_identity(o: Any, model: Any) -> Any:
    if isinstance(o, str):
        return scrub_identity(o, model=model)
    if isinstance(o, dict):
        return {k: _walk_identity(v, model) for k, v in o.items()}
    if isinstance(o, list):
        return [_walk_identity(v, model) for v in o]
    return o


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
    callbacks: Any = None,  # forwarded as config={"callbacks": callbacks}
    observer: Any = None,  # retry_async observer; default identical
    **kwargs: Any,
) -> Any:
    """Structured output parsed into ``output_schema``.

    ``output_schema`` may be a Pydantic model, TypedDict, or JSON-schema dict.
    On custom endpoints `method="function_calling"`/`"json_mode"` (not strict
    `json_schema`). Retry w/ backoff + token cap. No model identity leakage;
    no secrets in output. Scrubbed messages are passed through; secrets are
    never added. Optional ``callbacks`` + ``observer`` default ``None``;
    guarded observability span per call + per retry attempt + per structured
    (spec §14 Task 7); no output change.
    """
    known_secrets = list(secrets or [])
    if isinstance(messages, str):
        raw_msgs: list[Any] = [{"role": "user", "content": messages}]
    else:
        raw_msgs = list(messages)
    msgs = scrub_messages(raw_msgs, secrets=known_secrets)  # #1 scrub prompts

    if model is None and config is not None:
        from app.llm.injection import get_llm_from_config

        model = get_llm_from_config(config)
    if model is None:
        raise ValueError(
            "structured() needs a provider-agnostic model: pass model=... "
            "(a langchain_core BaseChatModel) or config['configurable']['llm']"
        )

    chosen = choose_structured_method(model, method)

    # rule 2: method only; token cap applied at invocation + model, not
    # relying on with_structured_output kwarg naming. max_tokens optional.
    runnable = model.with_structured_output(output_schema, method=chosen)

    invoke_kwargs: dict[str, Any] = dict(kwargs)
    if max_tokens is not None:
        invoke_kwargs["max_tokens"] = max_tokens
    invoke_config: dict[str, Any] = {}
    if callbacks is not None:
        invoke_config["callbacks"] = callbacks

    retries = 3 if max_retries is None else max_retries

    # guarded lazy observability hooks; on import failure log + continue
    try:
        from app.observability.llm import trace_llm_call, trace_retry_attempt
    except Exception:
        import logging

        logging.getLogger("app.llm.structured").exception(
            "app.observability.llm unavailable; continuing without LLM spans"
        )
        trace_llm_call = None  # type: ignore[assignment]
        trace_retry_attempt = None  # type: ignore[assignment]

    async def _do(span: Any) -> Any:
        attempts = 0

        async def _invoke() -> Any:
            nonlocal attempts
            n = attempts
            attempts += 1
            if invoke_config:
                ainvoke_kwargs = {**invoke_kwargs, "config": invoke_config}
            else:
                ainvoke_kwargs = invoke_kwargs
            if trace_retry_attempt is not None:
                async with trace_retry_attempt(n, operation="structured", model=model):
                    return await runnable.ainvoke(msgs, **ainvoke_kwargs)
            return await runnable.ainvoke(msgs, **ainvoke_kwargs)

        result = await retry_async(
            _invoke,
            max_retries=retries,
            base_delay=base_delay,
            sleep=sleep,
            observer=observer,
        )
        if span is not None:
            span.set_retry_count(max(0, attempts - 1))
        return result

    if trace_llm_call is None:
        result = await _do(None)
    else:
        async with trace_llm_call(
            operation="structured",
            model=model,
            structured=True,
            structured_method=chosen,
            schema=output_schema,
            max_tokens=max_tokens,
            message_count=len(msgs),
            prompt_messages=msgs,
            secrets=known_secrets,
        ) as span:
            result = await _do(span)

    return _scrub_obj(
        result, known_secrets, model=model
    )  # #2 scrub + identity + re-validate


def structured_method_for(model: Any, method: str | None = None) -> str:
    return choose_structured_method(model, method)
