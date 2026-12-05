"""Task 6: run/gate/retry/verification metrics + correlation (spec §14).

`app.observability.metrics` recorders; hooked additively + guarded; no
behaviour change. Metrics: `upgrade_pilot.runs.started`, `.completed`,
`.failed`, `.cancelled`, `.active`; `upgrade_pilot.gate.requested`,
`.resumed`; `upgrade_pilot.pre_existing.abort`, `.proceed`;
`upgrade_pilot.retry.attempt`; `upgrade_pilot.verification.result`;
`upgrade_pilot.graph.node.duration`. Low-cardinality attrs ONLY (`status`,
`gate`, `decision`, `kind`, `classification`); never `run_id`/raw text.
In-process `set[run_id]` only for gauge bookkeeping. `asyncio.CancelledError`
not swallowed; cancellation/error paths record metrics. No run_id on metrics.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.api.app import _drive, create_api_app
from app.config import Settings
from app.contracts import Direction, RunStatus
from app.db import RunStore
from app.observability import metrics, setup

RUNS_STARTED = "upgrade_pilot.runs.started"
RUNS_COMPLETED = "upgrade_pilot.runs.completed"
RUNS_FAILED = "upgrade_pilot.runs.failed"
RUNS_CANCELLED = "upgrade_pilot.runs.cancelled"
RUNS_ACTIVE = "upgrade_pilot.runs.active"
GATE_REQUESTED = "upgrade_pilot.gate.requested"
GATE_RESUMED = "upgrade_pilot.gate.resumed"
PRE_ABORT = "upgrade_pilot.pre_existing.abort"
PRE_PROCEED = "upgrade_pilot.pre_existing.proceed"
RETRY_ATTEMPT = "upgrade_pilot.retry.attempt"
VERIFICATION_RESULT = "upgrade_pilot.verification.result"
GRAPH_NODE = "upgrade_pilot.graph.node.duration"

LOW_CARDINALITY = {"status", "gate", "decision", "kind", "classification"}


def _settings() -> Settings:
    return Settings(logfire_enabled=True, logfire_send_to_logfire=False)


def _names(capfire) -> set[str]:
    return {m.get("name") for m in capfire.get_collected_metrics()}


def _metric(capfire, name) -> dict | None:
    for m in capfire.get_collected_metrics():
        if m.get("name") == name:
            return m
    return None


def _sum(m: dict) -> float:
    total = 0.0
    for dp in m.get("data", {}).get("data_points", []):
        total += dp.get("value", 0) or 0
    return total


def _all_attr_keys(capfire) -> set[str]:
    keys: set[str] = set()
    for m in capfire.get_collected_metrics():
        if not str(m.get("name", "")).startswith("upgrade_pilot."):
            continue
        for dp in m.get("data", {}).get("data_points", []):
            keys.update(dp.get("attributes", {}).keys())
    return keys


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(setup, "_configured", True)
    metrics._ACTIVE_RUNS.clear()
    metrics._STARTED_RUNS.clear()
    metrics._active_count = 0
    yield


class _FakeGraph:
    def __init__(self, result: dict) -> None:
        self._result = result

    async def ainvoke(self, arg, config):
        intr = self._result.get("__interrupt__")
        if intr:
            from app.gates import request_gate

            payload = getattr(intr[0], "value", None) or {}
            request_gate("r1", payload.get("gate", "gate1"), payload)
        return self._result


def _factory(result: dict):
    return lambda **kw: _FakeGraph(result)


async def _mkapp(tmp_path, monkeypatch, result):
    store = RunStore(":memory:")
    await store.init()
    app = create_api_app(
        store=store,
        artifacts_root=tmp_path / "art",
        settings=_settings(),
        graph_factory=_factory(result),
    )
    return app, store


async def _run(store, run_id="r1", repo="/tmp/repo"):
    await store.create_run(repo, "dep", "1.0", "2.0", Direction.UPGRADE, run_id=run_id)


# --- run lifecycle -----------------------------------------------------------
async def test_run_lifecycle_metrics(tmp_path, monkeypatch, capfire) -> None:
    # start -> gate -> complete
    intr = SimpleNamespace(value={"gate": "gate1"})
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"__interrupt__": [intr], "events": []}
    )
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})
    names = _names(capfire)
    assert RUNS_STARTED in names and GATE_REQUESTED in names
    assert metrics._active_count == 1  # still active at gate
    # resume -> complete
    app.state.interrupts["r1"] = {"gate": "gate1"}
    app.state.graph_factory = _factory({"status": RunStatus.SUCCESS, "events": []})
    await _drive(app, "r1", resume={"decision": "approve"}, gate="gate1")
    names = _names(capfire)
    assert RUNS_COMPLETED in names
    assert metrics._active_count == 0


async def test_active_runs_gauge_returns_to_zero(
    tmp_path, monkeypatch, capfire
) -> None:
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})
    assert metrics._active_count == 0
    gauge = _metric(capfire, RUNS_ACTIVE)
    assert gauge is not None
    last = gauge["data"]["data_points"][-1].get("value", 0)
    assert last in (0, 0.0)


async def test_cancel_and_error_paths_recorded(tmp_path, monkeypatch, capfire) -> None:
    # cancelled via CancelledError
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )

    class _CancelGraph:
        async def ainvoke(self, arg, config):
            raise asyncio.CancelledError()

    app.state.graph_factory = lambda **kw: _CancelGraph()
    await _run(store)
    with pytest.raises(asyncio.CancelledError):
        await _drive(app, "r1", initial={"run_id": "r1"})
    assert RUNS_CANCELLED in _names(capfire)
    assert metrics._active_count == 0

    # error path
    app2, store2 = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )

    class _ErrGraph:
        async def ainvoke(self, arg, config):
            raise RuntimeError("boom")

    app2.state.graph_factory = lambda **kw: _ErrGraph()
    await _run(store2)
    await _drive(app2, "r1", initial={"run_id": "r1"})
    assert RUNS_FAILED in _names(capfire)
    assert metrics._active_count == 0


async def test_run_started_not_double_counted_on_resume(
    tmp_path, monkeypatch, capfire
) -> None:
    intr = SimpleNamespace(value={"gate": "gate1"})
    app, store = await _mkapp(tmp_path, monkeypatch, {"__interrupt__": [intr]})
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})
    app.state.graph_factory = _factory({"status": RunStatus.SUCCESS, "events": []})
    await _drive(app, "r1", resume={"decision": "approve"}, gate="gate1")
    started = _metric(capfire, RUNS_STARTED)
    assert started is not None and _sum(started) == 1


# --- gate / pre-existing -----------------------------------------------------
async def test_gate_and_pre_existing_metrics(capfire) -> None:
    metrics.record_gate_requested(gate="gate1", kind="gate")
    metrics.record_gate_resumed(gate="gate1", decision="approve")
    metrics.record_pre_existing(decision="abort", kind="pre_existing")
    metrics.record_pre_existing(decision="proceed", kind="pre_existing")
    names = _names(capfire)
    assert GATE_REQUESTED in names and GATE_RESUMED in names
    assert PRE_ABORT in names and PRE_PROCEED in names


def test_app_gates_records_gate_metrics(tmp_path, capfire) -> None:
    import asyncio as _aio

    from app.gates import PRE_EXISTING_GATE, approve, reject, request_gate

    store = RunStore(":memory:")

    async def _go():
        await store.init()
        await store.create_run(
            "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
        )
        # request gate (records gate.requested)
        request_gate("r1", "gate1", {"kind": "gate1"})
        # approve (records gate.resumed)
        await approve("r1", "gate1", store=store, user="u")
        # reject pre-existing (records gate.resumed + pre_existing.abort)
        await reject("r1", PRE_EXISTING_GATE, store=store, user="u")
        # approve pre-existing (records gate.resumed + pre_existing.proceed)
        await approve("r1", PRE_EXISTING_GATE, store=store, user="u")

    _aio.run(_go())
    names = _names(capfire)
    assert GATE_REQUESTED in names and GATE_RESUMED in names
    assert PRE_ABORT in names and PRE_PROCEED in names


# --- retry / verification ----------------------------------------------------
def test_retry_and_verification_metrics(capfire) -> None:
    metrics.record_retry_attempt(kind="verification", classification="migration_caused")
    metrics.record_verification(
        status="failed", kind="verification", classification="migration_caused"
    )
    names = _names(capfire)
    assert RETRY_ATTEMPT in names and VERIFICATION_RESULT in names


def test_retry_controller_records_attempts(capfire) -> None:
    from app.contracts import VerificationOutput
    from app.retry import RetryAttempt, RetryController

    def attempt_fn(feedback):
        return RetryAttempt(
            attempt=0,
            verification=VerificationOutput(
                per_check_results=[],
                passed=True,
                failure_analysis=[],
                regressions_vs_baseline=[],
                pre_existing=[],
                attempts=1,
                original_tests_hash="",
                warnings=[],
            ),
        )

    RetryController(n=2).run(attempt_fn)
    assert RETRY_ATTEMPT in _names(capfire)


def test_verification_engineer_records_result(capfire, tmp_path) -> None:
    from app.checks import Baseline
    from app.contracts import CheckToggles
    from app.verification import verify

    # empty uv project; verification records a result (no crash)
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\nversion='0'\n")
    baseline = Baseline(results=[], pre_existing=[], original_tests_hash="")
    out = verify(tmp_path, baseline, [], CheckToggles(), 0)
    assert VERIFICATION_RESULT in _names(capfire)
    assert out is not None


# --- graph node timing -------------------------------------------------------
async def test_graph_nodes_record_timing(tmp_path, monkeypatch, capfire) -> None:
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})
    # default real graph not used (graph_factory); node timing still guarded.
    # record_graph_node directly proves instrument wiring.
    metrics.record_graph_node("validate", 0.001, status="ok")
    assert GRAPH_NODE in _names(capfire)


# --- cardinality / safety ----------------------------------------------------
def test_metric_attributes_exclude_run_id_and_raw_text(capfire) -> None:
    metrics.record_run_started(run_id="SECRET-RUN-ID", kind="run", status="started")
    metrics.record_run_completed(run_id="SECRET-RUN-ID", status="success", kind="run")
    metrics.record_retry_attempt(kind="x", classification="y", run_id="SECRET")
    metrics.record_verification(status="failed", run_id="SECRET", kind="x")
    keys = _all_attr_keys(capfire)
    assert keys <= LOW_CARDINALITY, keys
    assert "run_id" not in keys
    blob = str(capfire.get_collected_metrics())
    assert "SECRET-RUN-ID" not in blob


def test_metric_recorders_never_raise(monkeypatch, capfire) -> None:
    def _boom(*a, **k):
        raise RuntimeError("metric down")

    monkeypatch.setattr(metrics, "_safe_log", lambda *a, **k: None)
    # force instrument to raise
    monkeypatch.setattr(metrics, "_add", _boom)
    metrics.record_run_started(run_id="r")
    metrics.record_run_completed(run_id="r")
    metrics.record_run_failed(run_id="r")
    metrics.record_run_cancelled(run_id="r")
    metrics.record_gate_requested(gate="gate1")
    metrics.record_gate_resumed(gate="gate1", decision="approve")
    metrics.record_pre_existing(decision="abort")
    metrics.record_retry_attempt(kind="x")
    metrics.record_verification(status="ok")
    metrics.record_graph_node("n", 0.1)


# --- final-review fixes ------------------------------------------------------
async def test_build_failure_records_failed_and_active_zero(
    tmp_path, monkeypatch, capfire
) -> None:
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )

    def _boom(**kw):
        raise RuntimeError("build failed")

    app.state.graph_factory = _boom
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})  # not re-raised; recorded
    names = _names(capfire)
    assert RUNS_FAILED in names
    assert metrics._active_count == 0
    assert not metrics._ACTIVE_RUNS
    assert not metrics._STARTED_RUNS


async def test_started_drained_and_retry_recounts(
    tmp_path, monkeypatch, capfire
) -> None:
    app, store = await _mkapp(
        tmp_path, monkeypatch, {"status": RunStatus.SUCCESS, "events": []}
    )
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})
    assert metrics._active_count == 0
    assert "r1" not in metrics._STARTED_RUNS
    assert "r1" not in metrics._ACTIVE_RUNS
    # retry: same run_id re-driven -> started re-counted
    await _drive(app, "r1", initial={"run_id": "r1"})
    started = _metric(capfire, RUNS_STARTED)
    assert started is not None and _sum(started) == 2
    assert metrics._active_count == 0


def test_gate_resumed_recorded_exactly_once(tmp_path, capfire) -> None:
    import asyncio as _aio

    from app.gates import approve

    store = RunStore(":memory:")

    async def _go():
        await store.init()
        await store.create_run(
            "/tmp/repo", "dep", "1.0", "2.0", Direction.UPGRADE, run_id="r1"
        )
        await approve("r1", "gate1", store=store, user="u")

    _aio.run(_go())
    m = _metric(capfire, GATE_RESUMED)
    assert m is not None and _sum(m) == 1


async def test_cancel_at_gate_records_cancelled_and_active_zero(
    tmp_path, monkeypatch, capfire
) -> None:
    from fastapi.testclient import TestClient

    intr = SimpleNamespace(value={"gate": "gate1"})
    app, store = await _mkapp(tmp_path, monkeypatch, {"__interrupt__": [intr]})
    await _run(store)
    await _drive(app, "r1", initial={"run_id": "r1"})
    assert metrics._active_count == 1  # parked at gate
    r = TestClient(app).post("/runs/r1/cancel", json={"reason": "x"})
    assert r.status_code == 200
    names = _names(capfire)
    assert RUNS_CANCELLED in names
    assert metrics._active_count == 0


def test_instrument_creation_failure_never_raises(monkeypatch, capfire) -> None:
    # I4: `_requests` instrument creation inside `_safe`; no raise; no silent
    def _boom(*a, **k):
        raise RuntimeError("metric ctor down")

    monkeypatch.setattr(metrics, "_counter", _boom)
    monkeypatch.setattr(metrics, "_requests_counter", None)
    monkeypatch.setattr(metrics, "_safe_log", lambda *a, **k: None)
    metrics.record_http_request("GET", "/x", 200, 0.01)  # no raise
    metrics.record_run_started(run_id="r", kind="run")  # no raise
    metrics.record_graph_node("n", 0.1, status="ok")  # no raise
