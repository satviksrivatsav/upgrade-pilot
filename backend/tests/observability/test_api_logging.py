"""Task 4: API step logging for every endpoint + background driver (spec §14).

`log_event(name, *, level="info", **attrs)` (structured kwargs only, never an
f-string; scrubbed); `observe_endpoint(route)` decorator; `api_span(route)`;
applied to EVERY route incl `/health`; semantic steps; `_drive`/`_harvest`/
`_build`; `asyncio.CancelledError` propagated; no behaviour change.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import logfire
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.app import _drive, create_api_app
from app.config import Settings
from app.contracts import Direction, RunStatus
from app.db import RunStore
from app.main import create_app
from app.observability import setup
from app.observability.api import log_event, observe_endpoint

SECRET = "sk-test-SECRET-abcdef0123456789"

ROUTES = [
    "/health",
    "POST /repos/inspect",
    "GET /repos/{repo_id}/checks",
    "GET /repos/{repo_id}/libraries",
    "GET /libraries/{dep}/versions",
    "GET /libraries/{dep}/current",
    "POST /runs",
    "GET /runs",
    "GET /runs/{run_id}",
    "GET /runs/{run_id}/events",
    "POST /runs/{run_id}/approvals",
    "POST /runs/{run_id}/pre-existing",
    "POST /runs/{run_id}/cancel",
    "POST /runs/{run_id}/retry",
    "GET /runs/{run_id}/artifacts",
    "GET /runs/{run_id}/evidence",
    "GET /runs/{run_id}/patch",
]


def _settings() -> Settings:
    return Settings(logfire_enabled=True, logfire_send_to_logfire=False)


def _app(monkeypatch, **kw) -> FastAPI:
    monkeypatch.setattr(setup, "_configured", True)
    return (
        create_app(settings=_settings(), **kw)
        if kw.pop("_full", False)
        else (create_api_app(settings=_settings(), **kw))
    )


def _capture(monkeypatch, mod):
    calls: list[tuple[str, dict]] = []

    def _rec(name, *, level="info", **attrs):
        calls.append((name, {"level": level, **attrs}))

    monkeypatch.setattr(mod, "log_event", _rec)
    return calls


def _names(calls):
    return [c[0] for c in calls]


# --- observe_endpoint unit ---------------------------------------------------
async def test_observe_endpoint_start_complete_and_failed(monkeypatch) -> None:
    import app.observability.api as api_mod

    calls = _capture(monkeypatch, api_mod)

    @observe_endpoint("GET /x")
    async def ok():
        return {"a": 1}

    @observe_endpoint("GET /y")
    async def boom():
        raise RuntimeError("nope")

    assert await ok() == {"a": 1}
    with pytest.raises(RuntimeError):
        await boom()
    n = _names(calls)
    assert "api.request.start" in n and "api.request.complete" in n
    assert "api.request.failed" in n
    # re-raised (not swallowed)
    assert calls


async def test_observe_endpoint_cancelled_reraises(monkeypatch) -> None:
    import app.observability.api as api_mod

    calls = _capture(monkeypatch, api_mod)

    @observe_endpoint("GET /c")
    async def cancel():
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await cancel()
    assert "api.request.cancelled" in _names(calls)


def test_log_event_never_raises(monkeypatch) -> None:
    def _boom(*a, **k):
        raise RuntimeError("logfire down")

    monkeypatch.setattr(logfire, "info", _boom)
    log_event("anything", key="value")  # no raise


def test_no_fstring_messages(monkeypatch) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(logfire, "info", lambda msg, **a: seen.append((msg, a)))
    log_event("run.created", run_id="r", repo_path="/x", dep="d")
    msg, attrs = seen[0]
    assert msg == "run.created"  # literal template, not an f-string
    assert "{run_id}" not in msg and "r" not in msg.split()
    assert attrs["run_id"] == "r"


# --- applied to every route --------------------------------------------------
def test_all_endpoints_emit_start_and_outcome(monkeypatch) -> None:
    app = create_app(settings=_settings())
    endpoints = {}
    paths = set()
    for r in app.routes:
        p = getattr(r, "path", None)
        ep = getattr(r, "endpoint", None)
        if p:
            paths.add(p)
        if ep is not None and p:
            endpoints.setdefault(p, ep)
    # every endpoint is observe_endpoint-wrapped (functools.wraps -> __wrapped__)
    for r in app.routes:
        ep = getattr(r, "endpoint", None)
        p = getattr(r, "path", None)
        if p in {"/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"}:
            continue
        if ep is not None:
            assert hasattr(ep, "__wrapped__"), p
    # /health + all api routes registered
    assert "/health" in paths
    for reg in [
        "/repos/inspect",
        "/repos/{repo_id}/checks",
        "/repos/{repo_id}/libraries",
        "/libraries/{dep}/versions",
        "/libraries/{dep}/current",
        "/runs",
        "/runs/{run_id}",
        "/runs/{run_id}/events",
        "/runs/{run_id}/approvals",
        "/runs/{run_id}/pre-existing",
        "/runs/{run_id}/cancel",
        "/runs/{run_id}/retry",
        "/runs/{run_id}/artifacts",
        "/runs/{run_id}/evidence",
        "/runs/{run_id}/patch",
    ]:
        assert reg in paths, reg
    # emission for a concrete endpoint
    import app.observability.api as api_mod

    calls = _capture(monkeypatch, api_mod)
    monkeypatch.setattr(setup, "_configured", True)
    app = create_app(settings=_settings())
    TestClient(app).get("/health")
    n = _names(calls)
    assert "api.request.start" in n and "api.request.complete" in n


def test_validation_failure_logged(monkeypatch) -> None:
    import app.observability.api as api_mod

    calls = _capture(monkeypatch, api_mod)
    monkeypatch.setattr(setup, "_configured", True)
    app = create_app(settings=_settings())
    # POST /runs without repo -> 422 inside endpoint
    r = TestClient(app).post("/runs", json={"dep": "x", "to_version": "2"})
    assert r.status_code in (422, 400)
    assert "api.request.failed" in _names(calls)


def test_api_error_logs_are_scrubbed(capfire, monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", True)

    class _Noop:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    # isolate OUR scrubbing from FastAPI/OTel raw rendering; production also
    # configures logfire ScrubbingOptions + root RedactFilter.
    monkeypatch.setattr(logfire, "instrument_fastapi", lambda *a, **k: _Noop())
    app = create_app(settings=_settings())

    from fastapi import HTTPException

    @app.get("/boom")
    @observe_endpoint("GET /boom")
    async def _boom():
        raise HTTPException(
            status_code=400, detail=f"leaking {SECRET} api_key={SECRET}"
        )

    r = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert r.status_code == 400
    logfire.force_flush()
    blob = json.dumps(
        capfire.exporter.exported_spans_as_dict(), default=str
    ) + json.dumps(capfire.log_exporter.exported_logs_as_dicts(), default=str)
    assert SECRET not in blob


# --- semantic steps ----------------------------------------------------------
class _FakeGraph:
    def __init__(self, result: dict) -> None:
        self._result = result

    async def ainvoke(self, arg, config):
        return self._result


def _factory(result: dict):
    def _f(**kw):
        return _FakeGraph(result)

    return _f


async def _mkapp(tmp_path, monkeypatch, result, events_out=None):
    monkeypatch.setattr(setup, "_configured", True)
    store = RunStore(":memory:")
    await store.init()
    app = create_api_app(
        store=store,
        artifacts_root=tmp_path / "art",
        settings=_settings(),
        graph_factory=_factory(result),
    )
    return app, store


async def _run(app, store, run_id="r1", repo="/tmp/repo"):
    await store.create_run(repo, "dep", "1.0", "2.0", Direction.UPGRADE, run_id=run_id)
    return store


async def test_run_created_and_drive_start_end_logged(tmp_path, monkeypatch) -> None:
    app, store = await _mkapp(
        tmp_path,
        monkeypatch,
        {"status": RunStatus.SUCCESS, "events": [], "current_node": "report"},
    )
    import app.api.app as app_mod

    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    await _drive(app, "r1", initial={"run_id": "r1"})
    n = _names(calls)
    assert "drive.start" in n and "drive.end" in n
    assert "harvest" in n and "build" in n
    assert "run.completed" in n


async def test_lock_acquire_and_reject_logged(tmp_path, monkeypatch) -> None:
    app, store = await _mkapp(tmp_path, monkeypatch, {"status": RunStatus.SUCCESS})
    import app.api.app as app_mod

    calls = _capture(monkeypatch, app_mod)
    # acquire first so second is rejected
    assert await store.try_acquire_repo_lock("/tmp/repo", "other")
    client = TestClient(app)
    body = {
        "repo_path": "/tmp/repo",
        "dep": "dep",
        "from_version": "1.0",
        "to_version": "2.0",
        "confirm_direction": True,
    }
    r = client.post("/runs", json=body)
    assert r.status_code == 409
    n = _names(calls)
    assert "run.lock.rejected" in n


async def test_gate_requested_and_resumed_logged(tmp_path, monkeypatch) -> None:
    intr = SimpleNamespace(value={"gate": "gate1"})
    app, store = await _mkapp(tmp_path, monkeypatch, {"__interrupt__": [intr]})
    import app.api.app as app_mod

    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    await _drive(app, "r1", initial={"run_id": "r1"})
    assert "gate.requested" in _names(calls)
    # gate.resumed: resume at the pending gate1
    app.state.interrupts["r1"] = {"gate": "gate1"}
    calls.clear()
    TestClient(app).post(
        "/runs/r1/approvals", json={"gate": "gate1", "decision": "approve"}
    )
    n = _names(calls)
    assert "gate.resumed" in n and "approval.persisted" in n


async def test_pre_existing_abort_cancelled_and_proceed_continue_logged(
    tmp_path, monkeypatch
) -> None:
    import app.api.app as app_mod

    # abort
    app, store = await _mkapp(tmp_path, monkeypatch, {"status": RunStatus.SUCCESS})
    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    app.state.interrupts["r1"] = {"gate": "pre_existing", "pre_existing": []}
    TestClient(app).post("/runs/r1/pre-existing", json={"decision": "abort"})
    assert "pre_existing.abort" in _names(calls)

    # proceed (fresh app; no in-flight drive task racing interrupts)
    app2, store2 = await _mkapp(tmp_path, monkeypatch, {"status": RunStatus.SUCCESS})
    calls.clear()
    await store2.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    app2.state.interrupts["r1"] = {"gate": "pre_existing", "pre_existing": []}
    TestClient(app2).post("/runs/r1/pre-existing", json={"decision": "proceed"})
    assert "pre_existing.proceed" in _names(calls)


async def test_cancel_retry_retrigger_artifacts_served_logged(
    tmp_path, monkeypatch
) -> None:
    app, store = await _mkapp(tmp_path, monkeypatch, {"status": RunStatus.SUCCESS})
    import app.api.app as app_mod

    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    client = TestClient(app)
    client.post("/runs/r1/cancel", json={"reason": "x"})
    assert "run.cancel" in _names(calls) and "run.cancelled" in _names(calls)
    client.get("/runs/r1/artifacts")
    assert "artifacts.served" in _names(calls)
    # retry on a cancelled run
    calls.clear()
    client.post("/runs/r1/retry", json={"extra_budget": 1})
    assert "retry.retrigger" in _names(calls)


async def test_sse_open_replay_live_close_logged(tmp_path, monkeypatch) -> None:
    app, store = await _mkapp(
        tmp_path,
        monkeypatch,
        {"status": RunStatus.SUCCESS, "events": [], "current_node": "report"},
    )
    import app.api.app as app_mod

    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    await store.append_event("r1", "run.created", {})
    client = TestClient(app)
    with client.stream("GET", "/runs/r1/events?follow=false") as resp:
        list(resp.iter_text())
    n = _names(calls)
    assert "sse.open" in n and "sse.replay" in n and "sse.close" in n


async def test_run_completed_cancelled_error_logged(tmp_path, monkeypatch) -> None:
    import app.api.app as app_mod

    # completed
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )
    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    await _drive(app, "r1", initial={"run_id": "r1"})
    assert "run.completed" in _names(calls)
    # error
    calls.clear()
    app2, store2 = await _mkapp(tmp_path, monkeypatch, {"status": RunStatus.SUCCESS})

    class _ErrGraph:
        async def ainvoke(self, arg, config):
            raise RuntimeError("boom")

    app2.state.graph_factory = lambda **kw: _ErrGraph()
    await store2.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    await _drive(app2, "r1", initial={"run_id": "r1"})
    assert "run.error" in _names(calls)


async def test_harvest_and_build_logged(tmp_path, monkeypatch) -> None:
    app, store = await _mkapp(
        tmp_path,
        monkeypatch,
        {"status": RunStatus.SUCCESS, "events": [], "current_node": "report"},
    )
    import app.api.app as app_mod

    calls = _capture(monkeypatch, app_mod)
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    await _drive(app, "r1", initial={"run_id": "r1"})
    n = _names(calls)
    assert "harvest" in n and "build" in n


async def test_cancelled_error_propagates(tmp_path, monkeypatch) -> None:
    app, store = await _mkapp(tmp_path, monkeypatch, {"status": RunStatus.SUCCESS})

    class _CancelGraph:
        async def ainvoke(self, arg, config):
            raise asyncio.CancelledError()

    app.state.graph_factory = lambda **kw: _CancelGraph()
    await store.create_run(
        "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
    )
    with pytest.raises(asyncio.CancelledError):
        await _drive(app, "r1", initial={"run_id": "r1"})


def test_safe_exception_run_not_silent(monkeypatch) -> None:
    """Important: `_safe_exception_run` must not swallow silently."""
    import app.api.app as app_mod

    logged: list[str] = []

    def _boom(*a, **k):
        raise RuntimeError("logfire down")

    monkeypatch.setattr(app_mod.logfire, "exception", _boom)
    monkeypatch.setattr(app_mod, "_safe_log", lambda action: logged.append(action))
    app_mod._safe_exception_run("r1", "scrubbed-msg")  # no raise
    assert logged, "instrumentation failure must be logged, not swallowed silently"
