"""Deterministic `FakeChatModel` test fake.

A `langchain_core` `BaseChatModel` that returns canned responses, records
invocations + messages + kwargs, supports structured output, never touches the
network, and never reads any key. Used so core + tests work offline with no
vendor package.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import ConfigDict, Field


class FakeChatModel(BaseChatModel):
    """Deterministic offline chat model."""

    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    message: str = "fake-response"
    responses: list[str] = Field(default_factory=list)
    structured_response: Any = None
    fail_times: int = 0  # raise N times before succeeding
    error: str = "fake-error"

    # recorded (not secrets; nothing persisted)
    calls: list[dict[str, Any]] = Field(default_factory=list)
    received_messages: list[list[BaseMessage]] = Field(default_factory=list)
    structured_calls: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def last_kwargs(self) -> dict[str, Any]:
        return self.calls[-1].get("kwargs", {}) if self.calls else {}

    @property
    def call_count(self) -> int:
        return len(self.calls)

    @property
    def _llm_type(self) -> str:
        return "fake-chat-model"

    def _next_text(self, idx: int) -> str:
        if self.responses:
            return self.responses[idx % len(self.responses)]
        return self.message

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        idx = len(self.calls)
        self.received_messages.append(list(messages))
        self.calls.append({"messages": list(messages), "kwargs": kwargs, "stop": stop})
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError(self.error)
        text = self._next_text(idx)
        msg = AIMessage(content=text)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def bind_tools(self, tools: Any, **kwargs: Any) -> Runnable:
        self.calls.append(
            {"bind_tools": list(tools) if isinstance(tools, (list, tuple)) else tools}
        )
        return self

    def with_structured_output(
        self,
        schema: Any,
        *,
        method: str | None = None,
        include_raw: bool = False,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> Runnable:
        """Return a runnable yielding `structured_response` parsed into schema."""
        self.structured_calls.append(
            {"schema": schema, "method": method, "max_tokens": max_tokens, **kwargs}
        )

        def _produce(_inp: Any, *args: Any, **kwargs: Any) -> Any:
            self.calls.append(
                {"structured_invoke": _inp, "kwargs": kwargs}
            )  # token cap at invocation
            payload = self.structured_response
            if payload is None:
                payload = {}
            return _coerce_schema(schema, payload)

        if include_raw:

            def _produce_raw(inp: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
                return {
                    "raw": AIMessage(content=str(self.structured_response)),
                    "parsed": _produce(inp),
                    "parsing_error": None,
                }

            return RunnableLambda(_produce_raw)
        return RunnableLambda(_produce)


def _coerce_schema(schema: Any, payload: Any) -> Any:
    """Validate payload into schema (pydantic / TypedDict / dict)."""
    if schema is None:
        return payload
    # pydantic BaseModel
    model_validate = getattr(schema, "model_validate", None)
    if callable(model_validate):
        return model_validate(payload)
    parse_obj = getattr(schema, "parse_obj", None)
    if callable(parse_obj):  # pragma: no cover - pydantic v1
        return parse_obj(payload)
    # TypedDict / plain dict schema -> return dict
    if isinstance(payload, dict):
        return payload
    return payload


def make_fake(message: str = "fake-response", **kwargs: Any) -> FakeChatModel:
    return FakeChatModel(message=message, **kwargs)


_ = Sequence  # keep import surface stable
