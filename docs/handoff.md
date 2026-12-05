# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD:** `90b00e3`
**Verify:** `cd backend && uv sync --extra native && uv run pytest -q` → **576 passed**; `uv run ruff check .` + `ruff format --check .` clean. No remote ops; no `.superpowers`; docs only `docs/{AGENTS,spec,plan,handoff}.md`. (baseline 523 + Task5 7 + Task6 12 + final-review fixes 5.)

## Immediate past — Tasks 5 & 6 (observability metrics)

### Task 5: HTTP metrics (`commits e22df6f..8222cfc`)
**Created `backend/app/observability/metrics.py`** lazy cached instruments via pinned `logfire==6.1.0` `metric_counter`/`metric_histogram`/`metric_gauge` (`Counter.add`, `Histogram.record`, `Gauge.set`); guarded `_safe`, never raises, offline no-op; **low-cardinality only**.
- HTTP instruments `upgrade_pilot.http.server.requests`, `.duration`, `.errors`, `.in_flight`.
- `record_http_request(method, route, status, duration, error_type=None)`; `.errors` on 5xx/exception; `error_type` low-cardinality; no raw text.
- attrs ONLY `http.request.method`, `http.route`, `http.response.status_code`, `error.type`.
- `HttpMetricsMiddleware` (pure ASGI; `middleware.py` filled; `time.perf_counter`; `scope["route"].path` fallback `unmatched`; in_flight ±1; **never swallows**; `asyncio.CancelledError` re-raised; SSE-safe). Wired in `create_api_app` guarded; `_route_of` reused. **Modified** `app/api/app.py`, `app/observability/middleware.py`.
**Test** `tests/observability/test_http_metrics.py`. **No locked-contract change.**

### Task 6: Run/gate/retry/verification metrics + correlation (`commits 8222cfc..9bfe75f`)
**Produces:** `upgrade_pilot.runs.started`, `.completed`, `.failed`, `.cancelled`, `.active`; `upgrade_pilot.gate.requested`, `.resumed`; `upgrade_pilot.pre_existing.abort`, `.proceed`; `upgrade_pilot.retry.attempt`; `upgrade_pilot.verification.result`; `upgrade_pilot.graph.node.duration`.
**Recorders:** `record_run_started`, `record_run_completed`, `record_run_failed`, `record_run_cancelled`, `record_run_active(delta)`, `record_gate_requested`, `record_gate_resumed`, `record_pre_existing`, `record_retry_attempt`, `record_verification`, `record_graph_node`.
- attrs ONLY `status`, `gate`, `decision`, `kind`, `classification`; **never `run_id`/raw text**; in-process `set[run_id]` (`_ACTIVE_RUNS`/`_STARTED_RUNS`) + `_active_count` **only for gauge bookkeeping**, not metric attrs. `_STARTED_RUNS` prevents double-count on gate resume; active +1 on started, -1 on terminal, **returns to zero**; `_active_exit` guarded by `_ACTIVE_RUNS`.
- Hooked additively + guarded `_safe`/`_app` `_drive` (started/completed/failed/cancelled + active; `asyncio.CancelledError` not swallowed + re-raised + metric; `run.error` no raw secret); `app.gates.request_gate`→`record_gate_requested`; `app.gates.record_approval`→`record_gate_resumed` + `record_pre_existing` (pre-existing `abort`/`proceed`, incl `approve`/`reject` on `PRE_EXISTING_GATE`); `app.retry.RetryController`→`record_retry_attempt`; `app.verification.verify`→`record_verification`; `app.graph` `_timed_node` wrapper→`record_graph_node` (no routing change). **No behaviour change.**
**Modified:** `app/api/app.py`, `app/gates/store.py`, `app/retry/controller.py`, `app/verification/engineer.py`, `app/graph/graph.py`, `app/observability/metrics.py`.
**Test** `tests/observability/test_run_metrics.py`. **No locked-contract change.**

## Immediate past — Tasks 7 & 8 (LLM observability + LLM metrics)

### Task 7: LLM observability (provider-agnostic spans) (`commits 7fd0781..50b9e81`)
**Created `backend/app/observability/llm.py`.** `trace_llm_call(...)` async CM (+ sync `trace_llm_call_sync`) → `LLMSpan`; one span per LLM call; `trace_retry_attempt(...)` child span per retry attempt; one `llm.structured`; `llm.fallback`; `LangChainLogfireCallbackHandler(BaseCallbackHandler)` (opt-in LangChain-native; manual layer authoritative); `extract_token_usage(message)->dict[str,int|str]`. `gen_ai.*`+`llm.*`: `gen_ai.system`, `gen_ai.request.model`, `gen_ai.operation.name`, `llm.operation`, `llm.agent`, `llm.structured`, `llm.structured_method`, `llm.schema`, `gen_ai.request.max_tokens`, `gen_ai.request.temperature`, `llm.message_count`, `llm.fallback`, `llm.retries`, `run_id`, `gen_ai.usage.{input,output,total}_tokens`, `llm.status`, `error.type`, `llm.duration_ms`; token usage `"unknown"` when absent (never fabricated). Payload capture opt-in scrubbed default off (`UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`; `gen_ai.prompt`/`gen_ai.completion`; `scrub`/`scrub_messages`/`scrub_secrets`; known `scrub_secrets`). **No secrets/BYOK/`LOGFIRE_TOKEN`.** Guarded `_safe`, never raises; `asyncio.CancelledError` not swallowed. No `app.llm` output change; no vendor import; `app.llm.factory` sole instantiator.
- **Modify** `app.llm.provider` `complete`/`complete_sync`, `app.llm.structured.structured`: guarded lazy hooks (`logging.exception` on import failure, continue); optional `callbacks=None`→`config={"callbacks":callbacks}` (merge); optional `observer=None`. `app.llm.retry.retry_async` optional `observer=None` (`attempt_started`/`attempt_failed`/`attempt_succeeded`, guarded; default identical). No locked-contract change.
- **Test** `tests/observability/test_llm_observability.py` (22).

### Task 8: LLM metrics (`commits 50b9e81..90b00e3`)
Recorded from `app.observability.llm` at span close via **`app.observability.metrics.record_llm_call`** (Task 5 infra; lazy cached; `_safe`; `_bounded`; no `run_id`/raw text; `_drop`).
- `upgrade_pilot.llm.calls`, `.errors`, `.retries`, `.fallbacks`, `.structured`, `.duration`, `.tokens.input`, `.tokens.output`, `.tokens.total`; OTel `gen_ai.client.token.usage`, `gen_ai.client.operation.duration`.
- low-cardinality ONLY `gen_ai.system`, `gen_ai.request.model`, `llm.agent`, `llm.operation`, `llm.structured`, `error.type`, `gen_ai.token.type`; **unknown tokens NOT counted**; `gen_ai.token.type`=input/output for token usage.
- **Test** `tests/observability/test_llm_metrics.py` (7).

## Rulings made (Tasks 5 & 6)
- **`logfire` metric API verified pinned `logfire==6.1.0`**: `metric_counter/metric_histogram/metric_gauge`, `Counter.add(amount, attributes=...)`, `Histogram.record`, `Gauge.set`; **capfire `capfire.get_collected_metrics()`**: metric dicts have `data.data_points` (not top-level `data_points`); **`logfire.force_flush()` drains/resets aggregation** — read metrics via `capfire.get_collected_metrics()`; filter `upgrade_pilot.*` (FastAPI `instrument_fastapi` adds its own `http.server.*`/`http.*`). Cost if wrong: test reads empty; no app effect.
- **OTel Gauge is absolute `set`, not `add`**: `record_run_active(delta)` adjusts internal `_active_count`, `gauge.set(max(0,count))`. `_ACTIVE_RUNS` set for membership. Cost if wrong: gauge drift; guarded + `_active_exit` no-op when not active.
- **Gate.requested recorded once in `app.gates.request_gate`**; **gate.resumed + pre-existing exactly-once** (Task-6 I3 fix): `record_gate_resumed`/`record_pre_existing` in `app.gates.approve`/`reject` (`_emit_resumed`) AND `app.api.post_pre_existing`, **not** in `app.gates.record_approval`, so `app.api`→`approve`+`_drive`→`app.gates.record_approval` can't double-count; `_drive` `__interrupt__` does NOT re-record gate.requested; `app.gates.record_approval` no longer records gate/pre-existing metrics. Cost if wrong: duplicate/missed on edge.
- **Retry classification bounded** `passed|migration_caused|not_retryable`; **verification classification bounded** `migration_caused|originals_modified|none`. `status` `passed/failed`/`ok`. Cost if wrong: metric label mismatch; no app effect.
- **Pre-existing `record_pre_existing`**: `abort`→`.abort`, `proceed`→`.proceed`. `PRE_EXISTING_GATE` from `app.gates.decisions`. Cost if wrong: wrong counter.
- **`_drive` `_STARTED_RUNS`**: started once per `run_id`; active stays across gate; no active decrement on `__interrupt__`; `_active_exit` discards `_STARTED_RUNS` on terminal (drains; no unbounded growth; retry re-counts). Cost if wrong: active leak.
- **Per-node timing `upgrade_pilot.graph.node.duration`** added `_timed_node`; `status` `ok|error|cancelled`; `kind`=node name; `asyncio.CancelledError` re-raised. Compatible with later Task 9 `traced_node`. No routing change. Cost if wrong: noisy metric; no app effect.
- **Repo bans `.superpowers`**: ledger = `docs/plan.md` + `docs/handoff.md`. No `_safe_metric` wrapper added; `record_*` already guarded `_safe`. No silent `except: pass` (ruff S110); `_safe` logs. **`_safe` airtight**: instrument creation (`_requests`, Task-6 `_*`) inside `_safe`; `_timed_node` `finally` + `_app`; `asyncio.CancelledError` never swallowed (`BaseException`). Cost if wrong: log line; no app effect.

## Deferred minors
- **Task 9 `traced_node`**: `_timed_node` currently wraps nodes for metrics; Task 9 should compose `traced_node(name, _timed_node(...))` or fold timing into `traced`. No conflict.
- Carried from Tasks 3/4 (unchanged): `_scrubbed` silent `->{}`, `_emit` scrub outside `_safe`, `http.request.complete` not on error, `RequestLogMiddleware` `_exc_info`, `drive.end` after `_build`, etc.

## Completion
- `Task 5: complete (commits e22df6f..8222cfc, review clean)`
- `Task 6: complete (commits 8222cfc..9bfe75f, review clean)`

## Immediate next
Per `docs/plan.md`, **Task 9: LangGraph pipeline spans + run correlation** (`app.observability.tracing`, `traced_node`, `run_span`; wrap nodes in `build_graph`, `_drive` `run_span`; compose `_timed_node` per Task 6 note). No locked-contract change. Update `docs/plan.md`+`docs/handoff.md` after.

## Completion
- `Task 7: complete (commits 7fd0781..50b9e81, review clean)`
- `Task 8: complete (commits 50b9e81..90b00e3, review clean)`
- Final review: self-review + full suite (576) + ruff check/format clean; no locked-contract/`app.llm`-output change.