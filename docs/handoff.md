# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD:** `6abb158`
**Verify:** `cd backend && uv sync --extra native && uv run pytest -q` → **578 passed**; `uv run ruff check .` + `ruff format --check .` clean. No remote ops; no `.superpowers`; docs only `docs/{AGENTS,spec,plan,handoff}.md`. (baseline 523 + Task5 7 + Task6 12 + final-review fixes 5.)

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
- `Task 8: complete (commits 50b9e81..6abb158, review clean)`
- Final review: self-review + full suite (578) + ruff check/format clean; no locked-contract/`app.llm`-output change.

## Final review (fresh-context reviewer)
Reviewed `7fd0781..HEAD`. **No Critical.** One **Important** + minors.
- **`Final: fixed Important#1 — instrumentation-setup can break LLM call / spurious retry.** Pre-`yield` `provider_of`/`model_name_of`/`_agent_of`/`_schema_name`/`_unwrap`/`_is_fallback_model`/`_capture_payloads_enabled` were unguarded; `model_name_of` `str(v)` could raise → `complete` raise + `model.ainvoke` skipped; `trace_retry_attempt` inside `_invoke` → spurious retry. Now `_safe`-style guards + `trace_llm_call`/`trace_llm_call_sync`/`trace_retry_attempt` setup wrapped → no-op `LLMSpan` fallback + logged, re-raise nothing instrumentation; `app.llm` outputs unchanged. `test_instrumentation_failure_never_breaks_call` + `test_trace_retry_attempt_setup_failure_does_not_raise` RED→GREEN; suite 578/578; ruff clean. commit `6abb158`.
- `Final: minor (deferred): llm.retry.retryable=true when retryable=None; actual retry_now computed after span close` [use accurate `_notify` value; not output change]
- `Final: minor (deferred): llm.fallback/upgrade_pilot.llm.fallbacks = capability (RunnableWithFallbacks), not actual fallback taken; no inner-fallback child span` [LangChain hides which runnable answered; `set_fallback`/child span]
- `Final: minor (deferred): asyncio.CancelledError counts upgrade_pilot.llm.errors` [cancelled span emitted + re-raised; `.errors` not separated]
- `Final: minor (deferred): trace_llm_call_sync doesn't _finish on CancelledError/BaseException` [span not closed + no metric; sync `complete_sync` can't be asyncio-cancelled; `asyncio.CancelledError` not swallowed]
- `Final: minor (deferred): structured span _finish(ok)+metric before _scrub_obj; structured token usage unknown` [`_scrub_obj` runs outside `with`; original also raises; honest unknown]
- `Final: minor (deferred): scrubbing reuse + caller secrets threading` [`_scrub_text` no `secrets`, no `app.observability.scrub` reuse in llm.py; already scrubbed + global ScrubbingOptions; known `scrub_secrets` scrubbed for completion (commit 0e33ca1)`]
- `Final: minor (deferred): _notify getattr outside try; async observers not awaited` [`_notify` sync; observer errors logged + never break; async observer no-op today`]
- `Final: minor (deferred): _safe_log swallows logging failure (last-resort); record_llm_call not in metrics.__all__` [pre-existing pattern; harmless]
- Pre-existing unrelated: `logfire.span(f"api.{route}",...)` `{dep}`/`{run_id}` templating `FormattingFailedWarning`, `SAWarning`, `pytest-asyncio` deprecations.
Review base commit had `0e33ca1` + `90b00e3` already applied; `record_llm_call` low-cardinality + exact names + unknown-token + scrubbing verified; mutation test confirmed `test_unknown_*` + `test_unknown_tokens_are_not_counted` fail if `0` substituted.

## Immediate past — Tasks 9 & 10 (tracing + instrumentors)

### Task 9: LangGraph pipeline spans + run correlation (`commits 3448869..bf06c16`)
**Created `backend/app/observability/tracing.py`.** `span(name, **attrs)` sync + async CM; `traced(name, **attrs)` decorator (sync + async, `functools.wraps`); `graph_node_span(node_name, state)` (`graph.node.<name>`, `node`, `kind=node`, `run_id` from `state` mapping/attr when available); `traced_node(name, fn)`; `run_span(run_id, **attrs)` (`run` span). Built on `logfire.span`. **`traced` logs `logfire.exception` + re-raises `Exception`; logs cancellation + re-raises `asyncio.CancelledError` (never swallowed); cancellation/error paths close spans + emit scrubbed `span.error`/`span.cancelled`; instrumentation guarded `_safe`, never breaks a node/request/run; scrubbed attributes; no secrets.** `build_graph` wraps each node once `traced_node(name, _timed_node(name, fn))` (no routing/edge change); `_drive` wraps `async with run_span(run_id, kind="run")`; `_harvest`→`harvest` span; `_build`→`build` span. Re-exported in `app.observability.__init__`. **No locked-contract change; no `app.llm` output change.**
**Test** `tests/observability/test_tracing.py` (18). **Rulings:** strict `traced` (`logfire.exception`+re-raise `Exception`, `_exc_info=False`, scrubbed; cancelled separate); `traced_node(name, _timed_node(...))` order; `span.error`/`span.cancelled` names; `GraphInterrupt` NOT special-cased (re-raised; LangGraph→`__interrupt__`→`gate.requested`; `span.error` noise accepted); `logfire.span` sync-only wrapped for sync+async CM.

### Task 10: Subprocess logging + guarded OTel instrumentors (`commits bf06c16..fa54425`)
**`app.observability.setup.install_instrumentors(app, *, store, settings) -> None`.** Guarded `_safe`; no-op when disabled; **no double-instrumentation** (`_installed_instrumentors` set; `_once("sqlalchemy")`); `logfire.instrument_httpx()`; `logfire.instrument_sqlalchemy(engine=<store `_engine`/`engine`>)`; optional `instrument_pydantic`/`instrument_system_metrics` when enabled (`UPGRADE_PILOT_INSTRUMENT_PYDANTIC`/`..._SYSTEM_METRICS`); native `instrument_openai`/`instrument_anthropic`/`instrument_google_genai` **only when `importlib.util.find_spec` finds the client**, each guarded; optional **LangSmith OTel bridge** only when `langsmith>=0.4.25` + `LANGSMITH_TRACING=true`+`LANGSMITH_OTEL_ENABLED=true`+`LANGSMITH_OTEL_ONLY=true`, else no-op; **no `instrument_langchain`** (absent in logfire 6.1.0; verified `hasattr==False`); manual `app.llm` layer authoritative. Wired guarded in `create_api_app`. **Modified** `app/observability/setup.py`, `app/observability/middleware.py`, `app/api/app.py`, `app/observability/__init__.py`.
**Subprocess:** `app.observability.middleware.subprocess_span(tool, argv, **attrs)` guarded sync CM + `subprocess.start`/`subprocess.complete` (scrubbed argv; `returncode`; `duration`; `app.observability.tracing.span("subprocess")`; **no env values/secrets**); `app.secrets.safe_subprocess_env` **unchanged**; guarded around `app.gitwork.gitcmd.run_git` + `app.uv.command.run`. **Test** `tests/observability/test_instrumentors.py` (13). **No locked-contract change.**
**Pinning verified vs pinned `logfire==6.1.0`:** `instrument_httpx`, `instrument_sqlalchemy(engine=...)`, `instrument_pydantic`, `instrument_system_metrics`, `instrument_openai`, `instrument_anthropic`, `instrument_google_genai`, `span(msg, /, **attrs)`, **`instrument_langchain` absent**. Optional natives default-on-if-client-present + guarded (no `instrument_langchain`); manual layer authoritative.

## Verify (Tasks 9 & 10)
`cd backend && uv sync --extra native && uv run pytest -q` → **609 passed** (baseline 578 + Task9 18 + Task10 13); `uv run ruff check .` + `uv run ruff format --check .` clean. No `docs/spec.md`/`app.contracts`/API/`app.llm`-output change. No secrets in telemetry. No remote ops. No `.superpowers`/junk.

## Rulings made (Tasks 9 & 10)
- **Task 9 `traced`** `logfire.exception`+re-raise `Exception`; cancellation+re-raise `asyncio.CancelledError`; guarded; scrubbed — *cost: missed/noisy span; app behaviour unchanged; suite 609/609.*
- **Task 9 `traced_node`** wrap-once at registration composing `_timed_node` — *cost: lost span; no routing change; `test_nested_span_hierarchy`.*
- **Task 9 `GraphInterrupt`** not special-cased — *cost: `span.error` noise on gate; `__interrupt__`→`gate.requested` unchanged; strict spec reading.*
- **Task 10 natives** find_spec + guarded + `_once`, no `instrument_langchain`, manual authoritative — *cost: missing vendor span if client absent; `test_native_instrumentors_only_when_clients_exist`.*
- **Task 10 no-op/double** `_installed_instrumentors`; `_safe` — *cost: missed instrument; `test_no_double_instrumentation`.*
- **Task 10 subprocess** scrubbed argv + returncode + duration; `safe_subprocess_env` unchanged; no env/secrets — *cost: arg missed in log; `test_subprocess_logs_steps_without_env_secrets`.*

## Completion
- `Task 9: complete (commits 3448869..bf06c16, review clean)`
- `Task 10: complete (commits bf06c16..fa54425, review clean)`

## Immediate next
Per `docs/plan.md`, **Task 11: docs + `.gitignore` + `.env.example` + verification.** No locked-contract change.

## Final review (fresh-context subagent)
Reviewed `HEAD~3..HEAD`. **No Critical. No Important.** Locked contracts intact; purely additive + guarded; `asyncio.CancelledError` re-raised; pinned `logfire==6.1.0` names verified; `pytest` 609 + `ruff check` + `ruff format --check` green; no junk/`.superpowers`. `Task 9/10 complete ... review clean`.
- `Final: minor (deferred): _emit scrubs attrs outside _safe` [`middleware._emit` `scrub_attributes(attrs)` before `_safe`; guarded in practice + pre-scrubbed subprocess attrs; consider scrub inside `_safe`.]
- `Final: minor (deferred): _once marks installed before _safe` [`failed instrument_* not re-attempted; no double-instrumentation still holds; nothing silent.`]
- `Final: minor (deferred): app.observability __all__ not incl. tracing re-exports` [`from app.observability import span works via PEP-562 __getattr__; `import *` unaffected need; not a locked contract.`]
- `Final: minor (deferred→fixed): docs/plan.md Task9/10 checkboxes` [`[x] marked; rulings present.`]
