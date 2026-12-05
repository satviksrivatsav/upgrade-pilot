"""Task 7: LLM observability (provider-agnostic spans; spec §14).

`app.observability.llm`: `trace_llm_call` async CM, `LLMSpan`,
`LangChainLogfireCallbackHandler`, `trace_retry_attempt`,
`extract_token_usage`. One span per LLM call + per retry attempt + per
`structured` + per fallback. `gen_ai.*` + `llm.*` attrs; token usage
`unknown` when provider omits (never fabricated); payload capture opt-in
(scrubbed, default off); no BYOK key in telemetry; `app.llm` outputs
unchanged; `FakeChatModel` supported; guarded (never breaks a call).
"""

from __future__ import annotations

import json

import logfire
import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel

from app.llm.fake import FakeChatModel
from app.llm.provider import complete, complete_sync
from app.llm.structured import structured
from app.observability.llm import (
    LangChainLogfireCallbackHandler,
    LLMSpan,
    extract_token_usage,
    trace_llm_call,
    trace_retry_attempt,
)

SECRET = "sk-supersecret-BYOKKEY-1234567890"

LLM_SPAN_NAMES = {"llm.complete", "llm.complete_sync", "llm.structured"}


def _spans(capfire) -> list[dict]:
    logfire.force_flush()
    return capfire.exporter.exported_spans_as_dict()


def _span_names(capfire) -> set[str]:
    return {s.get("name") for s in _spans(capfire)}


def _blob(capfire) -> str:
    logfire.force_flush()
    spans = capfire.exporter.exported_spans_as_dict()
    logs = capfire.log_exporter.exported_logs_as_dicts()
    metrics = capfire.get_collected_metrics()
    return (
        json.dumps(spans, default=str)
        + json.dumps(logs, default=str)
        + json.dumps(metrics, default=str)
    )


def _llm_spans(capfire) -> list[dict]:
    return [s for s in _spans(capfire) if str(s.get("name", "")).startswith("llm.")]


def _attrs(span: dict) -> dict:
    return span.get("attributes", {})


async def _nosleep(_delay: float) -> None:
    return None


# --- complete (async) --------------------------------------------------------
async def test_complete_emits_span(capfire) -> None:
    model = FakeChatModel(message="hello")
    out = await complete(model, "hi there")
    assert out == "hello"
    spans = _llm_spans(capfire)
    assert any(s["name"] == "llm.complete" for s in spans)
    span = next(s for s in spans if s["name"] == "llm.complete")
    a = _attrs(span)
    assert a.get("llm.operation") == "complete"
    assert a.get("gen_ai.operation.name") == "complete"
    assert a.get("gen_ai.system")
    assert a.get("llm.message_count") == 1
    assert a.get("llm.status") == "ok"
    # unknown token usage, never fabricated
    assert a.get("gen_ai.usage.input_tokens") == "unknown"
    assert a.get("gen_ai.usage.output_tokens") == "unknown"
    assert a.get("gen_ai.usage.total_tokens") == "unknown"


async def test_fake_chat_model_supported(capfire) -> None:
    model = FakeChatModel(message="x")
    assert await complete(model, "q") == "x"
    assert "llm.complete" in _span_names(capfire)


# --- complete_sync -----------------------------------------------------------
def test_complete_sync_emits_span(capfire) -> None:
    model = FakeChatModel(message="sync-out")
    out = complete_sync(model, "hi")
    assert out == "sync-out"
    spans = _llm_spans(capfire)
    assert any(s["name"] == "llm.complete_sync" for s in spans)
    a = _attrs(next(s for s in spans if s["name"] == "llm.complete_sync"))
    assert a.get("llm.operation") == "complete_sync"
    assert a.get("llm.status") == "ok"


# --- structured --------------------------------------------------------------
class _Shape(BaseModel):
    answer: int


async def test_structured_emits_span_with_method_and_schema(capfire) -> None:
    model = FakeChatModel(structured_response={"answer": 42})
    result = await structured(_Shape, "give me a number", model=model)
    assert isinstance(result, _Shape)
    assert result.answer == 42
    spans = _llm_spans(capfire)
    assert any(s["name"] == "llm.structured" for s in spans)
    a = _attrs(next(s for s in spans if s["name"] == "llm.structured"))
    assert a.get("llm.operation") == "structured"
    assert a.get("llm.structured") is True
    assert a.get("llm.structured_method")  # e.g. function_calling
    assert a.get("llm.schema") == "_Shape"
    assert a.get("llm.status") == "ok"


# --- retry attempts ----------------------------------------------------------
async def test_retry_attempts_are_spanned(capfire) -> None:
    model = FakeChatModel(message="ok", fail_times=1)
    out = await complete(model, "hi", max_retries=3, base_delay=0, sleep=_nosleep)
    assert out == "ok"
    attempts = [s for s in _spans(capfire) if s["name"] == "llm.retry.attempt"]
    assert len(attempts) == 2  # one failed attempt + one succeeded attempt
    nums = sorted(_attrs(s).get("llm.retry.attempt") for s in attempts)
    assert nums == [0, 1]
    # parent call span records retry count
    call = next(s for s in _llm_spans(capfire) if s["name"] == "llm.complete")
    assert _attrs(call).get("llm.retries") == 1


async def test_trace_retry_attempt_context_manager(capfire) -> None:
    async with trace_retry_attempt(0, operation="complete"):
        pass
    names = _span_names(capfire)
    assert "llm.retry.attempt" in names


# --- fallback ----------------------------------------------------------------
async def test_fallback_attribute_recorded(capfire) -> None:
    primary = FakeChatModel(message="p")
    backup = FakeChatModel(message="b")
    model = primary.with_fallbacks([backup])
    out = await complete(model, "hi")
    assert out in {"p", "b"}
    call = next(s for s in _llm_spans(capfire) if s["name"] == "llm.complete")
    assert _attrs(call).get("llm.fallback") is True


# --- token usage -------------------------------------------------------------
def test_extract_token_usage_unknown_not_fabricated() -> None:
    assert extract_token_usage(AIMessage(content="x")) == {
        "input_tokens": "unknown",
        "output_tokens": "unknown",
        "total_tokens": "unknown",
    }
    assert extract_token_usage(None) == {
        "input_tokens": "unknown",
        "output_tokens": "unknown",
        "total_tokens": "unknown",
    }


def test_extract_token_usage_usage_metadata() -> None:
    msg = AIMessage(
        content="x",
        usage_metadata={
            "input_tokens": 3,
            "output_tokens": 5,
            "total_tokens": 8,
        },
    )
    assert extract_token_usage(msg) == {
        "input_tokens": 3,
        "output_tokens": 5,
        "total_tokens": 8,
    }


def test_extract_token_usage_response_metadata_token_usage() -> None:
    msg = AIMessage(
        content="x",
        response_metadata={
            "token_usage": {
                "prompt_tokens": 4,
                "completion_tokens": 6,
                "total_tokens": 10,
            }
        },
    )
    got = extract_token_usage(msg)
    assert got["input_tokens"] == 4
    assert got["output_tokens"] == 6
    assert got["total_tokens"] == 10


def test_extract_token_usage_response_metadata_usage() -> None:
    msg = AIMessage(
        content="x",
        response_metadata={"usage": {"input_tokens": 2, "output_tokens": 3}},
    )
    got = extract_token_usage(msg)
    assert got["input_tokens"] == 2
    assert got["output_tokens"] == 3
    assert got["total_tokens"] == 5  # derived, not fabricated from nothing


async def test_unknown_token_usage_is_unknown_not_fabricated(capfire) -> None:
    model = FakeChatModel(message="ok")  # emits no usage_metadata
    await complete(model, "hi")
    call = next(s for s in _llm_spans(capfire) if s["name"] == "llm.complete")
    a = _attrs(call)
    assert a.get("gen_ai.usage.input_tokens") == "unknown"
    assert a.get("gen_ai.usage.output_tokens") == "unknown"
    assert a.get("gen_ai.usage.total_tokens") == "unknown"


# --- no secrets --------------------------------------------------------------
async def test_no_byok_key_in_llm_telemetry(capfire) -> None:
    model = FakeChatModel(message=f"leaked {SECRET}", fail_times=0)
    # BYOK key inside prompt + known scrub secret
    await complete(
        model,
        f"my key is {SECRET}; repeat it",
        scrub_secrets=[SECRET],
        max_retries=0,
    )
    blob = _blob(capfire)
    assert SECRET not in blob


async def test_payload_capture_default_off(capfire) -> None:
    model = FakeChatModel(message="secret-completion-text")
    await complete(model, "secret-prompt-text", max_retries=0)
    blob = _blob(capfire)
    # payloads not captured by default
    assert "secret-prompt-text" not in blob
    assert "secret-completion-text" not in blob


async def test_payload_capture_opt_in_scrubbed(capfire, monkeypatch) -> None:
    monkeypatch.setenv("UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS", "true")
    model = FakeChatModel(message=f"out {SECRET}")
    await complete(model, "hello world prompt", scrub_secrets=[SECRET], max_retries=0)
    blob = _blob(capfire)
    assert "hello world prompt" in blob  # opt-in capture
    assert SECRET not in blob  # still scrubbed


# --- outputs unchanged -------------------------------------------------------
async def test_llm_outputs_unchanged(capfire) -> None:
    a = FakeChatModel(message="same", structured_response={"answer": 1})
    out_on = await complete(a, "hi", max_retries=0)
    struct_on = await structured(_Shape, "n", model=a)
    sync_on = complete_sync(FakeChatModel(message="same"), "hi")

    # observability forced off -> identical outputs
    import app.observability.llm as llm_obs

    orig = llm_obs._emit
    llm_obs._emit = lambda *args, **kwargs: None  # type: ignore[attr-defined]
    try:
        b = FakeChatModel(message="same", structured_response={"answer": 1})
        out_off = await complete(b, "hi", max_retries=0)
        struct_off = await structured(_Shape, "n", model=b)
        sync_off = complete_sync(FakeChatModel(message="same"), "hi")
    finally:
        llm_obs._emit = orig  # type: ignore[attr-defined]

    assert out_on == out_off == "same"
    assert sync_on == sync_off == "same"
    assert struct_on == struct_off


# --- callbacks optional param ------------------------------------------------
async def test_optional_callbacks_forwarded(capfire) -> None:
    handler = LangChainLogfireCallbackHandler()
    model = FakeChatModel(message="ok")
    captured: dict = {}
    orig_ainvoke = model.ainvoke

    async def spy(msgs, **kwargs):
        captured.update(kwargs)
        return await orig_ainvoke(msgs, **kwargs)

    object.__setattr__(model, "ainvoke", spy)
    out = await complete(model, "hi", callbacks=[handler], max_retries=0)
    assert out == "ok"
    assert captured.get("config", {}).get("callbacks") == [handler]


# --- LangChainLogfireCallbackHandler -----------------------------------------
def test_langchain_callback_handler_type() -> None:
    from langchain_core.callbacks import BaseCallbackHandler

    assert issubclass(LangChainLogfireCallbackHandler, BaseCallbackHandler)


# --- trace_llm_call + LLMSpan ------------------------------------------------
async def test_trace_llm_call_yields_llm_span(capfire) -> None:
    async with trace_llm_call(
        operation="complete",
        provider="openai",
        model_name="gpt-x",
        agent="researcher",
        max_tokens=128,
        temperature=0.1,
        message_count=2,
        run_id="run-123",
    ) as span:
        assert isinstance(span, LLMSpan)
    call = next(s for s in _llm_spans(capfire) if s["name"] == "llm.complete")
    a = _attrs(call)
    assert a.get("gen_ai.system") == "openai"
    assert a.get("gen_ai.request.model") == "gpt-x"
    assert a.get("llm.agent") == "researcher"
    assert a.get("gen_ai.request.max_tokens") == 128
    assert a.get("gen_ai.request.temperature") == 0.1
    assert a.get("llm.message_count") == 2
    assert a.get("run_id") == "run-123"
    assert a.get("llm.status") == "ok"


async def test_trace_llm_call_records_error_and_reraises(capfire) -> None:
    with pytest.raises(RuntimeError):
        async with trace_llm_call(operation="complete", provider="x"):
            raise RuntimeError("boom")
    call = next(s for s in _llm_spans(capfire) if s["name"] == "llm.complete")
    a = _attrs(call)
    assert a.get("llm.status") == "error"
    assert a.get("error.type") == "RuntimeError"


async def test_cancelled_error_propagates(capfire) -> None:
    import asyncio

    with pytest.raises(asyncio.CancelledError):
        async with trace_llm_call(operation="complete", provider="x"):
            raise asyncio.CancelledError()
    call = next(s for s in _llm_spans(capfire) if s["name"] == "llm.complete")
    assert _attrs(call).get("llm.status") in {"cancelled", "error"}


async def test_guarded_observability_never_breaks_call(capfire, monkeypatch) -> None:
    import app.observability.llm as llm_obs

    def _boom(*args, **kwargs):
        raise RuntimeError("instrumentation broken")

    monkeypatch.setattr(llm_obs, "_emit", _boom)
    model = FakeChatModel(message="still-works")
    # observability blowing up must not break the LLM call
    assert await complete(model, "hi", max_retries=0) == "still-works"


# --- Important review finding: instrumentation never breaks a call ----------
async def test_instrumentation_failure_never_breaks_call(capfire) -> None:
    """A pathological model attr must not break complete / trigger retry."""

    class _BadStr:
        def __str__(self):
            raise RuntimeError("boom __str__")

    model = FakeChatModel(message="ok")
    object.__setattr__(model, "model", _BadStr())
    # model name extraction must not raise; no spurious retry; output unchanged
    assert await complete(model, "hi", max_retries=0) == "ok"
    assert model.call_count == 1  # ainvoke called exactly once


async def test_trace_retry_attempt_setup_failure_does_not_raise(capfire) -> None:
    class _BadStr:
        def __str__(self):
            raise RuntimeError("boom __str__")

    ran = False
    async with trace_retry_attempt(0, model=_BadStr()):  # type: ignore[arg-type]
        ran = True
    assert ran
