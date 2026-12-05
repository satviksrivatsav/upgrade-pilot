"""Provider-agnostic LLM observability (spec §14 Tasks 7 & 8).

`trace_llm_call(...)` async context manager opens **one span per LLM call**;
`trace_retry_attempt(...)` opens one **child span per retry attempt**; one span
for `structured`; one for fallback. `gen_ai.*` (OpenTelemetry GenAI semconv)
+ `llm.*` attributes: provider/system, model, agent, operation, structured
method/schema, `max_tokens`, temperature, message count, token usage
(input/output/total), duration, status, error type, retry attempt, retryable,
fallback, run correlation. **No secrets**; BYOK key never logged; payloads
(prompt/completion) capture is **opt-in + scrubbed, default off**
(`UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`). Token usage `"unknown"` when provider
omits (never fabricated). Everything guarded: instrumentation failure is
logged and **never breaks an `app.llm` call**; `asyncio.CancelledError` not
swallowed. `app.llm` imports this lazily + guarded; `app.llm.factory` stays
sole provider instantiator; `app.llm` outputs unchanged.

At span close records LLM metrics via `app.observability.metrics.record_llm_call`
(Task 8). `LangChainLogfireCallbackHandler` lets callers opt into
LangChain-native callback spans; the manual span layer stays authoritative.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Mapping
from typing import Any

import logfire
from langchain_core.callbacks import BaseCallbackHandler

__all__ = [
    "LLMSpan",
    "LangChainLogfireCallbackHandler",
    "extract_token_usage",
    "trace_llm_call",
    "trace_llm_call_sync",
    "trace_retry_attempt",
]

logger = logging.getLogger("app.observability.llm")

UNKNOWN = "unknown"
_REDACTED = "***REDACTED***"

# --- low-cardinality metric attribute keys (Task 8) --------------------------
ATTR_GEN_AI_SYSTEM = "gen_ai.system"
ATTR_GEN_AI_MODEL = "gen_ai.request.model"
ATTR_LLM_AGENT = "llm.agent"
ATTR_LLM_OPERATION = "llm.operation"
ATTR_LLM_STRUCTURED = "llm.structured"
ATTR_ERROR_TYPE = "error.type"

CAPTURE_PAYLOADS_ENV = "UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS"


# ---------------------------------------------------------------------------
# guards
# ---------------------------------------------------------------------------
def _safe(action: str, fn, *args, **kwargs):
    """Run `fn`; on any error log a scrubbed message, never raise/swallow."""
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        _safe_log(action)
        return None


def _safe_log(action: str) -> None:
    try:
        logger.error("observability: llm %s failed; continuing", action)  # no secrets
    except Exception:  # noqa: BLE001 - last-resort; nothing else to do
        return


def _scrub(value: Any) -> Any:
    """Scrub secrets; guarded. Reuses locked `app.llm.scrub`."""
    try:
        from app.llm.scrub import scrub

        return scrub(value)
    except Exception:  # noqa: BLE001
        _safe_log("scrub")
        return _REDACTED


def _scrub_text(text: Any) -> str:
    try:
        from app.llm.scrub import scrub_secrets

        return scrub_secrets(str(text))
    except Exception:  # noqa: BLE001
        _safe_log("scrub_text")
        return _REDACTED


def _emit(name: str, **attrs: Any) -> None:
    """Single guarded emission point (metrics). Patchable; never raises."""
    try:
        _emit_metrics(name, **attrs)
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        _safe_log("emit")


def _emit_metrics(name: str, **attrs: Any) -> None:
    if name != "llm_call":
        return
    from app.observability.metrics import record_llm_call

    record_llm_call(**attrs)


# ---------------------------------------------------------------------------
# capture-payload flag
# ---------------------------------------------------------------------------
def _capture_payloads_enabled(flag: bool | None) -> bool:
    try:
        if flag is not None:
            return bool(flag)
        val = os.environ.get(CAPTURE_PAYLOADS_ENV, "").strip().lower()
        return val in {"1", "true", "yes", "on"}
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return False


# ---------------------------------------------------------------------------
# model introspection (provider-agnostic; never reads any key)
# ---------------------------------------------------------------------------
def _unwrap(model: Any) -> Any:
    """Unwrap `RunnableWithFallbacks` to the inner model for identity reads."""
    try:
        inner = getattr(model, "runnable", None)
        if inner is not None and type(model).__name__ == "RunnableWithFallbacks":
            return inner
        return model
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return model


def _is_fallback_model(model: Any) -> bool:
    try:
        if model is None:
            return False
        if type(model).__name__ == "RunnableWithFallbacks":
            return True
        return bool(getattr(model, "fallbacks", None))
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return False


def provider_of(model: Any) -> str:
    """Provider/system name; `unknown` when not exposed. Never a key."""
    try:
        m = _unwrap(model)
        if m is None:
            return UNKNOWN
        for attr in ("provider", "provider_name", "_llm_type"):
            v = getattr(m, attr, None)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return UNKNOWN
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return UNKNOWN


def model_name_of(model: Any) -> str:
    """Model id/name; `unknown` when not exposed. Never a key."""
    try:
        m = _unwrap(model)
        if m is None:
            return UNKNOWN
        for attr in ("model", "model_name", "model_id"):
            v = getattr(m, attr, None)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if v is not None and not isinstance(v, (dict, list, bool)):
                s = str(v).strip()
                if s:
                    return s
        name = getattr(m, "name", None)
        if isinstance(name, str) and name.strip():
            return name.strip()
        llm_type = getattr(m, "_llm_type", None)
        if isinstance(llm_type, str) and llm_type.strip():
            return llm_type.strip()
        return UNKNOWN
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return UNKNOWN


def _agent_of(model: Any, agent: str | None) -> str:
    try:
        if agent:
            return str(agent)
        v = getattr(_unwrap(model), "agent", None)
        if isinstance(v, str) and v.strip():
            return v.strip()
        return UNKNOWN
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return UNKNOWN


def _schema_name(schema: Any) -> str:
    try:
        if schema is None:
            return UNKNOWN
        name = getattr(schema, "__name__", None)
        if isinstance(name, str) and name.strip():
            return name.strip()
        if isinstance(schema, Mapping):
            title = schema.get("title") or schema.get("name")
            if isinstance(title, str) and title.strip():
                return title.strip()
            if schema.get("type") == "object":
                return "object"
        return UNKNOWN
    except Exception:  # noqa: BLE001 - instrumentation never breaks a call
        return UNKNOWN


# ---------------------------------------------------------------------------
# token usage
# ---------------------------------------------------------------------------
def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError, AttributeError:
            return None
    return None


def extract_token_usage(message: Any) -> dict[str, int | str]:
    """Token usage `{input_tokens, output_tokens, total_tokens}`.

    `int` when known; `"unknown"` when provider omits (never fabricated).
    Sources: `usage_metadata` (`input_tokens`/`output_tokens`/`total_tokens`)
    and `response_metadata.token_usage` / `response_metadata.usage`
    (`prompt_tokens`/`completion_tokens` or `input_tokens`/`output_tokens`,
    `total_tokens`). `total_tokens` derived only when both input+output known.
    """
    unknown = {
        "input_tokens": UNKNOWN,
        "output_tokens": UNKNOWN,
        "total_tokens": UNKNOWN,
    }
    try:
        inp: int | None = None
        out: int | None = None
        tot: int | None = None

        usage_meta = getattr(message, "usage_metadata", None)
        if isinstance(usage_meta, Mapping) and usage_meta:
            inp = _as_int(usage_meta.get("input_tokens"))
            out = _as_int(usage_meta.get("output_tokens"))
            tot = _as_int(usage_meta.get("total_tokens"))

        if inp is None and out is None and tot is None:
            response_metadata = getattr(message, "response_metadata", None)
            if isinstance(response_metadata, Mapping):
                tu = response_metadata.get("token_usage")
                if not isinstance(tu, Mapping):
                    tu = response_metadata.get("usage")
                if isinstance(tu, Mapping):
                    inp = _as_int(tu.get("input_tokens", tu.get("prompt_tokens")))
                    out = _as_int(tu.get("output_tokens", tu.get("completion_tokens")))
                    tot = _as_int(tu.get("total_tokens"))
                    if inp is None and out is None and tot is None:
                        # OpenAI `usage` shape nested under `usage`
                        inp = _as_int(tu.get("prompt_tokens"))
                        out = _as_int(tu.get("completion_tokens"))

        if tot is None and inp is not None and out is not None:
            tot = inp + out

        return {
            "input_tokens": inp if inp is not None else UNKNOWN,
            "output_tokens": out if out is not None else UNKNOWN,
            "total_tokens": tot if tot is not None else UNKNOWN,
        }
    except Exception:  # noqa: BLE001
        _safe_log("extract_token_usage")
        return unknown


# ---------------------------------------------------------------------------
# span lifecycle
# ---------------------------------------------------------------------------
def _open_span(name: str, attributes: dict[str, Any]):
    """Guarded `logfire.span`; returns entered span or None."""
    safe_attrs = {k: _scrub(v) for k, v in attributes.items()}
    span = _safe("span_create", logfire.span, name, **safe_attrs)
    if span is None:
        return None
    _safe("span_enter", span.__enter__)
    return span


def _set_attributes(span: Any, attributes: dict[str, Any]) -> None:
    if span is None:
        return
    for key, value in attributes.items():
        _safe("span_set_attribute", span.set_attribute, key, _scrub(value))


def _close_span(span: Any) -> None:
    if span is None:
        return
    _safe("span_close", span.__exit__, None, None, None)


# ---------------------------------------------------------------------------
# LLMSpan
# ---------------------------------------------------------------------------
class LLMSpan:
    """Handle for one LLM call span. Guarded; never raises."""

    def __init__(
        self,
        span: Any,
        *,
        operation: str,
        provider: str,
        model_name: str,
        agent: str,
        structured: bool,
        capture_payloads: bool,
        base_attrs: dict[str, Any],
        secrets: list[str] | None = None,
    ) -> None:
        self._span = span
        self._secrets = list(secrets or [])
        self.operation = operation
        self.provider = provider
        self.model_name = model_name
        self.agent = agent
        self.structured = structured
        self.capture_payloads = capture_payloads
        self.base_attrs = dict(base_attrs)
        self.retries = 0
        self.fallback = False
        self._start = time.perf_counter()
        self._finished = False

    # -- mutators (guarded by caller context manager; also self-guard) --
    def set_usage(self, usage: Mapping[str, int | str]) -> None:
        attrs = {
            "gen_ai.usage.input_tokens": usage.get("input_tokens", UNKNOWN),
            "gen_ai.usage.output_tokens": usage.get("output_tokens", UNKNOWN),
            "gen_ai.usage.total_tokens": usage.get("total_tokens", UNKNOWN),
        }
        _set_attributes(self._span, attrs)
        self._usage = dict(usage)

    def set_result(self, message: Any) -> None:
        """Record token usage from a result message (no app output change).

        Completion capture is opt-in + scrubbed (`capture_payloads`).
        """
        self.set_usage(extract_token_usage(message))
        if self.capture_payloads:
            try:
                from app.llm.scrub import scrub_secrets

                content = getattr(message, "content", message)
                text = scrub_secrets(str(content), secrets=self._secrets)
                _set_attributes(self._span, {"gen_ai.completion": _scrub_text(text)})
            except Exception:  # noqa: BLE001 - instrumentation never breaks
                _safe_log("capture_completion")

    def set_fallback(self, value: bool = True) -> None:
        self.fallback = bool(value)
        _set_attributes(self._span, {"llm.fallback": self.fallback})

    def set_retry_count(self, count: int) -> None:
        self.retries = max(0, int(count))
        _set_attributes(self._span, {"llm.retries": self.retries})

    def set_status(self, status: str) -> None:
        _set_attributes(self._span, {"llm.status": status})

    def _finish(self, *, status: str, error_type: str | None) -> None:
        if self._finished:
            return
        self._finished = True
        duration = max(0.0, time.perf_counter() - self._start)
        usage = getattr(self, "_usage", None) or extract_token_usage(None)
        attrs = {
            "llm.status": status,
            "llm.retries": self.retries,
            "llm.fallback": self.fallback,
            "llm.duration_ms": round(duration * 1000.0, 3),
        }
        if error_type:
            attrs["error.type"] = error_type
        _set_attributes(self._span, attrs)
        # span close (guarded)
        _close_span(self._span)
        # metrics at span close (Task 8; guarded inside _emit + record_llm_call)
        inp = usage.get("input_tokens", UNKNOWN)
        out = usage.get("output_tokens", UNKNOWN)
        tot = usage.get("total_tokens", UNKNOWN)
        _safe(
            "emit",
            _emit,
            "llm_call",
            provider=self.provider,
            model=self.model_name,
            agent=self.agent,
            operation=self.operation,
            structured=self.structured,
            status=status,
            error_type=error_type,
            duration=duration,
            retries=self.retries,
            fallback=self.fallback,
            input_tokens=None if inp == UNKNOWN else inp,
            output_tokens=None if out == UNKNOWN else out,
            total_tokens=None if tot == UNKNOWN else tot,
        )


# ---------------------------------------------------------------------------
# trace_llm_call
# ---------------------------------------------------------------------------
def _null_llm_span(
    *, operation: str, provider: str, model_name: str, agent: str, structured: bool
) -> LLMSpan:
    """No-op LLMSpan for instrumentation-setup-failure fallback. Never emits."""
    return LLMSpan(
        None,
        operation=operation,
        provider=provider,
        model_name=model_name,
        agent=agent,
        structured=structured,
        capture_payloads=False,
        base_attrs={},
        secrets=[],
    )


@contextlib.asynccontextmanager
async def trace_llm_call(
    *,
    operation: str = "complete",
    provider: str | None = None,
    model: Any = None,
    model_name: str | None = None,
    agent: str | None = None,
    structured: bool = False,
    structured_method: str | None = None,
    schema: Any = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    message_count: int | None = None,
    run_id: str | None = None,
    fallback: bool | None = None,
    capture_payloads: bool | None = None,
    prompt_messages: Any = None,
    secrets: list[str] | None = None,
    **extra_attrs: Any,
) -> AsyncIterator[LLMSpan]:
    """Async CM: one span per LLM call. Guarded; `CancelledError` not swallowed.

    `gen_ai.*` + `llm.*` attrs. Payloads only when capture_payloads on
    (scrubbed). Never reads/logs any API key. `app.llm` outputs unchanged.
    """
    try:
        provider_name = provider or provider_of(model)
        model_id = model_name or model_name_of(model)
        agent_name = _agent_of(model, agent)
        is_fallback = (
            bool(fallback) if fallback is not None else _is_fallback_model(model)
        )
        capture = _capture_payloads_enabled(capture_payloads)

        base_attrs: dict[str, Any] = {
            ATTR_GEN_AI_SYSTEM: provider_name,
            ATTR_GEN_AI_MODEL: model_id,
            ATTR_LLM_AGENT: agent_name,
            ATTR_LLM_OPERATION: operation,
            ATTR_LLM_STRUCTURED: bool(structured),
            "gen_ai.operation.name": operation,
            "llm.structured_method": structured_method or UNKNOWN,
            "llm.schema": _schema_name(schema),
            "gen_ai.request.max_tokens": max_tokens
            if max_tokens is not None
            else UNKNOWN,
            "gen_ai.request.temperature": temperature
            if temperature is not None
            else UNKNOWN,
            "llm.message_count": message_count
            if message_count is not None
            else UNKNOWN,
            "llm.fallback": is_fallback,
            "run_id": run_id or UNKNOWN,
        }
        base_attrs.update({k: _scrub(v) for k, v in extra_attrs.items()})

        if capture and prompt_messages is not None:
            try:
                from app.llm.scrub import scrub_messages

                scrubbed = scrub_messages(prompt_messages, secrets=secrets or [])
                base_attrs["gen_ai.prompt"] = _scrub_text(json_dumps(scrubbed))
            except Exception:  # noqa: BLE001
                _safe_log("capture_prompt")

        span_name = f"llm.{operation}"
        span = _open_span(span_name, base_attrs)
        llm = LLMSpan(
            span,
            operation=operation,
            provider=provider_name,
            model_name=model_id,
            agent=agent_name,
            structured=bool(structured),
            capture_payloads=capture,
            base_attrs=base_attrs,
            secrets=secrets,
        )
        llm.fallback = is_fallback
    except Exception:  # noqa: BLE001 - instrumentation setup never breaks a call
        _safe_log("trace_llm_call_setup")
        yield _null_llm_span(
            operation=operation,
            provider=provider or UNKNOWN,
            model_name=model_name or UNKNOWN,
            agent=agent or UNKNOWN,
            structured=bool(structured),
        )
        return

    try:
        yield llm
    except asyncio.CancelledError:
        llm._finish(status="cancelled", error_type="CancelledError")
        raise
    except Exception as exc:
        llm._finish(status="error", error_type=type(exc).__name__)
        raise
    else:
        llm._finish(status="ok", error_type=None)


def json_dumps(obj: Any) -> str:
    import json

    try:
        return json.dumps(obj, default=str)
    except Exception:  # noqa: BLE001
        return str(obj)


# ---------------------------------------------------------------------------
# trace_retry_attempt
# ---------------------------------------------------------------------------
@contextlib.asynccontextmanager
async def trace_retry_attempt(
    attempt: int,
    *,
    operation: str = "complete",
    provider: str | None = None,
    model: Any = None,
    model_name: str | None = None,
    retryable: bool | None = None,
    run_id: str | None = None,
    **extra_attrs: Any,
) -> AsyncIterator[None]:
    """Async CM: one child span per retry attempt. Guarded; re-raises.

    `attempt` 0-based. `retryable` whether this attempt's error is retryable.
    `CancelledError` not swallowed; span always closed.
    """
    span = None
    try:
        provider_name = provider or provider_of(model)
        model_id = model_name or model_name_of(model)
        attrs: dict[str, Any] = {
            ATTR_GEN_AI_SYSTEM: provider_name,
            ATTR_GEN_AI_MODEL: model_id,
            ATTR_LLM_OPERATION: operation,
            "gen_ai.operation.name": operation,
            "llm.retry.attempt": int(attempt),
            "llm.retry.retryable": UNKNOWN if retryable is None else bool(retryable),
            "run_id": run_id or UNKNOWN,
        }
        attrs.update({k: _scrub(v) for k, v in extra_attrs.items()})
        span = _open_span("llm.retry.attempt", attrs)
    except Exception:  # noqa: BLE001 - instrumentation setup never breaks a call
        _safe_log("trace_retry_attempt_setup")
        span = None
    try:
        yield
    except asyncio.CancelledError:
        _set_attributes(
            span, {"llm.status": "cancelled", "error.type": "CancelledError"}
        )
        _close_span(span)
        raise
    except Exception as exc:
        _set_attributes(
            span,
            {
                "llm.status": "error",
                "error.type": type(exc).__name__,
                "llm.retry.retryable": True if retryable is None else bool(retryable),
            },
        )
        _close_span(span)
        raise
    else:
        _set_attributes(span, {"llm.status": "ok"})
        _close_span(span)


# ---------------------------------------------------------------------------
# LangChainLogfireCallbackHandler (opt-in LangChain-native spans)
# ---------------------------------------------------------------------------
class LangChainLogfireCallbackHandler(BaseCallbackHandler):
    """Opt-in `BaseCallbackHandler`: LangChain-native LLM spans.

    Manual `trace_llm_call` layer stays authoritative. Everything guarded;
    never raises; no secrets. Pass via `callbacks=[handler]`.
    """

    def __init__(self) -> None:
        self._spans: dict[Any, Any] = {}

    # BaseCallbackHandler protocol attributes (no-op defaults)
    raise_error: bool = False
    run_inline: bool = False

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs) -> None:
        self._start_span(run_id, "chat_model", serialized)

    def on_llm_start(self, serialized, prompts, *, run_id, **kwargs) -> None:
        self._start_span(run_id, "llm", serialized)

    def on_llm_new_token(self, token, *, run_id, **kwargs) -> None:
        return None

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        span = self._spans.pop(run_id, None)
        usage = UNKNOWN
        try:
            gens = getattr(response, "generations", None) or []
            if gens and gens[0]:
                msg = getattr(gens[0][0], "message", None)
                usage = extract_token_usage(msg)
        except Exception:  # noqa: BLE001
            usage = {
                "input_tokens": UNKNOWN,
                "output_tokens": UNKNOWN,
                "total_tokens": UNKNOWN,
            }
        _set_attributes(
            span,
            {
                "llm.status": "ok",
                "gen_ai.usage.input_tokens": usage.get("input_tokens", UNKNOWN),
                "gen_ai.usage.output_tokens": usage.get("output_tokens", UNKNOWN),
                "gen_ai.usage.total_tokens": usage.get("total_tokens", UNKNOWN),
            },
        )
        _close_span(span)

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        span = self._spans.pop(run_id, None)
        _set_attributes(
            span, {"llm.status": "error", "error.type": type(error).__name__}
        )
        _close_span(span)

    def on_retry(self, retry_state, *, run_id, **kwargs) -> None:
        return None

    def _start_span(self, run_id, kind: str, serialized) -> None:
        model_name = UNKNOWN
        provider = kind
        try:
            if isinstance(serialized, Mapping):
                provider = (
                    str(serialized.get("id", [kind])[-1])
                    if serialized.get("id")
                    else kind
                )
                model_name = str(
                    (serialized.get("kwargs") or {}).get("model")
                    or (serialized.get("kwargs") or {}).get("model_name")
                    or serialized.get("name")
                    or UNKNOWN
                )
        except Exception:  # noqa: BLE001
            provider = kind
        span = _open_span(
            "llm.langchain",
            {
                ATTR_GEN_AI_SYSTEM: provider,
                ATTR_GEN_AI_MODEL: model_name,
                "llm.kind": kind,
            },
        )
        self._spans[run_id] = span


@contextlib.contextmanager
def trace_llm_call_sync(
    *,
    operation: str = "complete_sync",
    provider: str | None = None,
    model: Any = None,
    model_name: str | None = None,
    agent: str | None = None,
    structured: bool = False,
    structured_method: str | None = None,
    schema: Any = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    message_count: int | None = None,
    run_id: str | None = None,
    fallback: bool | None = None,
    capture_payloads: bool | None = None,
    prompt_messages: Any = None,
    secrets: list[str] | None = None,
    **extra_attrs: Any,
):
    """Sync CM variant of `trace_llm_call` (for `complete_sync`). Guarded."""
    try:
        provider_name = provider or provider_of(model)
        model_id = model_name or model_name_of(model)
        agent_name = _agent_of(model, agent)
        is_fallback = (
            bool(fallback) if fallback is not None else _is_fallback_model(model)
        )
        capture = _capture_payloads_enabled(capture_payloads)

        base_attrs: dict[str, Any] = {
            ATTR_GEN_AI_SYSTEM: provider_name,
            ATTR_GEN_AI_MODEL: model_id,
            ATTR_LLM_AGENT: agent_name,
            ATTR_LLM_OPERATION: operation,
            ATTR_LLM_STRUCTURED: bool(structured),
            "gen_ai.operation.name": operation,
            "llm.structured_method": structured_method or UNKNOWN,
            "llm.schema": _schema_name(schema),
            "gen_ai.request.max_tokens": max_tokens
            if max_tokens is not None
            else UNKNOWN,
            "gen_ai.request.temperature": temperature
            if temperature is not None
            else UNKNOWN,
            "llm.message_count": message_count
            if message_count is not None
            else UNKNOWN,
            "llm.fallback": is_fallback,
            "run_id": run_id or UNKNOWN,
        }
        base_attrs.update({k: _scrub(v) for k, v in extra_attrs.items()})
        if capture and prompt_messages is not None:
            try:
                from app.llm.scrub import scrub_messages

                scrubbed = scrub_messages(prompt_messages, secrets=secrets or [])
                base_attrs["gen_ai.prompt"] = _scrub_text(json_dumps(scrubbed))
            except Exception:  # noqa: BLE001
                _safe_log("capture_prompt")

        span = _open_span(f"llm.{operation}", base_attrs)
        llm = LLMSpan(
            span,
            operation=operation,
            provider=provider_name,
            model_name=model_id,
            agent=agent_name,
            structured=bool(structured),
            capture_payloads=capture,
            base_attrs=base_attrs,
            secrets=secrets,
        )
        llm.fallback = is_fallback
    except Exception:  # noqa: BLE001 - instrumentation setup never breaks a call
        _safe_log("trace_llm_call_sync_setup")
        yield _null_llm_span(
            operation=operation,
            provider=provider or UNKNOWN,
            model_name=model_name or UNKNOWN,
            agent=agent or UNKNOWN,
            structured=bool(structured),
        )
        return
    try:
        yield llm
    except Exception as exc:
        llm._finish(status="error", error_type=type(exc).__name__)
        raise
    else:
        llm._finish(status="ok", error_type=None)
