"""Task 8: LLM metrics (spec §14; builds on Task 7 + Task 5 infra).

`app.observability.llm` records from `app.observability.metrics.record_llm_call`
at span close. `upgrade_pilot.llm.calls`, `.errors`, `.retries`, `.fallbacks`,
`.structured`, `.duration`, `.tokens.input`, `.tokens.output`, `.tokens.total`;
OTel `gen_ai.client.token.usage`, `gen_ai.client.operation.duration`. Low-
cardinality attrs ONLY (`gen_ai.system`, `gen_ai.request.model`, `llm.agent`,
`llm.operation`, `llm.structured`, `error.type`); no `run_id`/prompt text.
Unknown tokens are NOT counted (never fabricated 0).
"""

from __future__ import annotations

import logfire
import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel

from app.llm.fake import FakeChatModel
from app.llm.provider import complete
from app.llm.structured import structured
from app.observability import metrics

LLM_CALLS = "upgrade_pilot.llm.calls"
LLM_ERRORS = "upgrade_pilot.llm.errors"
LLM_RETRIES = "upgrade_pilot.llm.retries"
LLM_FALLBACKS = "upgrade_pilot.llm.fallbacks"
LLM_STRUCTURED = "upgrade_pilot.llm.structured"
LLM_DURATION = "upgrade_pilot.llm.duration"
LLM_TOKENS_INPUT = "upgrade_pilot.llm.tokens.input"
LLM_TOKENS_OUTPUT = "upgrade_pilot.llm.tokens.output"
LLM_TOKENS_TOTAL = "upgrade_pilot.llm.tokens.total"
GEN_AI_TOKEN_USAGE = "gen_ai.client.token.usage"
GEN_AI_OPERATION_DURATION = "gen_ai.client.operation.duration"

BOUNDED = {
    "gen_ai.system",
    "gen_ai.request.model",
    "llm.agent",
    "llm.operation",
    "llm.structured",
    "error.type",
    "gen_ai.token.type",
}
FORBIDDEN = {
    "run_id",
    "runId",
    "prompt",
    "completion",
    "message",
    "messages",
    "raw",
    "text",
    "gen_ai.prompt",
    "gen_ai.completion",
    "repo_path",
    "dep",
}


def _metric(capfire, name) -> dict | None:
    for m in capfire.get_collected_metrics():
        if m.get("name") == name:
            return m
    return None


def _names(capfire) -> set[str]:
    return {m.get("name") for m in capfire.get_collected_metrics()}


def _sum(m: dict) -> float:
    total = 0.0
    for dp in m.get("data", {}).get("data_points", []):
        total += dp.get("value", 0) or 0
    return total


def _attrs_all(m: dict) -> list[dict]:
    return [dp.get("attributes", {}) for dp in m.get("data", {}).get("data_points", [])]


async def _nosleep(_delay: float) -> None:
    return None


class _Shape(BaseModel):
    answer: int


# --- calls / errors / retries / fallbacks / structured -----------------------
async def test_llm_calls_errors_retries_fallbacks_structured_counted(capfire) -> None:
    # success call
    await complete(FakeChatModel(message="ok"), "hi", max_retries=0)
    # retry call (1 retry -> 1 extra attempt)
    await complete(
        FakeChatModel(message="ok", fail_times=1),
        "hi",
        max_retries=3,
        base_delay=0,
        sleep=_nosleep,
    )
    # fallback model
    await complete(
        FakeChatModel(message="p").with_fallbacks([FakeChatModel(message="b")]),
        "hi",
        max_retries=0,
    )
    # structured call
    await structured(
        _Shape, "n", model=FakeChatModel(structured_response={"answer": 1})
    )
    # error call
    with pytest.raises(RuntimeError):
        await complete(
            FakeChatModel(error="boom", fail_times=99),
            "hi",
            max_retries=0,
        )

    ms = capfire.get_collected_metrics()
    names = {m.get("name") for m in ms}
    assert LLM_CALLS in names
    assert LLM_ERRORS in names
    assert LLM_RETRIES in names
    assert LLM_FALLBACKS in names
    assert LLM_STRUCTURED in names

    def _sum_named(name):
        total = 0.0
        for m in ms:
            if m.get("name") == name:
                total += _sum(m)
        return total

    assert _sum_named(LLM_CALLS) >= 4
    assert _sum_named(LLM_ERRORS) >= 1
    assert _sum_named(LLM_RETRIES) >= 1
    assert _sum_named(LLM_FALLBACKS) >= 1
    assert _sum_named(LLM_STRUCTURED) >= 1


# --- duration ----------------------------------------------------------------
async def test_llm_duration_recorded(capfire) -> None:
    await complete(FakeChatModel(message="ok"), "hi", max_retries=0)
    ms = capfire.get_collected_metrics()
    names = {m.get("name") for m in ms}
    assert LLM_DURATION in names
    assert GEN_AI_OPERATION_DURATION in names
    m = next((x for x in ms if x.get("name") == LLM_DURATION), None)
    assert m is not None
    dps = m.get("data", {}).get("data_points", [])
    assert dps
    # histogram has count
    assert any(dp.get("count", 0) >= 1 for dp in dps)


# --- token usage -------------------------------------------------------------
async def test_token_usage_metrics_recorded(capfire) -> None:
    msg = AIMessage(
        content="ok",
        usage_metadata={"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
    )

    class UsageModel(FakeChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
            from langchain_core.outputs import ChatGeneration, ChatResult

            return ChatResult(generations=[ChatGeneration(message=msg)])

    await complete(UsageModel(message="ok"), "hi", max_retries=0)

    ms = capfire.get_collected_metrics()
    names = {m.get("name") for m in ms}
    assert LLM_TOKENS_INPUT in names
    assert LLM_TOKENS_OUTPUT in names
    assert LLM_TOKENS_TOTAL in names
    assert GEN_AI_TOKEN_USAGE in names

    def _sum_named(name):
        total = 0.0
        for m in ms:
            if m.get("name") == name:
                total += _sum(m)
        return total

    assert _sum_named(LLM_TOKENS_INPUT) == 3
    assert _sum_named(LLM_TOKENS_OUTPUT) == 5
    assert _sum_named(LLM_TOKENS_TOTAL) == 8


async def test_unknown_tokens_are_not_counted(capfire) -> None:
    await complete(FakeChatModel(message="ok"), "hi", max_retries=0)  # no usage
    names = _names(capfire)
    # unknown tokens are NOT recorded as 0 / not counted
    assert LLM_TOKENS_INPUT not in names
    assert LLM_TOKENS_OUTPUT not in names
    assert LLM_TOKENS_TOTAL not in names
    assert GEN_AI_TOKEN_USAGE not in names


# --- bounded attributes ------------------------------------------------------
async def test_metric_attributes_are_bounded(capfire) -> None:
    await complete(
        FakeChatModel(message="ok", fail_times=1),
        "secret prompt text that must not appear",
        max_retries=1,
        base_delay=0,
        sleep=_nosleep,
    )
    logfire.force_flush()
    upgrade_metrics = [
        m
        for m in capfire.get_collected_metrics()
        if m.get("name", "").startswith("upgrade_pilot.llm.")
    ]
    assert upgrade_metrics
    for m in upgrade_metrics:
        for attrs in _attrs_all(m):
            keys = set(attrs.keys())
            assert keys <= BOUNDED, f"{m['name']} has unbounded attrs {keys - BOUNDED}"
            assert not (keys & FORBIDDEN), f"{m['name']} leaks {keys & FORBIDDEN}"
            blob = str(attrs)
            assert "secret prompt text" not in blob
    # gen_ai semconv metrics bounded too
    for m in capfire.get_collected_metrics():
        if m.get("name", "").startswith("gen_ai."):
            for attrs in _attrs_all(m):
                keys = set(attrs.keys())
                assert not (keys & FORBIDDEN), f"{m['name']} leaks {keys & FORBIDDEN}"
                assert "secret prompt text" not in str(attrs)


async def test_gen_ai_semconv_names_present(capfire) -> None:
    await complete(FakeChatModel(message="ok"), "hi", max_retries=0)
    names = _names(capfire)
    # gen_ai operation duration always emitted
    assert GEN_AI_OPERATION_DURATION in names


# --- recorder direct ---------------------------------------------------------
def test_record_llm_call_recorder_low_cardinality(capfire) -> None:
    metrics.record_llm_call(
        provider="openai",
        model="gpt-x",
        agent="researcher",
        operation="complete",
        structured=False,
        duration=0.01,
        status="ok",
        input_tokens=1,
        output_tokens=2,
        total_tokens=3,
        run_id="should-be-dropped",  # forbidden -> dropped
        prompt="should-be-dropped",  # forbidden -> dropped
    )
    ms = capfire.get_collected_metrics()
    assert LLM_CALLS in {m.get("name") for m in ms}
    m = next((x for x in ms if x.get("name") == LLM_CALLS), None)
    assert m is not None
    for attrs in _attrs_all(m):
        assert "run_id" not in attrs
        assert "prompt" not in attrs
        assert not (set(attrs.keys()) & FORBIDDEN)
