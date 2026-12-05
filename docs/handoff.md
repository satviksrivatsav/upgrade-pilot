# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD:** `31caf71`
**Verify:** `cd backend && uv sync --extra native && uv run pytest -q` → **542 passed**; `uv run ruff check .` + `ruff format --check .` clean. No remote ops; no `.superpowers`; docs only `docs/{AGENTS,spec,plan,handoff}.md`. (baseline 523 + Task5 7 + Task6 12.)

## Immediate past — Tasks 5 & 6 (observability metrics)

### Task 5: HTTP metrics (`commits e22df6f..8222cfc`)
**Created `backend/app/observability/metrics.py`** lazy cached instruments via pinned `logfire==6.1.0` `metric_counter`/`metric_histogram`/`metric_gauge` (`Counter.add`, `Histogram.record`, `Gauge.set`); guarded `_safe`, never raises, offline no-op; **low-cardinality only**.
- HTTP instruments `upgrade_pilot.http.server.requests`, `.duration`, `.errors`, `.in_flight`.
- `record_http_request(method, route, status, duration, error_type=None)`; `.errors` on 5xx/exception; `error_type` low-cardinality; no raw text.
- attrs ONLY `http.request.method`, `http.route`, `http.response.status_code`, `error.type`.
- `HttpMetricsMiddleware` (pure ASGI; `middleware.py` filled; `time.perf_counter`; `scope["route"].path` fallback `unmatched`; in_flight ±1; **never swallows**; `asyncio.CancelledError` re-raised; SSE-safe). Wired in `create_api_app` guarded; `_route_of` reused. **Modified** `app/api/app.py`, `app/observability/middleware.py`.
**Test** `tests/observability/test_http_metrics.py`. **No locked-contract change.**

### Task 6: Run/gate/retry/verification metrics + correlation (`commits 8222cfc..31caf71`)
**Produces:** `upgrade_pilot.runs.started`, `.completed`, `.failed`, `.cancelled`, `.active`; `upgrade_pilot.gate.requested`, `.resumed`; `upgrade_pilot.pre_existing.abort`, `.proceed`; `upgrade_pilot.retry.attempt`; `upgrade_pilot.verification.result`; `upgrade_pilot.graph.node.duration`.
**Recorders:** `record_run_started`, `record_run_completed`, `record_run_failed`, `record_run_cancelled`, `record_run_active(delta)`, `record_gate_requested`, `record_gate_resumed`, `record_pre_existing`, `record_retry_attempt`, `record_verification`, `record_graph_node`.
- attrs ONLY `status`, `gate`, `decision`, `kind`, `classification`; **never `run_id`/raw text**; in-process `set[run_id]` (`_ACTIVE_RUNS`/`_STARTED_RUNS`) + `_active_count` **only for gauge bookkeeping**, not metric attrs. `_STARTED_RUNS` prevents double-count on gate resume; active +1 on started, -1 on terminal, **returns to zero**; `_active_exit` guarded by `_ACTIVE_RUNS`.
- Hooked additively + guarded `_safe`/`_app` `_drive` (started/completed/failed/cancelled + active; `asyncio.CancelledError` not swallowed + re-raised + metric; `run.error` no raw secret); `app.gates.request_gate`→`record_gate_requested`; `app.gates.record_approval`→`record_gate_resumed` + `record_pre_existing` (pre-existing `abort`/`proceed`, incl `approve`/`reject` on `PRE_EXISTING_GATE`); `app.retry.RetryController`→`record_retry_attempt`; `app.verification.verify`→`record_verification`; `app.graph` `_timed_node` wrapper→`record_graph_node` (no routing change). **No behaviour change.**
**Modified:** `app/api/app.py`, `app/gates/store.py`, `app/retry/controller.py`, `app/verification/engineer.py`, `app/graph/graph.py`, `app/observability/metrics.py`.
**Test** `tests/observability/test_run_metrics.py`. **No locked-contract change.**

## Rulings made (Tasks 5 & 6)
- **`logfire` metric API verified pinned `logfire==6.1.0`**: `metric_counter/metric_histogram/metric_gauge`, `Counter.add(amount, attributes=...)`, `Histogram.record`, `Gauge.set`; **capfire `capfire.get_collected_metrics()`**: metric dicts have `data.data_points` (not top-level `data_points`); **`logfire.force_flush()` drains/resets aggregation** — read metrics via `capfire.get_collected_metrics()`; filter `upgrade_pilot.*` (FastAPI `instrument_fastapi` adds its own `http.server.*`/`http.*`). Cost if wrong: test reads empty; no app effect.
- **OTel Gauge is absolute `set`, not `add`**: `record_run_active(delta)` adjusts internal `_active_count`, `gauge.set(max(0,count))`. `_ACTIVE_RUNS` set for membership. Cost if wrong: gauge drift; guarded + `_active_exit` no-op when not active.
- **Gate.requested recorded in `app.gates.request_gate`**; **gate.resumed + pre-existing in `app.gates.record_approval`** (single point; `approve`/`reject` both funnel; api pre-existing uses `record_approval`). `_drive` `__interrupt__` does NOT re-record gate.requested (avoid double). No `record_run_cancelled` in `cancel_run` endpoint (avoid double with `_drive` `CancelledError`); active-at-gate cancel-at-gate edge noted deferred. Cost if wrong: duplicate/under count on edge.
- **Retry classification bounded** `passed|migration_caused|not_retryable`; **verification classification bounded** `migration_caused|originals_modified|none`. `status` `passed/failed`/`ok`. Cost if wrong: metric label mismatch; no app effect.
- **Pre-existing `record_pre_existing`**: `abort`→`.abort`, `proceed`→`.proceed`. `PRE_EXISTING_GATE` from `app.gates.decisions`. Cost if wrong: wrong counter.
- **`_drive` `_STARTED_RUNS`**: started once per `run_id`; active stays across gate; no active decrement on `__interrupt__`. Cost if wrong: active leak on cancel-at-gate (see deferred).
- **Per-node timing `upgrade_pilot.graph.node.duration`** added `_timed_node`; `status` `ok|error|cancelled`; `kind`=node name; `asyncio.CancelledError` re-raised. Compatible with later Task 9 `traced_node`. No routing change. Cost if wrong: noisy metric; no app effect.
- **Repo bans `.superpowers`**: ledger = `docs/plan.md` + `docs/handoff.md`. No `_safe_metric` wrapper added; `record_*` already guarded `_safe`. No silent `except: pass` (ruff S110); `_safe` logs scrubbed. Cost if wrong: extra log line; no app effect.

## Deferred minors
- **cancel-at-gate active decrement**: `cancel_run` on a run parked at a gate (no in-flight `_drive`, already returned) does not `_active_exit`; `runs.cancelled` recorded by `_drive` only. `test_active_runs_gauge_returns_to_zero` covers terminal `_drive`. Could call `record_run_cancelled` in `cancel_run` + `_ACTIVE_RUNS` guard (no double) in a later pass. Not changed (keep Task 6 additive).
- **Task 9 `traced_node`**: `_timed_node` currently wraps nodes for metrics; Task 9 should compose `traced_node(name, _timed_node(...))` or fold timing into `traced`. No conflict.
- Carried from Tasks 3/4 (unchanged): `_scrubbed` silent `->{}`, `_emit` scrub outside `_safe`, `http.request.complete` not on error, `RequestLogMiddleware` `_exc_info`, `drive.end` after `_build`, etc.

## Completion
- `Task 5: complete (commits e22df6f..8222cfc, review clean)`
- `Task 6: complete (commits 8222cfc..31caf71, review clean)`

## Immediate next
Per `docs/plan.md`, **Task 7: LLM observability** (`app.observability.llm`, `app.llm` guarded hooks). Reuse Task 5/6 metric infra; `record_llm_call` etc. No locked-contract change. Update `docs/plan.md`+`docs/handoff.md` after.
