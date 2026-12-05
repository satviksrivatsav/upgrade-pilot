"""Task 9: LangGraph pipeline spans + run correlation (spec §14).

`app.observability.tracing`: `span` (sync + async CM), `traced` (sync + async
decorator, `functools.wraps`), `graph_node_span`, `traced_node`, `run_span`.
Guarded; instrumentation never breaks a node/request/run; scrubbed attributes;
no secrets; `asyncio.CancelledError` re-raised (never swallowed); `traced` logs
`logfire.exception` + re-raises `Exception`, logs cancellation + re-raises
`asyncio.CancelledError`; `run_id` set from state when available; no routing
change. Nested spans api → `_drive` → graph node → llm; run-id correlation.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.observability.tracing import (
    graph_node_span,
    run_span,
    span,
    traced,
    traced_node,
)


# --- helpers -----------------------------------------------------------------
def _spans(capfire) -> list[dict]:
    return capfire.exporter.exported_spans_as_dict()


def _named(spans: list[dict], name: str) -> list[dict]:
    return [s for s in spans if s.get("name") == name]


def _attrs(s: dict) -> dict:
    return s.get("attributes", {})


def _logs(capfire) -> str:
    # logfire.exception/info emit OTel log-spans on `exporter`; logging handler
    # records go to `log_exporter`; check both.
    return json.dumps(
        capfire.log_exporter.exported_logs_as_dicts(), default=str
    ) + json.dumps(_spans(capfire), default=str)


def _spans_json(capfire) -> str:
    return json.dumps(_spans(capfire), default=str)


# --- span / traced -----------------------------------------------------------
def test_span_sync_context_manager(capfire) -> None:
    with span("s", kind="x"):
        pass
    names = [s["name"] for s in _spans(capfire)]
    assert "s" in names
    s = _named(_spans(capfire), "s")[0]
    assert s["end_time"] is not None  # span closed


async def test_span_async_context_manager(capfire) -> None:
    async with span("as", kind="x"):
        await asyncio.sleep(0)
    names = [s["name"] for s in _spans(capfire)]
    assert "as" in names


def test_traced_sync_decorator_functools_wraps(capfire) -> None:
    @traced("work")
    def work(a: int, b: int = 2) -> int:
        """docstring"""
        return a + b

    assert work(1, b=3) == 4
    assert work.__name__ == "work"
    assert work.__doc__ == "docstring"
    assert "work" in [s["name"] for s in _spans(capfire)]


async def test_traced_async_decorator(capfire) -> None:
    @traced("awork")
    async def awork(x: int) -> int:
        await asyncio.sleep(0)
        return x * 2

    assert await awork(2) == 4
    assert awork.__name__ == "awork"
    assert "awork" in [s["name"] for s in _spans(capfire)]


# --- cancellation + error paths ----------------------------------------------
async def test_cancel_path_closes_span_and_propagates(capfire) -> None:
    @traced("cancellable")
    async def cancellable() -> None:
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await cancellable()

    s = _named(_spans(capfire), "cancellable")
    assert s, "span must be emitted on cancellation"
    assert s[0]["end_time"] is not None, "span must be closed on cancellation"
    assert "cancel" in _logs(capfire).lower()


async def test_error_path_logs_exception_and_reraises(capfire) -> None:
    @traced("boom")
    async def boom() -> None:
        raise RuntimeError("kapow")

    with pytest.raises(RuntimeError, match="kapow"):
        await boom()

    s = _named(_spans(capfire), "boom")
    assert s and s[0]["end_time"] is not None
    blob = _logs(capfire)
    assert "kapow" in blob  # scrubbed exception message recorded
    assert "RuntimeError" in blob or "error_type" in blob


def test_traced_sync_error_path_reraises(capfire) -> None:
    @traced("syncboom")
    def syncboom() -> None:
        raise ValueError("nope")

    with pytest.raises(ValueError, match="nope"):
        syncboom()
    assert _named(_spans(capfire), "syncboom")


async def test_cancelled_error_not_swallowed_when_nested(capfire) -> None:
    @traced("inner")
    async def inner() -> None:
        raise asyncio.CancelledError()

    @traced("outer")
    async def outer() -> None:
        await inner()

    with pytest.raises(asyncio.CancelledError):
        await outer()
    assert _named(_spans(capfire), "inner") and _named(_spans(capfire), "outer")


# --- run correlation + graph node spans --------------------------------------
def test_run_span_run_id(capfire) -> None:
    with run_span("r-123", kind="run"):
        pass
    s = _named(_spans(capfire), "run")
    assert s and _attrs(s[0]).get("run_id") == "r-123"


def test_graph_node_span_sets_run_id_from_state(capfire) -> None:
    with graph_node_span("migration", {"run_id": "r-9"}):
        pass
    s = _named(_spans(capfire), "graph.node.migration")
    assert s and _attrs(s[0]).get("run_id") == "r-9"
    assert _attrs(s[0]).get("node") == "migration"


def test_graph_node_span_no_run_id_when_absent(capfire) -> None:
    with graph_node_span("migration", {"other": 1}):
        pass
    s = _named(_spans(capfire), "graph.node.migration")
    assert s and "run_id" not in _attrs(s[0])


def test_no_secrets_in_span_attributes(capfire) -> None:
    secret = "sk-secret-ABCDEF123456"
    with span("scrub", run_id="r", api_key=secret, note=f"key is {secret}"):
        pass
    blob = _spans_json(capfire)
    assert secret not in blob


# --- nested hierarchy --------------------------------------------------------
async def test_nested_span_hierarchy(capfire) -> None:
    # api -> _drive -> graph node -> llm
    with span("api"):
        async with run_span("r-1"):
            with graph_node_span("migration", {"run_id": "r-1"}), span("llm.complete"):
                await asyncio.sleep(0)

    spans = _spans(capfire)
    api = _named(spans, "api")[0]
    run = _named(spans, "run")[0]
    node = _named(spans, "graph.node.migration")[0]
    llm = _named(spans, "llm.complete")[0]

    trace_id = api["context"]["trace_id"]
    assert run["context"]["trace_id"] == trace_id
    assert node["context"]["trace_id"] == trace_id
    assert llm["context"]["trace_id"] == trace_id

    assert run["parent"]["span_id"] == api["context"]["span_id"]
    assert node["parent"]["span_id"] == run["context"]["span_id"]
    assert llm["parent"]["span_id"] == node["context"]["span_id"]
    assert _attrs(node).get("run_id") == "r-1"


def test_run_id_correlation_on_nested_spans(capfire) -> None:
    with (
        run_span("run-42"),
        graph_node_span("a", {"run_id": "run-42"}),
        span("child", run_id="run-42"),
    ):
        pass
    spans = _spans(capfire)
    assert len(spans) >= 3
    trace_ids = {s["context"]["trace_id"] for s in spans}
    assert len(trace_ids) == 1
    for s in spans:
        assert _attrs(s).get("run_id") == "run-42"


# --- traced_node + real LangGraph --------------------------------------------
async def test_graph_nodes_emit_spans(capfire) -> None:
    g = StateGraph(dict)

    async def a(state):
        return {"x": 1}

    async def b(state):
        return {"y": 2}

    g.add_node("a", traced_node("a", a))
    g.add_node("b", traced_node("b", b))
    g.add_edge(START, "a")
    g.add_edge("a", "b")
    g.add_edge("b", END)
    app = g.compile(checkpointer=MemorySaver())
    await app.ainvoke({"run_id": "r-1"}, config={"configurable": {"thread_id": "t"}})

    names = [s["name"] for s in _spans(capfire)]
    assert "graph.node.a" in names
    assert "graph.node.b" in names
    a_span = _named(_spans(capfire), "graph.node.a")[0]
    assert _attrs(a_span).get("run_id") == "r-1"


async def test_interrupt_gate_span(capfire) -> None:
    g = StateGraph(dict)

    async def gate(state):
        interrupt({"gate": "gate1"})
        return {}

    g.add_node("gate1", traced_node("gate1", gate))
    g.add_edge(START, "gate1")
    g.add_edge("gate1", END)
    app = g.compile(checkpointer=MemorySaver())
    res = await app.ainvoke(
        {"run_id": "r-1"}, config={"configurable": {"thread_id": "t"}}
    )

    assert res.get("__interrupt__"), "interrupt must propagate (not swallowed)"
    s = _named(_spans(capfire), "graph.node.gate1")
    assert s, "gate node span emitted"
    assert s[0]["end_time"] is not None, "gate node span closed"


async def test_traced_node_propagates_cancellation(capfire) -> None:
    async def cancelled(state):
        raise asyncio.CancelledError()

    g = StateGraph(dict)
    g.add_node("x", traced_node("x", cancelled))
    g.add_edge(START, "x")
    g.add_edge("x", END)
    app = g.compile(checkpointer=MemorySaver())
    with pytest.raises((asyncio.CancelledError, Exception)):
        await app.ainvoke({}, config={"configurable": {"thread_id": "t"}})
    assert _named(_spans(capfire), "graph.node.x")


# --- _drive run span ---------------------------------------------------------
class _FakeGraph:
    def __init__(self, result: dict) -> None:
        self._result = result

    async def ainvoke(self, arg, config):
        return self._result


async def test_drive_wraps_in_run_span(tmp_path, capfire) -> None:
    from app.api.app import _drive, create_api_app
    from app.config import Settings
    from app.contracts import RunStatus
    from app.db import RunStore

    store = RunStore(":memory:")
    await store.init()
    await store.create_run("/tmp/repo", "dep", "1.0", "2.0", "upgrade", run_id="r1")
    app = create_api_app(
        store=store,
        artifacts_root=tmp_path / "art",
        settings=Settings(logfire_enabled=True, logfire_send_to_logfire=False),
        graph_factory=lambda **kw: _FakeGraph(
            {"status": RunStatus.SUCCESS, "events": []}
        ),
    )
    await _drive(app, "r1", initial={"run_id": "r1"})

    runs = _named(_spans(capfire), "run")
    assert runs, "_drive emits a run span"
    assert _attrs(runs[0]).get("run_id") == "r1"
    # harvest + build spans inside the run span
    names = [s["name"] for s in _spans(capfire)]
    assert "harvest" in names and "build" in names
