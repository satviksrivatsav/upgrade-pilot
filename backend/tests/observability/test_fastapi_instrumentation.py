"""Task 3: FastAPI instrumentation + request logging + metrics hook (spec §14).

TDD: `install_fastapi_instrumentation(app, settings)` first calls
`configure_observability(settings)` (idempotent) then
`logfire.instrument_fastapi(app, capture_headers=False,
excluded_urls="openapi.json,docs,redoc")`; `/health` is NOT excluded; the
existing `add_redaction_middleware(app)` call site is untouched; root
`RedactFilter` still scrubs; `RequestLogMiddleware` is pure ASGI + SSE-safe.
"""

from __future__ import annotations

import json
import logging

import logfire
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm.middleware import RedactFilter
from app.main import create_app
from app.observability import setup

SECRET = "sk-supersecret-AUTHKEY-1234567890"


def _capture_settings() -> Settings:
    return Settings(logfire_enabled=True, logfire_send_to_logfire=False)


def _app_with_capfire(capfire, monkeypatch) -> FastAPI:
    # capfire has already configured Logfire; don't let our configure-once
    # re-configure over it. _configured short-circuits configure_observability.
    monkeypatch.setattr(setup, "_configured", True)
    return create_app(settings=_capture_settings())


def _blob(capfire) -> str:
    logfire.force_flush()
    spans = capfire.exporter.exported_spans_as_dict()
    logs = capfire.log_exporter.exported_logs_as_dicts()
    return json.dumps(spans, default=str) + json.dumps(logs, default=str)


def test_health_request_emits_span_and_log(capfire, monkeypatch) -> None:
    app = _app_with_capfire(capfire, monkeypatch)
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "healthy"}
    logfire.force_flush()
    spans = capfire.exporter.exported_spans_as_dict()
    logs = capfire.log_exporter.exported_logs_as_dicts()
    names = [s.get("name") for s in spans]
    # a server span for the request...
    assert spans, "expected at least one span for /health"
    assert any("health" in str(n).lower() for n in names), names
    # ...and structured request logs (logfire.info -> span in OTel; also log exporter)
    assert "http.request.start" in names or "http.request.start" in json.dumps(
        logs, default=str
    )
    assert "http.request.complete" in names or "http.request.complete" in json.dumps(
        logs, default=str
    )
    blob = json.dumps(spans, default=str) + json.dumps(logs, default=str)
    assert "health" in blob.lower()


def test_health_not_excluded(monkeypatch) -> None:
    captured: dict = {}

    def _fake_instrument(app, **kwargs):
        captured.update(kwargs)
        return _NoopCtx()

    monkeypatch.setattr(logfire, "instrument_fastapi", _fake_instrument)
    monkeypatch.setattr(setup, "_configured", True)
    app = create_app(settings=_capture_settings())
    assert captured["capture_headers"] is False
    assert captured["excluded_urls"] == "openapi.json,docs,redoc"
    assert "health" not in captured["excluded_urls"].lower()
    assert app is not None


class _NoopCtx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_request_logs_have_no_secret_header(capfire, monkeypatch) -> None:
    app = _app_with_capfire(capfire, monkeypatch)
    client = TestClient(app)
    resp = client.get(
        "/health",
        headers={
            "Authorization": f"Bearer {SECRET}",
            "X-Api-Key": SECRET,
            "X-LLM-Api-Key": SECRET,
        },
    )
    assert resp.status_code == 200
    blob = _blob(capfire)
    assert SECRET not in blob
    assert "Bearer " + SECRET not in blob


def test_redaction_filter_installed(capfire, monkeypatch) -> None:
    _app_with_capfire(capfire, monkeypatch)
    root = logging.getLogger()
    assert any(isinstance(f, RedactFilter) for f in root.filters)
    assert any(
        any(isinstance(f, RedactFilter) for f in h.filters) for h in root.handlers
    )


def test_sse_stream_not_buffered(capfire, monkeypatch) -> None:
    app = _app_with_capfire(capfire, monkeypatch)

    @app.get("/sse-probe")
    async def _sse() -> StreamingResponse:
        async def gen():
            yield "event: a\ndata: 1\n\n"
            yield "event: b\ndata: 2\n\n"
            yield "event: c\ndata: 3\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    client = TestClient(app)
    with client.stream("GET", "/sse-probe") as resp:
        assert resp.status_code == 200
        received = list(resp.iter_text())
    joined = "".join(received)
    # not buffered into a single blob; every event survives in order
    assert "event: a" in joined
    assert "event: b" in joined
    assert "event: c" in joined
    assert (
        joined.index("event: a") < joined.index("event: b") < joined.index("event: c")
    )
