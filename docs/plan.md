# UpgradePilot — Observability Layer (Pydantic Logfire) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an optional, offline-safe Pydantic Logfire observability layer to the UpgradePilot backend (structured logs, traces/spans, metrics) without changing any locked contract, API shape, pipeline order, status, gate, or `app.llm` output.

**Architecture:** A self-contained `app.observability` package configures Logfire once at process startup, then instruments FastAPI, HTTP/httpx, SQLAlchemy and subprocess/pipeline boundaries additively. Backend step logs, HTTP/run/gate/retry/verification metrics, and a provider-agnostic LLM span/metric layer wrap the existing `app.api`/`app.graph`/`app.llm` code. Every hook is guarded so instrumentation failure is logged and never breaks a request or run; disabled/no-token setups are a no-op.

**Tech Stack:** Python 3.15, FastAPI, Pydantic v2, LangGraph, provider-agnostic LangChain-core LLM, `logfire` (Pydantic Logfire, pinned, OpenTelemetry), pytest + `logfire.testing.capfire`, ruff, `uv`.

**Spec:** `docs/spec.md` locked §1–§13 + §14 Observability (Logfire); plan argues from it.

**Baseline:** Tasks 1–24 are already implemented — `app.api`, `app.llm`, `app.graph`, `app.db`, `app.secrets`, `app.llm.middleware`, `app.llm.factory`, `app.llm.retry`, `app.llm.structured`, `app.llm.provider`, `app.llm.fake`, and the locked contracts. Observability is purely additive; no task rewrites those behaviours.

## Global Constraints

- **Runtime:** Python 3.15; backend package `backend.app`; FastAPI; Pydantic v2; LangGraph; provider-agnostic LangChain-core LLM; `uv`; no auth v1; single-user local service.
- **Verify:** `uv run pytest -q`; `uv run ruff check .`; `ruff format`; `uv sync` (and `uv sync --extra native` where the existing vendor tests need it).
- **No remote ops:** no push/merge/PR, no remote fetch; local commits only.
- **No junk:** no `.superpowers`; no scratch in the repo root; docs are only `docs/{AGENTS,spec,plan,handoff}.md`.
- **Locked contracts:** do **not** modify `app.contracts`, the HTTP API contract, the pipeline order, statuses, gates, or `app.llm` outputs; no model identity leakage into app outputs/artifacts.
- **Secrets:** scrub with `app.llm.scrub` + `app.secrets.scrub`; `app.secrets.safe_subprocess_env`; no secrets in prompts, artifacts, logs, metrics, spans, or errors; BYOK key never logged; `LOGFIRE_TOKEN` never logged.
- **No silent anything:** instrumentation errors are caught and logged; they never abort a request/run, and are never swallowed silently.
- **LLM isolation:** `app.llm.factory` stays the sole provider instantiator; per-request BYOK; no vendor-native LLM key env; model+key not in LangGraph `State`/persisted; `app.llm` contracts unchanged.
- **Offline/optional:** observability is additive, optional, and a no-op when disabled or tokenless; no new required network; `send_to_logfire=False` in tests; `logfire.testing.capfire`.
- **Separation:** observability imports `logfire`; `app.llm` does not import provider vendors. `app.llm` may import observability only through guarded, lazy hooks.
- **Pinning:** `logfire` is pinned in `backend/pyproject.toml`; verify every instrumentation/metric/`ScrubbingOptions` name against the pinned version before use.
- **Process:** TDD (red → green), local commits, update `docs/plan.md` + `docs/handoff.md` after each major task, append `Task N: complete (commits <base7>..<head7>, review clean)` to `docs/handoff.md`.

## Review Focus

Five failure modes most likely to bite; each names its owning task and the test that pins it.

1. **Secrets/BYOK key never reach telemetry, including error paths** — scrubbed spans/logs/metrics, redacted headers, no token in `app.state`; owning tasks 2, 4, 7, 10; tests `test_no_byok_key_in_telemetry`, `test_scrubbing_options_redact_secret_shapes`, `test_api_error_logs_are_scrubbed`.
2. **Instrumentation never breaks a request/run, is a no-op when disabled, and works offline** — guarded configure/instrument, tokenless no-op, no network; owning tasks 1, 2, 3, 10; tests `test_disabled_observability_is_noop`, `test_instrumentation_failure_is_logged_not_raised`, `test_offline_no_token_configures`.
3. **LLM observability across all providers + `structured` + fallbacks + retries + `FakeChatModel`, with unknown tokens never fabricated** — one span/metric path for native, compatible, fallback, fake, sync, structured; `unknown` when omitted; owning tasks 7, 8; tests `test_complete_structured_fallback_fake_spans`, `test_unknown_token_usage_is_unknown_not_fabricated`, `test_retry_attempts_are_spanned`.
4. **Cardinality/size: no unbounded attributes or raw payloads by default; metric attributes are low-cardinality** — prompt/completion capture opt-in and scrubbed; no `run_id`/raw text on metrics; owning tasks 5, 6, 7, 8; tests `test_metric_attributes_are_low_cardinality`, `test_payload_capture_default_off`, `test_http_route_uses_template_not_raw_path`.
5. **Cancellation/error/gate paths still emit logs, close spans and record metrics; `asyncio.CancelledError` is not swallowed** — cancelled runs, gate pauses/resumes, pre-existing abort/proceed, retries; owning tasks 3, 4, 6, 9; tests `test_cancel_path_logs_and_closes_span`, `test_cancelled_error_propagates`, `test_gate_and_pre_existing_paths_emit`.

## Approaches considered

- **A — Native Logfire + OpenTelemetry instrumentors + a manual `app.llm` span/metric layer (CHOSEN).** Uses `logfire.configure` + `instrument_fastapi/httpx/sqlalchemy` for framework spans, and explicit `logfire.span`/`logfire.metric_*` around `app.api`, `app.graph`, `app.llm` for exact control, scrubbing, correlation, and offline no-op.
- **B — LangSmith → OTel → Logfire only (rejected as the sole approach).** Requires `langsmith>=0.4.25` + `LANGSMITH_TRACING`/`LANGSMITH_OTEL_ENABLED`/`LANGSMITH_OTEL_ONLY`; still leaves app-level logs and metrics unaddressed. Kept as an optional, guarded add-on in Task 10; the manual `app.llm` layer stays authoritative.
- **C — Pure manual instrumentation with no OTel instrumentors (rejected).** Misses framework/driver spans (FastAPI, httpx, SQLAlchemy) that are cheap and standard, and duplicates that work.
- **D — Raw OpenTelemetry SDK with no Logfire (rejected).** More wiring for the same result; the requirement names Pydantic Logfire.
- **E — Always capture raw LLM prompts/completions (rejected).** Secret/privacy risk; capture stays opt-in, scrubbed, default off.

## File map

**Create — `backend/app/observability/`**
- `__init__.py` — public surface + lazy re-exports; no heavy import at package import.
- `settings.py` — `ObservabilitySettings` and env parsing (`LOGFIRE_*`, `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`).
- `setup.py` — `configure_observability(settings)`, `install_fastapi_instrumentation(app, settings)`, `install_instrumentors(...)`, `force_flush()`, `shutdown()`, guarded `_safe`.
- `tracing.py` — `span(...)`, `traced(...)`, `graph_node_span(...)`, run correlation helpers.
- `metrics.py` — metric instruments (HTTP/run/gate/retry/verification/LLM) + recorders, low-cardinality.
- `llm.py` — `trace_llm_call`, `LLMSpan`, `LangChainLogfireCallbackHandler`, token-usage extraction, LLM metric hooks.
- `api.py` — `log_event`, `observe_endpoint`, `api_span`, route/step helpers.
- `middleware.py` — `RequestLogMiddleware`, `HttpMetricsMiddleware` (pure ASGI; SSE-safe).
- `scrub.py` — scrubbed attribute helper + Logfire `ScrubbingOptions` extra patterns.

**Create — `backend/tests/observability/`**
- `test_skeleton.py`, `test_setup.py`, `test_fastapi_instrumentation.py`, `test_api_logging.py`, `test_http_metrics.py`, `test_run_metrics.py`, `test_llm_observability.py`, `test_llm_metrics.py`, `test_tracing.py`, `test_instrumentors.py`, `test_scrub.py`.

**Create — root**
- `.env.example` — placeholder `LOGFIRE_*` / capture env names only (Task 11; no secrets).

**Modify**
- `backend/app/main.py` — configure at startup; `/health` log event.
- `backend/app/api/app.py` — configure + instrument FastAPI; endpoint step logs; `_drive`/`_harvest`/`_build` spans/logs; run/gate/cancel/retry metrics.
- `backend/app/config.py` — additive observability `Settings` fields.
- `backend/app/llm/provider.py` — guarded span wrapper around `complete`/`complete_sync`; optional callbacks.
- `backend/app/llm/structured.py` — guarded span wrapper around `structured`; structured method/schema attributes.
- `backend/app/llm/retry.py` — optional observer hook for per-attempt spans/metrics; behaviour unchanged.
- `backend/app/gitwork/gitcmd.py`, `backend/app/uv/command.py` — guarded subprocess step logs.
- `backend/app/graph/graph.py` — wrap nodes with `traced` (Task 9); no routing change.
- `backend/app/gates/store.py`, `backend/app/retry/controller.py`, `backend/app/verification/engineer.py` — optional guarded metric hooks.
- `backend/pyproject.toml` — `logfire[fastapi,httpx,sqlalchemy]>=6.1.0`; `uv lock`.
- `.gitignore` — `.logfire/`.
- `README.md`, `backend/README.md` — observability section + env table + testing note.
- `.env.example` — documented `LOGFIRE_*` / capture flag placeholders (no secrets).

---

### Task 1: `logfire` dependency + `app.observability` skeleton

**Files:**
- Modify: `backend/pyproject.toml` (dependencies), `backend/uv.lock` (via `uv lock`)
- Create: `backend/app/observability/__init__.py`
- Test: `backend/tests/observability/test_skeleton.py`

**Interfaces:**
- Consumes: existing `backend.app` package layout.
- Produces: importable `app.observability`; pinned `logfire` dependency; no runtime side effects on import.

- [x] **Step 1: Write the failing test** `backend/tests/observability/test_skeleton.py`: `test_import_observability_package` imports `app.observability`; `test_import_logfire` imports `logfire` and asserts `hasattr(logfire, "configure")`; `test_disabled_is_noop` asserts importing the package emits no telemetry and opens no network connection.
- [x] **Step 2: Run** `cd backend && uv run pytest tests/observability/test_skeleton.py -v` → FAIL (`logfire`/package missing).
- [x] **Step 3: Implement** add `logfire[fastapi,httpx,sqlalchemy]>=6.1.0` to `backend/pyproject.toml` dependencies (extras match `instrument_fastapi`/`instrument_httpx`/`instrument_sqlalchemy`; no invented major-version cap; verify the latest 6.x resolves on Python 3.15). Run `uv lock` then `uv sync`. Create `backend/app/observability/__init__.py` that only defines `__all__` and lazy accessors; do not configure Logfire at import.
- [x] **Step 4: Run** the test → PASS; `uv run ruff check app/observability tests/observability`.
- [x] **Step 5: Commit** locally (`feat: add logfire dependency and observability package skeleton`); update ledger.

**Ruling:** `logfire[fastapi,httpx,sqlalchemy]>=6.1.0` — these extras are the ones whose instrumentors Tasks 3/10 call, keeping optional weight down — the cost of a wrong floor is a resolver/import failure, caught by `uv lock` + the import test.

### Task 2: Configure-once, scrubbing, logging handler, offline no-op

**Files:**
- Create: `backend/app/observability/settings.py`, `backend/app/observability/setup.py`, `backend/app/observability/scrub.py`
- Modify: `backend/app/config.py`, `backend/app/main.py`
- Test: `backend/tests/observability/test_setup.py`, `backend/tests/observability/test_scrub.py`

**Interfaces:**
- Consumes: `app.config.Settings`, environment.
- Produces: `ObservabilitySettings.from_settings(settings) -> ObservabilitySettings`; `configure_observability(settings: Settings) -> None`; `force_flush() -> None`; `shutdown() -> None`; `scrubbing_options() -> logfire.ScrubbingOptions`; additive `Settings` fields `logfire_enabled`, `logfire_environment`, `logfire_service_name`, `logfire_service_version`, `logfire_send_to_logfire`, `logfire_console`, `llm_capture_payloads`.

- [x] **Step 1: Write the failing test** `test_setup.py`: `test_disabled_observability_is_noop` (disabled → `configure_observability` returns, no exporter activity); `test_send_to_logfire_false` (configured with `send_to_logfire=False` + `capfire`); `test_no_token_is_offline_noop` (no `LOGFIRE_TOKEN`; `send_to_logfire="if-token-present"`; no network); `test_configure_observability_idempotent` (two calls do not raise/duplicate handlers); `test_token_not_stored_in_settings_or_app_state`. `test_scrub.py`: `test_scrubbing_options_redact_secret_shapes` (patterns cover `*_KEY`, `*_TOKEN`, `*_SECRET`, `authorization`, `x-api-key`, `x-llm-api-key`, `api_key`, `password`, `.env`, connection strings).
- [x] **Step 2: Run** `uv run pytest tests/observability/test_setup.py tests/observability/test_scrub.py -v` → FAIL.
- [x] **Step 3: Implement** `ObservabilitySettings` (frozen, explicit defaults: `enabled` from `LOGFIRE_ENABLED`/`UPGRADE_PILOT_OBSERVABILITY_ENABLED`; `send_to_logfire` = `"if-token-present"` default, `False` when `LOGFIRE_SEND_TO_LOGFIRE` is false; `environment` from `LOGFIRE_ENVIRONMENT`; `service_name` = `LOGFIRE_SERVICE_NAME` or `upgrade-pilot`; `service_version` from `LOGFIRE_SERVICE_VERSION`; `console` from `LOGFIRE_CONSOLE`; `capture_payloads` from `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`, default false; `data_dir`). Add only the additive fields above to `Settings` (do **not** add `LOGFIRE_TOKEN`). `configure_observability(settings)`: read `token = os.environ.get("LOGFIRE_TOKEN") or None` inside the function, call `logfire.configure(send_to_logfire=..., token=token, service_name=..., service_version=..., environment=..., console=..., scrubbing=logfire.ScrubbingOptions(extra_patterns=[...]), data_dir=..., metrics=...)` (verify exact `metrics=` signature on the pinned version), add `logging.getLogger().addHandler(logfire.LogfireLoggingHandler())`, then mark configured. Wrap in `try/except Exception` that logs a scrubbed error via standard logging and returns (never raise); guard `force_flush`/`shutdown`. Call `configure_observability(settings)` at the top of `create_app` (idempotent).
- [x] **Step 4: Run** → PASS; assert no token in `Settings`/`app.state`; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** configure once + token-from-env + guarded `try/except` — keeps BYOK and Logfire tokens out of `Settings`/`app.state`, and satisfies “offline-safe no-op” — the cost of a wrong guard is a broken startup, caught by `test_instrumentation_failure_is_logged_not_raised` and the disabled test.

### Task 3: FastAPI instrumentation + request logging + metrics hook

**Files:**
- Create: `backend/app/observability/middleware.py`
- Modify: `backend/app/api/app.py`, `backend/app/main.py`
- Test: `backend/tests/observability/test_fastapi_instrumentation.py`

**Interfaces:**
- Consumes: `configure_observability`, `scrubbing_options`, existing `app.llm.middleware.add_redaction_middleware`.
- Produces: `install_fastapi_instrumentation(app, settings) -> None` (calls `logfire.instrument_fastapi` with `capture_headers=False`, `excluded_urls="openapi.json,docs,redoc"`); `RequestLogMiddleware`; `HttpMetricsMiddleware` (wired in Task 5).

- [x] **Step 1: Write the failing test** `test_fastapi_instrumentation.py`: `test_health_request_emits_span_and_log` via `TestClient` + `capfire`; `test_request_logs_have_no_secret_header` (send `Authorization`/`X-Api-Key`; assert value absent from exported logs/spans); `test_redaction_filter_installed` (root logger has `RedactFilter`); `test_health_not_excluded` (spec §14 requires `/health` logs); `test_sse_stream_not_buffered`.
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** keep `add_redaction_middleware(app)` where it is (do not reorder the existing call site); after the app is built (before `return app` in `create_api_app`) call `install_fastapi_instrumentation(app, settings)`, which first calls `configure_observability(settings)` (idempotent) then `logfire.instrument_fastapi(app, capture_headers=False, excluded_urls="openapi.json,docs,redoc")`. Do **not** exclude `/health`. `RequestLogMiddleware` (pure ASGI) emits `http.request.start`/`http.request.complete` with method/route/status and on exception `logfire.exception` + re-raise; skip WebSocket scopes. Because `instrument_fastapi` is installed after `add_redaction_middleware`, pass `capture_headers=False` so header capture never depends on middleware order; the root `RedactFilter` still scrubs every Logfire log record.
- [x] **Step 4: Run** → PASS; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** `capture_headers=False` with the existing redaction call-site untouched — guarantees no header value can leak regardless of Starlette middleware order while preserving `RedactSensitiveHeadersMiddleware`/`RedactFilter` — the cost of a wrong default is leaked headers, caught by `test_request_logs_have_no_secret_header`.

### Task 4: API step logging for every endpoint + background driver

**Files:**
- Create: `backend/app/observability/api.py`
- Modify: `backend/app/api/app.py`, `backend/app/main.py`
- Test: `backend/tests/observability/test_api_logging.py`

**Interfaces:**
- Consumes: `logfire.span`, `logfire.info`, `logfire.exception`, `app.observability.scrub`.
- Produces: `log_event(name: str, /, *, level: str = "info", **attrs: Any) -> None`; `api_span(route: str, **attrs)`; `observe_endpoint(route: str)` decorator (logs start/outcome/failure, opens one span, re-raises). Step helpers for `_drive`, `_harvest`, `_build`.

- [x] **Step 1: Write the failing test** `test_api_logging.py`: parameterized `test_all_endpoints_emit_start_and_outcome` over **all** routes: `/health`, `POST /repos/inspect`, `GET /repos/{id}/checks`, `GET /repos/{id}/libraries`, `GET /libraries/{dep}/versions`, `GET /libraries/{dep}/current`, `POST /runs`, `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/events`, `POST /runs/{id}/approvals`, `POST /runs/{id}/pre-existing`, `POST /runs/{id}/cancel`, `POST /runs/{id}/retry`, `GET /runs/{id}/artifacts`, `GET /runs/{id}/evidence`, `GET /runs/{id}/patch`; `test_validation_failure_logged`; `test_lock_acquire_and_reject_logged`; `test_run_created_and_drive_start_end_logged`; `test_gate_requested_and_resumed_logged`; `test_pre_existing_abort_cancelled_and_proceed_continue_logged`; `test_cancel_retry_retrigger_artifacts_served_logged`; `test_sse_open_replay_live_close_logged`; `test_run_completed_cancelled_error_logged`; `test_harvest_and_build_logged`; `test_api_error_logs_are_scrubbed`; `test_no_fstring_messages` (structured kwargs only).
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** `app.observability.api`: `log_event` calls the matching `logfire.info/warn/error` with keyword attributes (never an f-string message); `observe_endpoint(route)` decorator wraps each endpoint (open `logfire.span("api.<route>")`, log `api.request.start`, on success `api.request.complete` with `status`, on `asyncio.CancelledError` log `api.request.cancelled` + re-raise, on `Exception` `logfire.exception` + `api.request.failed` + re-raise). Apply to every route handler including `/health` in `create_app`. Add semantic step events in the existing branches: `run.lock.acquired`/`run.lock.rejected`, `run.created`, `drive.start`/`drive.end`, `harvest`, `build`, `gate.requested`, `gate.resumed`, `approval.persisted`, `pre_existing.abort`/`pre_existing.proceed`, `run.cancel`, `retry.retrigger`, `artifacts.served`, SSE `sse.open`/`sse.replay`/`sse.live`/`sse.close`, `run.completed`/`run.cancelled`/`run.error`. Attributes `run_id`, `repo_path`, `dep`, `from_version`, `to_version`, `direction`, `gate`, `decision`, `status`, `kind`. No behaviour change: keep existing returns/raises and `asyncio.CancelledError` propagation in `_drive`; `logfire.exception` then re-raise.
- [x] **Step 4: Run** → PASS; contract tests for API still pass; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** middleware covers generic start/outcome/failure while `log_event` adds explicit semantic steps — satisfies the spec’s per-endpoint + per-branch logging without duplicating business logic — the cost of a missed event is an observability gap, caught by the parameterized route test + branch tests.

### Task 5: HTTP metrics

**Files:**
- Create: `backend/app/observability/metrics.py`
- Modify: `backend/app/observability/middleware.py`, `backend/app/api/app.py`
- Test: `backend/tests/observability/test_http_metrics.py`

**Interfaces:**
- Consumes: `logfire.metric_counter` / `metric_histogram` / `metric_gauge`.
- Produces: instruments `upgrade_pilot.http.server.requests`, `.duration`, `.errors`, `.in_flight`; `record_http_request(method, route, status, duration, error_type=None)`; `HttpMetricsMiddleware`.

- [x] **Step 1: Write the failing test** `test_http_metrics.py`: `test_request_counter_histogram_error_gauge` (drive a request through `TestClient`, assert instruments record); `test_http_route_uses_template_not_raw_path` (path with an id labels the route template, not the raw path); `test_metric_attributes_are_low_cardinality` (only `http.request.method`, `http.route`, `http.response.status_code`, `error.type`); `test_error_path_records_error_type`.
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** lazy instrument creation in `metrics.py` (created after Logfire is configured; cached module-level). `HttpMetricsMiddleware` (pure ASGI) measures duration with `time.perf_counter`, reads the matched template from `scope["route"].path` (fallback `"unmatched"`), increments `.requests`, records `.duration`, increments `.errors` on 5xx/exception, and adjusts `.in_flight` around the call; never swallows exceptions. Add the middleware in `create_api_app` guarded by `_safe`.
- [x] **Step 4: Run** → PASS (inspect via `capfire` and, where metrics are not exported there, a local `InMemoryMetricReader`; verify names against pinned `logfire`); `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** route template + bounded attrs — prevents unbounded metric cardinality from raw paths — the cost of a wrong label is metric bloat, caught by `test_http_route_uses_template_not_raw_path`.

### Task 6: Run/gate/retry/verification metrics + correlation

**Files:**
- Modify: `backend/app/observability/metrics.py`, `backend/app/api/app.py`, `backend/app/gates/store.py`, `backend/app/retry/controller.py`, `backend/app/verification/engineer.py`, `backend/app/graph/graph.py`
- Test: `backend/tests/observability/test_run_metrics.py`

**Interfaces:**
- Consumes: Task 5 metric infrastructure; `app.gates`, `app.retry`, `app.verification`, `app.graph` events.
- Produces: `upgrade_pilot.runs.started`, `upgrade_pilot.runs.completed`, `upgrade_pilot.runs.failed`, `upgrade_pilot.runs.cancelled`, `upgrade_pilot.runs.active`; `upgrade_pilot.gate.requested`, `upgrade_pilot.gate.resumed`; `upgrade_pilot.pre_existing.abort`, `upgrade_pilot.pre_existing.proceed`; `upgrade_pilot.retry.attempt`; `upgrade_pilot.verification.result`; recorders `record_run_started`, `record_run_completed`, `record_run_failed`, `record_run_cancelled`, `record_run_active(delta)`, `record_gate_requested`, `record_gate_resumed`, `record_pre_existing`, `record_retry_attempt`, `record_verification`.

- [x] **Step 1: Write the failing test** `test_run_metrics.py`: `test_run_lifecycle_metrics` (start→gate→complete); `test_active_runs_gauge_returns_to_zero`; `test_gate_and_pre_existing_metrics`; `test_retry_and_verification_metrics`; `test_cancel_and_error_paths_recorded`; `test_metric_attributes_exclude_run_id_and_raw_text`.
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** recorders in `metrics.py` (low-cardinality only: `status`, `gate`, `decision`, `kind`, `classification`; never `run_id`, never raw error text). Hook additively and guarded: `_drive` records started/completed/failed/cancelled + active gauge; `app.gates.approve/reject/record_approval` record gate/pre-existing; `app.retry` records attempts; `app.verification.verify` records result; `app.graph` node wrappers (Task 9) record per-node timing. Use an in-process `set[run_id]` only for gauge bookkeeping (not a metric attribute). No behaviour change.
- [x] **Step 4: Run** → PASS; existing gates/retry/verification/graph tests still pass; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** emit metrics at the `app.api`/module boundaries instead of deep rewrites — keeps behaviour untouched and correlation in one place — the cost is a missed edge metric, caught by the lifecycle/edge tests.

### Task 7: LLM observability (provider-agnostic spans)

**Files:**
- Create: `backend/app/observability/llm.py`
- Modify: `backend/app/llm/provider.py`, `backend/app/llm/structured.py`, `backend/app/llm/retry.py`
- Test: `backend/tests/observability/test_llm_observability.py`

**Interfaces:**
- Consumes: `app.llm.provider`/`structured`/`retry`/`fake`; `app.llm.scrub`; `app.observability.scrub`.
- Produces: `trace_llm_call(...)` async context manager; `LLMSpan`; `LangChainLogfireCallbackHandler(BaseCallbackHandler)`; `trace_retry_attempt(...)`; `extract_token_usage(message) -> dict[str, int | str]`; guarded helpers used by `app.llm`.

- [x] **Step 1: Write the failing test** `test_llm_observability.py`: `test_complete_emits_span` (FakeChatModel); `test_complete_sync_emits_span`; `test_structured_emits_span_with_method_and_schema`; `test_retry_attempts_are_spanned`; `test_fallback_attribute_recorded` (`.with_fallbacks`); `test_unknown_token_usage_is_unknown_not_fabricated`; `test_no_byok_key_in_llm_telemetry`; `test_llm_outputs_unchanged` (return values identical with observability on/off); `test_fake_chat_model_supported`.
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** `app.observability.llm`: open one span per call (`gen_ai.*` + `llm.*` attrs: provider/system, model, agent, operation, structured method/schema, `max_tokens`, temperature, message count, `run_id`); one child span per retry attempt; one span for `structured`; one for fallback. Extract token usage from `usage_metadata` (`input_tokens`/`output_tokens`/`total_tokens`) and `response_metadata.token_usage`/`usage`; set `"unknown"` when absent (never fabricate). Prompts/completions captured only when `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS` is on, scrubbed via `app.llm.scrub.scrub_messages`. In `app.llm.provider.complete`/`complete_sync` and `app.llm.structured.structured`, call the observability wrapper via a guarded lazy import (on import failure log via `logging.exception`, continue); add optional `callbacks`/observer parameters defaulting to `None`, and when callbacks are supplied forward them as `config={"callbacks": callbacks}` (default path identical, no outputs changed). `LangChainLogfireCallbackHandler` lets callers opt into LangChain-native callback spans; the manual span layer remains authoritative. In `app.llm.retry.retry_async`, add an optional `observer=None` hook (`attempt_started`/`attempt_failed`/`attempt_succeeded`) called only when supplied; default path identical. Never import a provider vendor here; `app.llm.factory` stays the sole instantiator.
- [x] **Step 4: Run** → PASS; all existing `app.llm` tests still pass; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** guarded lazy hooks + optional observer/callbacks — adds spans without changing `app.llm` outputs or pulling vendor imports into `app.llm` — the cost is a slightly wider signature with defaults, caught by `test_llm_outputs_unchanged`.

### Task 8: LLM metrics

**Files:**
- Modify: `backend/app/observability/llm.py`, `backend/app/observability/metrics.py`
- Test: `backend/tests/observability/test_llm_metrics.py`

**Interfaces:**
- Consumes: Task 7 spans/usage + Task 5 metric infrastructure.
- Produces: `upgrade_pilot.llm.calls`, `.errors`, `.retries`, `.fallbacks`, `.structured`, `.duration`, `.tokens.input`, `.tokens.output`, `.tokens.total`; OTel `gen_ai.client.token.usage`, `gen_ai.client.operation.duration`; recorder `record_llm_call(...)`.

- [x] **Step 1: Write the failing test** `test_llm_metrics.py`: `test_llm_calls_errors_retries_fallbacks_structured_counted`; `test_llm_duration_recorded`; `test_token_usage_metrics_recorded`; `test_unknown_tokens_are_not_counted`; `test_metric_attributes_are_bounded` (`gen_ai.system`, `gen_ai.request.model`, `llm.agent`, `llm.operation`, `llm.structured`, `error.type`; no `run_id`/prompt text); `test_gen_ai_semconv_names_present`.
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** record the LLM metrics from `app.observability.llm` at span close: increment calls/errors/retries/fallbacks/structured, record duration + token usage (skip token metrics when `"unknown"`), using low-cardinality attributes only. Verify exact `logfire.metric_counter`/`metric_histogram` signatures against the pinned version.
- [x] **Step 4: Run** → PASS; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** skip unknown tokens rather than recording `0` — keeps “unknown ≠ fabricated” honest — the cost of a wrong skip is a missing datapoint, caught by `test_unknown_tokens_are_not_counted`.

### Task 9: LangGraph pipeline spans + run correlation

**Files:**
- Create: `backend/app/observability/tracing.py`
- Modify: `backend/app/graph/graph.py`, `backend/app/api/app.py`
- Test: `backend/tests/observability/test_tracing.py`

**Interfaces:**
- Consumes: `app.graph.build_graph`, `app.api._drive`/`_harvest`.
- Produces: `span(name, **attrs)` sync/async context manager; `traced(name, **attrs)` decorator (sync + async, `functools.wraps`); `graph_node_span(node_name, state)`; `traced_node(name, fn)`; `run_span(run_id, **attrs)`.

- [x] **Step 1: Write the failing test** `test_tracing.py`: `test_graph_nodes_emit_spans`; `test_run_id_correlation_on_nested_spans`; `test_interrupt_gate_span`; `test_cancel_path_closes_span_and_propagates` (`asyncio.CancelledError` not swallowed); `test_error_path_logs_exception_and_reraises`; `test_nested_span_hierarchy` (api → `_drive` → graph node → llm).
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** `tracing.py` with `logfire.span`; `traced` logs `logfire.exception` + re-raises for `Exception`, logs cancellation + re-raises `asyncio.CancelledError` (never swallow), and sets `run_id` from state when available. In `build_graph`, wrap each node once: `graph.add_node(name, traced_node(name, fn))` (no routing/edge change). In `_drive`, wrap with `run_span(run_id)`; log `harvest`/`build` spans. No contract change.
- [x] **Step 4: Run** → PASS; existing graph/e2e tests still pass; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** wrap nodes at registration rather than editing every node — one correlation point, zero routing change — the cost of a wrong wrapper is a lost span, caught by the nested-hierarchy test.

### Task 10: Subprocess logging + guarded OTel instrumentors

**Files:**
- Modify: `backend/app/observability/setup.py`, `backend/app/observability/middleware.py`, `backend/app/gitwork/gitcmd.py`, `backend/app/uv/command.py`
- Test: `backend/tests/observability/test_instrumentors.py`

**Interfaces:**
- Consumes: `logfire.instrument_httpx`, `instrument_sqlalchemy`, optional `instrument_pydantic`, `instrument_system_metrics`, optional `instrument_openai`/`instrument_anthropic`/`instrument_google_genai`; `app.secrets.safe_subprocess_env`.
- Produces: `install_instrumentors(app, *, store, settings) -> None`; guarded `_safe` wrapper; subprocess step logs; optional LangSmith OTel bridge (no-op unless enabled and installed).

- [x] **Step 1: Write the failing test** `test_instrumentors.py`: `test_httpx_instrumented`; `test_sqlalchemy_instrumented` (pass the `RunStore` engine); `test_optional_instrumentors_guarded_when_missing` (missing module → logged, not raised); `test_no_double_instrumentation` (second install is a no-op); `test_subprocess_logs_steps_without_env_secrets` (uv/git log command + duration + return code, never sanitized env values); `test_native_instrumentors_only_when_clients_exist`.
- [x] **Step 2: Run** → FAIL.
- [x] **Step 3: Implement** `install_instrumentors`: call `logfire.instrument_httpx()`; `logfire.instrument_sqlalchemy(engine=<store engine>)`; optionally `instrument_pydantic`/`instrument_system_metrics` when enabled; optionally native `instrument_openai`/`instrument_anthropic`/`instrument_google_genai` only when `importlib.util.find_spec` finds the client, each guarded and marked installed to avoid double-instrument. Optional LangSmith bridge: only when `langsmith>=0.4.25` is installed and `LANGSMITH_TRACING=true` + `LANGSMITH_OTEL_ENABLED=true` + `LANGSMITH_OTEL_ONLY=true`; otherwise no-op. **There is no `instrument_langchain` in `logfire` 6.1.0** — LangChain flows through LangSmith OTel or our manual layer; the manual `app.llm` layer is authoritative. Add guarded `log_event`/`logfire.span` around `gitcmd.run_git` and `uv.command.run` recording argv/return code/duration (scrubbed; `safe_subprocess_env` unchanged). Wrap every call in `_safe` so failure is logged, never raised.
- [x] **Step 4: Run** → PASS; `uv run ruff check`.
- [x] **Step 5: Commit** locally; update ledger.

**Ruling:** instrumentors are guarded and optional; the manual LLM layer stays authoritative — avoids duplicate/partial vendor instrumentation and dependency creep — the cost is a missing framework span when a client is absent, caught by the guarded/no-double tests.

### Task 11: Docs, `.gitignore`, `.env.example`, verification

**Files:**
- Modify: `README.md`, `backend/README.md`, `.gitignore`
- Create: `.env.example`
- Test: no new test; verification commands

**Interfaces:**
- Consumes: Tasks 1–10.
- Produces: documented observability setup/offline behaviour; ignored `.logfire/`; documented env.

- [x] **Step 1: Write docs** README + `backend/README.md`: observability overview; three pillars; `LOGFIRE_TOKEN` (env only, never committed/logged, not an LLM key); env table (`LOGFIRE_ENVIRONMENT`, `LOGFIRE_SERVICE_NAME=upgrade-pilot`, `LOGFIRE_SERVICE_VERSION`, `LOGFIRE_SEND_TO_LOGFIRE=if-token-present` default / `false` in tests, `LOGFIRE_CONSOLE`, observability enabled flag, `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS=false`, OTLP passthrough); `capfire` + `send_to_logfire=False` testing note; no remote ops; no new required network. Add `.logfire/` to `.gitignore`. Create root `.env.example` with placeholder names only (no secrets).
- [x] **Step 2: Verify** `cd backend && uv sync && uv run pytest -q`; `uv run ruff check .`; `uv run ruff format .` (or `ruff format --check .`). Confirm existing suite passes with observability disabled and with `send_to_logfire=False`.
- [x] **Step 3: Verify invariants** `git diff -- docs/spec.md` shows only the appended §14 (sections 1–13 byte-identical); no `app.contracts` change; no API contract change; no `app.llm` output/identity change; no secret/token in docs, telemetry, artifacts, or `app.state`; `.logfire/` untracked; no `.superpowers`/junk root.
- [x] **Step 4: Verify API accuracy** against the pinned `logfire` version: exact names/signatures for `logfire.configure`, `ScrubbingOptions(extra_patterns=...)`, `LogfireLoggingHandler`, `instrument_fastapi/httpx/sqlalchemy/pydantic/system_metrics/openai/anthropic/google_genai`, `metric_counter/metric_histogram/metric_gauge`, `span/info/exception`, `testing.capfire`, `force_flush`/`shutdown`. Fix any mismatch in code/tests (not docs only).
- [x] **Step 5: Commit** locally; update `docs/plan.md` + `docs/handoff.md` and append `Task 11: complete (commits <base7>..<head7>, review clean)`. No push/merge/PR.

**Ruling:** docs + verification are their own task so the observability story is testable and the locked spec/contracts are proven untouched — the cost of skipping is unverified claims, caught by the Step 3/4 checks.

**Rulings made (Task 11):**
- `.logfire/` + `.env` + `.env.*` already in `.gitignore`, `!.env.example` already un-ignored; `.logfire/` no-op verified `git check-ignore`; **no `.gitignore` change needed**. — cost: scratch/secret committed; prevented.
- Created root `.env.example` (placeholder `LOGFIRE_*`/`UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`/optional LangSmith/OTLP + app names; **no secrets**; `LOGFIRE_TOKEN=` empty). — cost: confusing setup; mitigated.
- Observability docs added to `README.md` + `backend/README.md` (three pillars; env table; pinned `logfire==6.1.0`; `app.observability`; no `instrument_langchain`; manual `app.llm` authoritative; secrets; offline no-op; `capfire`/`send_to_logfire=False`; `.env.example`). Doc claims re-grepped vs real code; `app.observability` not `backend.app.observability`. — cost: inaccurate docs; verified.
- **Production fix (from e2e verification + fresh review):** `ObservabilitySettings.from_settings` `send_to_logfire` resolution — removed re-reading `LOGFIRE_SEND_TO_LOGFIRE` env over an explicit `Settings` value; **explicit args win over env**; env read once by `app.config.Settings`; fallback to `LOGFIRE_SEND_TO_LOGFIRE` env only when value is `None`; `parse_send_to_logfire`; previously `send_to_logfire=False`/`if-token-present` could be silently overridden by ambient env. Reviewer confirmed sound; no caller breakage; instrumentation still guarded `_safe`, `asyncio.CancelledError` not swallowed. **No locked-contract/`app.llm`-output change.** RED→GREEN (`test_no_token_is_offline_noop` failed under `LOGFIRE_SEND_TO_LOGFIRE=false`, passes after); suite **609/609**. — cost: precedence bug; tested.
- Hermetic `test_observability_settings_from_settings_defaults` (`monkeypatch.delenv`); **not weakened** (all asserts retained). — cost: ambient env false-fail; removed.
- Verified pinned `logfire==6.1.0` API accuracy: `configure`, `ScrubbingOptions(extra_patterns)`, `LogfireLoggingHandler`, `instrument_fastapi/httpx/sqlalchemy/pydantic/system_metrics/openai/anthropic/google_genai`, `metric_counter/metric_histogram/metric_gauge` + `Counter.add`/`Histogram.record`/`Gauge.set`, `span/info/exception`, `testing.capfire`, `force_flush`/`shutdown`, `MetricsOptions`, `ConsoleOptions`, **no `instrument_langchain`**. — cost: name mismatch; verified `hasattr`/`inspect.signature`.
- **Verify (Task 11):** `cd backend && uv sync --extra native && uv run pytest -q` **609 passed**; `uv run ruff check .` + `uv run ruff format --check .` clean; suite **609 passed** with `LOGFIRE_ENABLED=false`, **609 passed** with `LOGFIRE_SEND_TO_LOGFIRE=false`, **609 passed** baseline; `tests/e2e` **5 passed**; frontend `npm run build` ✓; `git diff -- docs/spec.md` empty (§1–§13 byte-identical; only §14 appended at base); no `app.contracts`/API/`app.llm`-output change; no secret/token in docs/telemetry/artifacts/`app.state`; `.logfire/` untracked; no `.superpowers`/junk root. No remote ops.
- **Fresh-context review (Task 11):** no Critical, no Important. Fixed minor `backend.app.observability`→`app.observability`. (Note: reviewer's claim of 4 pre-existing `tests/e2e` failures at base **not reproduced** here — full suite + `tests/e2e` 5/5 + 609/609 green at base and after.)
- **`Final: minor (deferred): LOGFIRE_CONSOLE=true`** `setup.py` passes `console=True`, but pinned logfire 6.1.0 `console: ConsoleOptions|Literal[False]`; raises `AttributeError` **caught+scrubbed-logged**, `_configured` not set → observability no-op; **app unaffected**; only `LOGFIRE_CONSOLE=false` (default) safe; pre-existing in base, not in Task-11 diff; docs don't promise `true`. → `logfire.ConsoleOptions()` when enabled. 
- **`Final: minor (deferred): test_one_active_run_per_repo` flaky** passed isolated + on re-run; one disabled-mode full run failed once (timing/ordering), then 609/609; pre-existing, unrelated to observability; honestly reported.
- **`Final: minor (deferred, pre-existing carried):`** `_scrubbed` silent `->{}`, `_emit` scrub outside `_safe`, `http.request.complete` not on error, `RequestLogMiddleware._exc_info`, `drive.end` after `_build`, `_once` marks installed before `_safe`, `app.observability.__all__` not incl tracing re-exports (PEP-562), deferred LLM minors from Tasks 7/8/9/10 unchanged.

---

**Plan saved.** Execution method to be chosen by the operator; no implementation has been performed by this planning session.

---

## Post-plan — frontend `src/` organization (commit `a0cf41c`)

Refactor only; no behavior, spec, contract, or API change.

- [x] Tests moved to `src/tests/` (`App`, `RunView`, `ConfirmationModal`, `checks`, `version`).
- [x] Modal moved to `src/modals/ConfirmationModal.tsx`.
- [x] Feature view `RunView.tsx` moved to `src/components/`.
- [x] API client + pure helpers (`api.ts`, `checks.ts`, `version.ts`) moved to `src/lib/`.
- [x] Imports + `frontend/README.md` paths updated; vitest `include: ['src/**/*.test.{ts,tsx}']` still matches; tsconfig `include: ["src"]` unchanged.
- [x] Verify: `npm test` **35/35**, `npm run lint` clean, `npm run build` ✓ (tsc + lint + vite).

**Ruling:** split `tests/`, `components/`, `modals/`, `lib/` in a 14-file tree — predictable seams for the next feature — the cost is one extra import hop, caught by `tsc`/build.

---

## Post-plan — CORS middleware (approach A: permissive)

Small change; **no locked-spec change; no API contract change; no new deps; no `Settings` change; no `app.llm` change.** User chose approach A ("add it, don't overcomplicate"). Commit `1079483` on `dev`; base `90ccf1d`.

- [x] **TDD RED→GREEN:** `backend/tests/api/test_cors.py` (3 tests: simple cross-origin `GET /health` → `Access-Control-Allow-Origin: *` + body intact; preflight `OPTIONS` w/ `Origin` + `Access-Control-Request-Method: POST` + `Access-Control-Request-Headers` → `200`, allow-origin `*`, `POST` in allow-methods, requested headers mirrored; no-`Origin` request unaffected) failing first, then implemented.
- [x] **Implement:** `app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])` (`fastapi.middleware.cors`, Starlette 1.10.0; no `allow_credentials` → `false`) in `create_api_app`, **added last = outermost app-added** (OTel/logfire `OpenTelemetryMiddleware` wraps outside when instrumentation is on; no reordering; preflight never reaches inner app); short-circuits preflight `OPTIONS`; SSE-safe; `/health` (added by `app.main`) covered; **existing `add_redaction_middleware` + observability `RequestLogMiddleware`/`HttpMetricsMiddleware`/instrumentation order untouched**.
- [x] **Verify:** `uv run pytest -q` **612 passed** (609 + 3); `uv run ruff check .` + `uv run ruff format --check .` clean; frontend `npm test` **35/35** + `npm run build` ✓; `docs/spec.md` untouched.
- [x] **Docs:** removed "No CORS middleware in v1" in `README.md`, `backend/README.md`, `frontend/README.md`; documented permissive CORS + no credentials; kept `VITE_API_BASE`/same-origin note.
- [x] **Hygiene:** no secrets in diff; no new junk; user's pre-existing uncommitted `frontend/src/lib/api.ts` change left untouched + uncommitted.

**Ruling:** approach A (permissive `*`, no env/`Settings`, no credentials) — simplest; requested by user — **trade-off:** any origin can call this no-auth local API (spec §11 no-auth + §13 trust model already accept; no cookies/credentials so browser sends nothing ambient) — **cost if wrong:** narrow to an origin allowlist later (was approach B) — preflight tests would catch.
