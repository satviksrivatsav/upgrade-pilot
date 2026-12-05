"""Low-cardinality metrics (spec §14; Tasks 5 & 6).

Pydantic Logfire `metric_counter` / `metric_histogram` / `metric_gauge`
(pinned `logfire==6.1.0`: `Counter.add`, `Histogram.record`, `Gauge.set`).
Lazy instrument creation *after* Logfire is configured; cached module-level.
Every emission is guarded `_safe` — instrumentation failure is **logged and
never raised**; no silent swallowing. Offline/no-token is a no-op.

**Metric attributes are low-cardinality only**; never `run_id`, `repo_path`,
`dep`, `from_version`, `to_version`, raw error text, or raw payloads. HTTP:
`http.request.method`, `http.route`, `http.response.status_code`, `error.type`.
Run/gate/retry/verification: `status`, `gate`, `decision`, `kind`,
`classification`. An in-process `set[run_id]` is used *only* for gauge
bookkeeping (not a metric attribute).

HTTP (Task 5): `upgrade_pilot.http.server.requests`, `.duration`, `.errors`,
`.in_flight`. Run (Task 6): `upgrade_pilot.runs.started`, `.completed`,
`.failed`, `.cancelled`, `.active`. Gate: `upgrade_pilot.gate.requested`,
`.resumed`. Pre-existing: `upgrade_pilot.pre_existing.abort`, `.proceed`.
Retry: `upgrade_pilot.retry.attempt`. Verification:
`upgrade_pilot.verification.result`. Graph: `upgrade_pilot.graph.node.duration`.
"""

from __future__ import annotations

import logging
from typing import Any

import logfire

__all__ = [
    "GATE_REQUESTED",
    "GATE_RESUMED",
    "GRAPH_NODE_DURATION",
    "HTTP_DURATION",
    "HTTP_ERRORS",
    "HTTP_IN_FLIGHT",
    "HTTP_REQUESTS",
    "PRE_EXISTING_ABORT",
    "PRE_EXISTING_PROCEED",
    "RETRY_ATTEMPT",
    "RUNS_ACTIVE",
    "RUNS_CANCELLED",
    "RUNS_COMPLETED",
    "RUNS_FAILED",
    "RUNS_STARTED",
    "VERIFICATION_RESULT",
    "record_gate_requested",
    "record_gate_resumed",
    "record_graph_node",
    "record_http_request",
    "record_pre_existing",
    "record_retry_attempt",
    "record_run_active",
    "record_run_cancelled",
    "record_run_completed",
    "record_run_failed",
    "record_run_started",
    "record_verification",
]

logger = logging.getLogger("app.observability.metrics")

# --- metric names ------------------------------------------------------------
HTTP_REQUESTS = "upgrade_pilot.http.server.requests"
HTTP_DURATION = "upgrade_pilot.http.server.duration"
HTTP_ERRORS = "upgrade_pilot.http.server.errors"
HTTP_IN_FLIGHT = "upgrade_pilot.http.server.in_flight"

RUNS_STARTED = "upgrade_pilot.runs.started"
RUNS_COMPLETED = "upgrade_pilot.runs.completed"
RUNS_FAILED = "upgrade_pilot.runs.failed"
RUNS_CANCELLED = "upgrade_pilot.runs.cancelled"
RUNS_ACTIVE = "upgrade_pilot.runs.active"

GATE_REQUESTED = "upgrade_pilot.gate.requested"
GATE_RESUMED = "upgrade_pilot.gate.resumed"
PRE_EXISTING_ABORT = "upgrade_pilot.pre_existing.abort"
PRE_EXISTING_PROCEED = "upgrade_pilot.pre_existing.proceed"
RETRY_ATTEMPT = "upgrade_pilot.retry.attempt"
VERIFICATION_RESULT = "upgrade_pilot.verification.result"
GRAPH_NODE_DURATION = "upgrade_pilot.graph.node.duration"

# --- low-cardinality attribute keys -----------------------------------------
HTTP_METHOD = "http.request.method"
HTTP_ROUTE = "http.route"
HTTP_STATUS = "http.response.status_code"
ERROR_TYPE = "error.type"

ATTR_STATUS = "status"
ATTR_GATE = "gate"
ATTR_DECISION = "decision"
ATTR_KIND = "kind"
ATTR_CLASSIFICATION = "classification"

HTTP_ATTRS = frozenset({HTTP_METHOD, HTTP_ROUTE, HTTP_STATUS, ERROR_TYPE})
RUN_ATTRS = frozenset(
    {ATTR_STATUS, ATTR_GATE, ATTR_DECISION, ATTR_KIND, ATTR_CLASSIFICATION}
)
HTTP_ROUTE_UNMATCHED = "unmatched"

# Never emitted as metric attributes (defense in depth).
_FORBIDDEN_ATTRS = frozenset(
    {
        "run_id",
        "runId",
        "repo_path",
        "repoPath",
        "dep",
        "from_version",
        "to_version",
        "fromVersion",
        "toVersion",
        "path",
        "url",
        "error",
        "message",
        "raw",
        "name",
    }
)

# --- lazy cached instruments -------------------------------------------------
_requests_counter: Any = None
_duration_histogram: Any = None
_errors_counter: Any = None
_in_flight_gauge: Any = None

_runs_started_counter: Any = None
_runs_completed_counter: Any = None
_runs_failed_counter: Any = None
_runs_cancelled_counter: Any = None
_runs_active_gauge: Any = None
_gate_requested_counter: Any = None
_gate_resumed_counter: Any = None
_pre_existing_abort_counter: Any = None
_pre_existing_proceed_counter: Any = None
_retry_attempt_counter: Any = None
_verification_result_counter: Any = None
_graph_node_duration_histogram: Any = None

# In-process bookkeeping ONLY (never a metric attribute).
_ACTIVE_RUNS: set[str] = set()
_STARTED_RUNS: set[str] = set()
_active_count = 0


def _safe(action: str, fn, *args, **kwargs):
    """Run `fn`; on any error log a scrubbed message, never raise/swallow."""
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - instrumentation never breaks a request/run
        _safe_log(action)
        return None


def _safe_log(action: str) -> None:
    try:
        logger.error(
            "observability: metric %s failed; continuing", action
        )  # no secrets
    except Exception:  # noqa: BLE001 - last-resort; nothing else to do
        return


def _counter(name: str):
    return logfire.metric_counter(name)


def _histogram(name: str, unit: str = ""):
    return logfire.metric_histogram(name, unit=unit)


def _gauge(name: str, unit: str = ""):
    return logfire.metric_gauge(name, unit=unit)


def _requests():
    global _requests_counter
    if _requests_counter is None:
        _requests_counter = _safe("metric_counter", _counter, HTTP_REQUESTS)
    return _requests_counter


def _duration():
    global _duration_histogram
    if _duration_histogram is None:
        _duration_histogram = _safe(
            "metric_histogram", _histogram, HTTP_DURATION, unit="s"
        )
    return _duration_histogram


def _errors():
    global _errors_counter
    if _errors_counter is None:
        _errors_counter = _safe("metric_counter", _counter, HTTP_ERRORS)
    return _errors_counter


def _in_flight():
    global _in_flight_gauge
    if _in_flight_gauge is None:
        _in_flight_gauge = _safe("metric_gauge", _gauge, HTTP_IN_FLIGHT)
    return _in_flight_gauge


def _bounded(attrs: dict[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    """Keep only allowed low-cardinality keys; drop forbidden; stringify scalars."""
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if key not in allowed or key in _FORBIDDEN_ATTRS:
            continue
        if value is None:
            continue
        if isinstance(value, (bool, int, float)):
            out[key] = value
        else:
            out[key] = str(value)
    return out


def _http_attrs(
    method: str,
    route: str,
    status: int | None,
    error_type: str | None,
) -> dict[str, Any]:
    attrs: dict[str, Any] = {
        HTTP_METHOD: (method or "").upper() or "UNKNOWN",
        HTTP_ROUTE: route or HTTP_ROUTE_UNMATCHED,
    }
    if status is not None:
        attrs[HTTP_STATUS] = int(status)
    if error_type:
        attrs[ERROR_TYPE] = str(error_type)
    return _bounded(attrs, HTTP_ATTRS)


def record_http_request(
    method: str,
    route: str,
    status: int | None,
    duration: float,
    error_type: str | None = None,
) -> None:
    """Record one HTTP request: `.requests`, `.duration`, `.errors` (5xx/exc).

    `duration` in seconds. `error_type` low-cardinality (e.g. exception class
    name or `"<status>"`); raw error text is NEVER recorded. Guarded.
    """
    attrs = _http_attrs(method, route, status, error_type)
    _safe("http.requests", _add, _requests(), 1, attrs)
    _safe("http.duration", _record, _duration(), float(duration), attrs)
    is_error = bool(error_type) or (status is not None and int(status) >= 500)
    if is_error:
        err_attrs = dict(attrs)
        if not error_type and status is not None:
            err_attrs[ERROR_TYPE] = str(int(status))
        _safe("http.errors", _add, _errors(), 1, _bounded(err_attrs, HTTP_ATTRS))


def _set_in_flight(value: int) -> None:
    _safe("http.in_flight", _set, _in_flight(), max(0, int(value)))


def _set_in_flight_delta(delta: int) -> None:
    """HTTP in-flight bookkeeping (separate from run active count)."""
    global _http_in_flight
    _http_in_flight = max(0, _http_in_flight + delta)
    _set_in_flight(_http_in_flight)


_http_in_flight = 0


def _add(instrument, amount, attributes):
    if instrument is None:
        return
    instrument.add(amount, attributes=attributes)


def _record(instrument, amount, attributes):
    if instrument is None:
        return
    instrument.record(amount, attributes=attributes)


def _set(instrument, amount, attributes=None):
    if instrument is None:
        return
    instrument.set(amount, attributes=attributes or {})


# --- Task 6: run/gate/retry/verification ------------------------------------
def _runs_started():
    global _runs_started_counter
    if _runs_started_counter is None:
        _runs_started_counter = _safe("metric_counter", _counter, RUNS_STARTED)
    return _runs_started_counter


def _runs_completed():
    global _runs_completed_counter
    if _runs_completed_counter is None:
        _runs_completed_counter = _safe("metric_counter", _counter, RUNS_COMPLETED)
    return _runs_completed_counter


def _runs_failed():
    global _runs_failed_counter
    if _runs_failed_counter is None:
        _runs_failed_counter = _safe("metric_counter", _counter, RUNS_FAILED)
    return _runs_failed_counter


def _runs_cancelled():
    global _runs_cancelled_counter
    if _runs_cancelled_counter is None:
        _runs_cancelled_counter = _safe("metric_counter", _counter, RUNS_CANCELLED)
    return _runs_cancelled_counter


def _runs_active():
    global _runs_active_gauge
    if _runs_active_gauge is None:
        _runs_active_gauge = _safe("metric_gauge", _gauge, RUNS_ACTIVE)
    return _runs_active_gauge


def _gate_requested():
    global _gate_requested_counter
    if _gate_requested_counter is None:
        _gate_requested_counter = _safe("metric_counter", _counter, GATE_REQUESTED)
    return _gate_requested_counter


def _gate_resumed():
    global _gate_resumed_counter
    if _gate_resumed_counter is None:
        _gate_resumed_counter = _safe("metric_counter", _counter, GATE_RESUMED)
    return _gate_resumed_counter


def _pre_existing_abort():
    global _pre_existing_abort_counter
    if _pre_existing_abort_counter is None:
        _pre_existing_abort_counter = _safe(
            "metric_counter", _counter, PRE_EXISTING_ABORT
        )
    return _pre_existing_abort_counter


def _pre_existing_proceed():
    global _pre_existing_proceed_counter
    if _pre_existing_proceed_counter is None:
        _pre_existing_proceed_counter = _safe(
            "metric_counter", _counter, PRE_EXISTING_PROCEED
        )
    return _pre_existing_proceed_counter


def _retry_attempt():
    global _retry_attempt_counter
    if _retry_attempt_counter is None:
        _retry_attempt_counter = _safe("metric_counter", _counter, RETRY_ATTEMPT)
    return _retry_attempt_counter


def _verification_result():
    global _verification_result_counter
    if _verification_result_counter is None:
        _verification_result_counter = _safe(
            "metric_counter", _counter, VERIFICATION_RESULT
        )
    return _verification_result_counter


def _graph_node_duration():
    global _graph_node_duration_histogram
    if _graph_node_duration_histogram is None:
        _graph_node_duration_histogram = _safe(
            "metric_histogram", _histogram, GRAPH_NODE_DURATION, unit="s"
        )
    return _graph_node_duration_histogram


def _run_attrs(**attrs: Any) -> dict[str, Any]:
    return _bounded(attrs, RUN_ATTRS)


def record_run_started(run_id: str | None = None, **attrs: Any) -> None:
    """`upgrade_pilot.runs.started` once per run; active +1. No run_id attr."""
    if run_id:
        if run_id in _STARTED_RUNS:
            return  # resume must not double-count started
        _STARTED_RUNS.add(run_id)
        _active_enter(run_id)
    _safe("runs.started", _add, _runs_started(), 1, _run_attrs(**attrs))


def _active_enter(run_id: str | None) -> None:
    if not run_id or run_id in _ACTIVE_RUNS:
        return
    _ACTIVE_RUNS.add(run_id)
    record_run_active(+1)


def _active_exit(run_id: str | None) -> None:
    if not run_id or run_id not in _ACTIVE_RUNS:
        return
    _ACTIVE_RUNS.discard(run_id)
    # drain started bookkeeping on terminal; avoids unbounded growth + allows retry re-count
    _STARTED_RUNS.discard(run_id)
    record_run_active(-1)


def record_run_active(delta: int) -> None:
    """Adjust `upgrade_pilot.runs.active` gauge by `delta`. No attributes.

    In-process `_ACTIVE_RUNS` set used only for bookkeeping; the count is
    never a metric attribute. Never negative.
    """
    global _active_count
    _active_count = max(0, _active_count + int(delta))
    _safe("runs.active", _set, _runs_active(), _active_count, {})


def _finish_run(run_id: str | None, instrument_fn, action: str, **attrs: Any) -> None:
    _safe(action, _add, instrument_fn(), 1, _run_attrs(**attrs))
    _active_exit(run_id)


def record_run_completed(run_id: str | None = None, **attrs: Any) -> None:
    """`upgrade_pilot.runs.completed`; active -1."""
    _finish_run(run_id, _runs_completed, "runs.completed", **attrs)


def record_run_failed(run_id: str | None = None, **attrs: Any) -> None:
    """`upgrade_pilot.runs.failed`; active -1."""
    _finish_run(run_id, _runs_failed, "runs.failed", **attrs)


def record_run_cancelled(run_id: str | None = None, **attrs: Any) -> None:
    """`upgrade_pilot.runs.cancelled`; active -1."""
    _finish_run(run_id, _runs_cancelled, "runs.cancelled", **attrs)


def record_gate_requested(**attrs: Any) -> None:
    """`upgrade_pilot.gate.requested`. attrs `gate`,`kind`,... bounded."""
    _safe("gate.requested", _add, _gate_requested(), 1, _run_attrs(**attrs))


def record_gate_resumed(**attrs: Any) -> None:
    """`upgrade_pilot.gate.resumed`. attrs `gate`,`decision`,... bounded."""
    _safe("gate.resumed", _add, _gate_resumed(), 1, _run_attrs(**attrs))


def record_pre_existing(decision: str | None = None, **attrs: Any) -> None:
    """`upgrade_pilot.pre_existing.abort` / `.proceed`. attr `decision`."""
    dec = (decision or attrs.pop("decision", "") or "").strip().lower()
    bounded = _run_attrs(decision=dec, **attrs)
    if dec == "abort":
        _safe("pre_existing.abort", _add, _pre_existing_abort(), 1, bounded)
    else:
        _safe("pre_existing.proceed", _add, _pre_existing_proceed(), 1, bounded)


def record_retry_attempt(**attrs: Any) -> None:
    """`upgrade_pilot.retry.attempt`. attrs `kind`,`classification`,... bounded."""
    _safe("retry.attempt", _add, _retry_attempt(), 1, _run_attrs(**attrs))


def record_verification(**attrs: Any) -> None:
    """`upgrade_pilot.verification.result`. attrs `status`,`kind`,... bounded."""
    _safe("verification.result", _add, _verification_result(), 1, _run_attrs(**attrs))


def record_graph_node(
    name: str, duration: float, status: str = "ok", **attrs: Any
) -> None:
    """Per-node timing `upgrade_pilot.graph.node.duration`. `kind`=node name."""
    bounded = _run_attrs(kind=name, status=status, **attrs)
    _safe(
        "graph.node.duration", _record, _graph_node_duration(), float(duration), bounded
    )


# --- Task 7/8: LLM metrics --------------------------------------------------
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

# LLM low-cardinality attribute keys (spec §14 Task 8). Never run_id/raw text.
GEN_AI_SYSTEM = "gen_ai.system"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
LLM_AGENT = "llm.agent"
LLM_OPERATION = "llm.operation"
ATTR_LLM_STRUCTURED = "llm.structured"
GEN_AI_TOKEN_TYPE = "gen_ai.token.type"
LLM_ATTRS = frozenset(
    {
        GEN_AI_SYSTEM,
        GEN_AI_REQUEST_MODEL,
        LLM_AGENT,
        LLM_OPERATION,
        ATTR_LLM_STRUCTURED,
        ERROR_TYPE,
    }
)
GEN_AI_METRIC_ATTRS = frozenset(
    {
        GEN_AI_SYSTEM,
        GEN_AI_REQUEST_MODEL,
        LLM_AGENT,
        LLM_OPERATION,
        GEN_AI_TOKEN_TYPE,
        ERROR_TYPE,
    }
)

_llm_calls_counter: Any = None
_llm_errors_counter: Any = None
_llm_retries_counter: Any = None
_llm_fallbacks_counter: Any = None
_llm_structured_counter: Any = None
_llm_duration_histogram: Any = None
_llm_tokens_input_counter: Any = None
_llm_tokens_output_counter: Any = None
_llm_tokens_total_counter: Any = None
_gen_ai_token_usage_histogram: Any = None
_gen_ai_operation_duration_histogram: Any = None


def _lazy(name: str, slot: str, kind: str = "counter", unit: str = ""):
    globals_slot = slot
    if globals().get(globals_slot) is None:
        factory = _counter if kind == "counter" else _histogram
        args = (name,) if kind == "counter" else (name, unit)
        globals()[globals_slot] = _safe("metric_" + kind, factory, *args)
    return globals().get(globals_slot)


def record_llm_call(
    *,
    provider: str | None = None,
    model: str | None = None,
    agent: str | None = None,
    operation: str | None = None,
    structured: bool = False,
    status: str = "ok",
    error_type: str | None = None,
    duration: float = 0.0,
    retries: int = 0,
    fallback: bool = False,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    total_tokens: int | None = None,
    **_drop: Any,  # e.g. run_id / prompt / completion -> never recorded
) -> None:
    """Record LLM metrics at span close (Task 8). Low-cardinality only.

    `upgrade_pilot.llm.calls`, `.errors`, `.retries`, `.fallbacks`,
    `.structured`, `.duration`, `.tokens.input`, `.tokens.output`,
    `.tokens.total`; OTel `gen_ai.client.token.usage`,
    `gen_ai.client.operation.duration`. Unknown tokens are NOT counted.
    Never `run_id`/raw text. Guarded `_safe`; never raises.
    """
    attrs = _bounded(
        {
            GEN_AI_SYSTEM: provider or "unknown",
            GEN_AI_REQUEST_MODEL: model or "unknown",
            LLM_AGENT: agent or "unknown",
            LLM_OPERATION: operation or "unknown",
            ATTR_LLM_STRUCTURED: bool(structured),
        },
        LLM_ATTRS,
    )
    err_attrs = dict(attrs)
    if error_type:
        err_attrs[ERROR_TYPE] = str(error_type)

    # calls
    _safe("llm.calls", _add, _lazy(LLM_CALLS, "_llm_calls_counter"), 1, attrs)
    # duration
    dur = max(0.0, float(duration))
    _safe(
        "llm.duration",
        _record,
        _lazy(LLM_DURATION, "_llm_duration_histogram", "histogram", "s"),
        dur,
        attrs,
    )
    _safe(
        "gen_ai.operation.duration",
        _record,
        _lazy(
            GEN_AI_OPERATION_DURATION,
            "_gen_ai_operation_duration_histogram",
            "histogram",
            "s",
        ),
        dur,
        _bounded(err_attrs, GEN_AI_METRIC_ATTRS),
    )
    # errors
    if status == "error" or error_type:
        _safe(
            "llm.errors", _add, _lazy(LLM_ERRORS, "_llm_errors_counter"), 1, err_attrs
        )
    # retries
    if retries and int(retries) > 0:
        _safe(
            "llm.retries",
            _add,
            _lazy(LLM_RETRIES, "_llm_retries_counter"),
            int(retries),
            attrs,
        )
    # fallbacks
    if fallback:
        _safe(
            "llm.fallbacks",
            _add,
            _lazy(LLM_FALLBACKS, "_llm_fallbacks_counter"),
            1,
            attrs,
        )
    # structured
    if structured:
        _safe(
            "llm.structured",
            _add,
            _lazy(LLM_STRUCTURED, "_llm_structured_counter"),
            1,
            attrs,
        )

    # token usage (skip unknown; never fabricated 0)
    token_attrs = _bounded(
        {k: attrs[k] for k in attrs if k != ATTR_LLM_STRUCTURED}, GEN_AI_METRIC_ATTRS
    )
    if input_tokens is not None:
        _safe(
            "llm.tokens.input",
            _add,
            _lazy(LLM_TOKENS_INPUT, "_llm_tokens_input_counter"),
            int(input_tokens),
            attrs,
        )
        _safe(
            "gen_ai.token.usage.input",
            _record,
            _lazy(
                GEN_AI_TOKEN_USAGE,
                "_gen_ai_token_usage_histogram",
                "histogram",
                "token",
            ),
            int(input_tokens),
            {**token_attrs, GEN_AI_TOKEN_TYPE: "input"},
        )
    if output_tokens is not None:
        _safe(
            "llm.tokens.output",
            _add,
            _lazy(LLM_TOKENS_OUTPUT, "_llm_tokens_output_counter"),
            int(output_tokens),
            attrs,
        )
        _safe(
            "gen_ai.token.usage.output",
            _record,
            _lazy(
                GEN_AI_TOKEN_USAGE,
                "_gen_ai_token_usage_histogram",
                "histogram",
                "token",
            ),
            int(output_tokens),
            {**token_attrs, GEN_AI_TOKEN_TYPE: "output"},
        )
    if total_tokens is not None:
        _safe(
            "llm.tokens.total",
            _add,
            _lazy(LLM_TOKENS_TOTAL, "_llm_tokens_total_counter"),
            int(total_tokens),
            attrs,
        )
