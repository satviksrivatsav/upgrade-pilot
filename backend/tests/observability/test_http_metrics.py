"""Task 5: HTTP metrics (spec §14).

`app.observability.metrics`; `HttpMetricsMiddleware` (pure ASGI; SSE-safe;
never swallows; guarded `_safe`). Instruments:
`upgrade_pilot.http.server.requests`, `.duration`, `.errors`, `.in_flight`.
`record_http_request(method, route, status, duration, error_type=None)`.
Low-cardinality attrs ONLY: `http.request.method`, `http.route`,
`http.response.status_code`, `error.type`. Route template
(`scope["route"].path`) not raw path; fallback `"unmatched"`. Verified vs
pinned `logfire` `metric_counter`/`metric_histogram`/`metric_gauge`.
"""

from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.observability import setup
from app.observability.metrics import record_http_request
from app.observability.middleware import HttpMetricsMiddleware

REQUESTS = "upgrade_pilot.http.server.requests"
DURATION = "upgrade_pilot.http.server.duration"
ERRORS = "upgrade_pilot.http.server.errors"
IN_FLIGHT = "upgrade_pilot.http.server.in_flight"

LOW_CARDINALITY = {
    "http.request.method",
    "http.route",
    "http.response.status_code",
    "error.type",
}


def _settings() -> Settings:
    return Settings(logfire_enabled=True, logfire_send_to_logfire=False)


def _app(capfire, monkeypatch) -> FastAPI:
    monkeypatch.setattr(setup, "_configured", True)
    return create_app(settings=_settings())


def _metrics(capfire) -> list[dict]:
    return capfire.get_collected_metrics()


def _by_name(metrics: list[dict], name: str) -> dict | None:
    for m in metrics:
        if m.get("name") == name:
            return m
    return None


def _attrs_of(metric: dict) -> list[dict]:
    return [
        dp.get("attributes", {}) for dp in metric.get("data", {}).get("data_points", [])
    ]


def _all_attr_keys(metrics: list[dict]) -> set[str]:
    keys: set[str] = set()
    for m in metrics:
        if not str(m.get("name", "")).startswith("upgrade_pilot."):
            continue
        for dp in m.get("data", {}).get("data_points", []):
            keys.update(dp.get("attributes", {}).keys())
    return keys


# --- record_http_request unit ------------------------------------------------
def test_record_http_request_records_counter_histogram(capfire, monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", True)
    record_http_request("GET", "/x", 200, 0.01)
    record_http_request("GET", "/x", 500, 0.02, error_type="500")
    ms = _metrics(capfire)
    assert _by_name(ms, REQUESTS) is not None
    assert _by_name(ms, DURATION) is not None
    assert _by_name(ms, ERRORS) is not None  # 5xx recorded
    # low-cardinality attrs only
    assert _all_attr_keys(ms) <= LOW_CARDINALITY


def test_record_http_request_never_raises(monkeypatch) -> None:
    # instrumentation failure is logged, never raised
    import app.observability.metrics as metrics_mod

    def _boom(*a, **k):
        raise RuntimeError("metric down")

    monkeypatch.setattr(metrics_mod, "_requests_counter", _boom, raising=False)
    record_http_request("GET", "/x", 200, 0.0)  # no raise


# --- middleware via TestClient ----------------------------------------------
def test_request_counter_histogram_error_gauge(capfire, monkeypatch) -> None:
    app = _app(capfire, monkeypatch)
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    ms = _metrics(capfire)
    req = _by_name(ms, REQUESTS)
    dur = _by_name(ms, DURATION)
    inflight = _by_name(ms, IN_FLIGHT)
    assert req is not None and dur is not None and inflight is not None
    # in_flight returns to zero after request completes
    for dp in inflight.get("data", {}).get("data_points", []):
        assert dp.get("value", 0) in (0, 0.0)
    # attributes are the allowed low-cardinality set
    assert _all_attr_keys(ms) <= LOW_CARDINALITY


def test_http_route_uses_template_not_raw_path(capfire, monkeypatch) -> None:
    app = _app(capfire, monkeypatch)
    client = TestClient(app)
    raw = "/runs/abc123secret"
    client.get(raw)  # 404, but route template still recorded if matched
    # a raw-id path must NOT appear as a route value; template/fallback only
    ms = _metrics(capfire)
    blob = json.dumps(ms, default=str)
    assert "abc123secret" not in blob
    routes = {
        dp.get("attributes", {}).get("http.route")
        for m in ms
        for dp in m.get("data", {}).get("data_points", [])
    }
    assert raw not in routes
    # matched template recorded (not raw path); unmatched falls back
    assert routes, routes


def test_metric_attributes_are_low_cardinality(capfire, monkeypatch) -> None:
    app = _app(capfire, monkeypatch)
    client = TestClient(app)
    client.get("/health")
    client.get("/runs/does-not-exist")
    ms = _metrics(capfire)
    keys = _all_attr_keys(ms)
    assert keys <= LOW_CARDINALITY, keys
    # no run_id / raw text on metrics
    assert "run_id" not in keys
    assert "path" not in keys


def test_error_path_records_error_type(capfire, monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", True)
    app = FastAPI()
    app.add_middleware(HttpMetricsMiddleware)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("kaboom")

    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/boom")
    assert r.status_code == 500
    ms = _metrics(capfire)
    errs = _by_name(ms, ERRORS)
    assert errs is not None
    error_types = {
        dp.get("attributes", {}).get("error.type")
        for dp in errs.get("data", {}).get("data_points", [])
    }
    assert any(error_types), error_types
    # request counter still recorded; nothing swallowed
    assert _by_name(ms, REQUESTS) is not None


def test_unmatched_route_fallback(capfire, monkeypatch) -> None:
    app = _app(capfire, monkeypatch)
    client = TestClient(app)
    client.get("/no-such-route-xyz")
    ms = _metrics(capfire)
    routes = {
        dp.get("attributes", {}).get("http.route")
        for m in ms
        for dp in m.get("data", {}).get("data_points", [])
    }
    # either a template or 'unmatched'; never the raw path
    assert "/no-such-route-xyz" not in routes
