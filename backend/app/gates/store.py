"""request_gate + persisted approve/reject (app.db.RunStore.record_approval).

No timeout. `approve`/`reject` work without a store; when a store is given the
`Approval` is persisted verbatim and no secret is recorded.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.gates.decisions import (
    PRE_EXISTING_GATE,
    pre_existing_payload,
)
from app.gates.models import Approval, GateRequest

GATE1 = "gate1"
GATE2 = "gate2"
GATES = frozenset({GATE1, GATE2})
REQUESTABLE = frozenset({GATE1, GATE2, PRE_EXISTING_GATE})

PROCEED = "proceed"
ABORT = "abort"
APPROVE = "approve"
REJECT = "reject"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _run_id_of(run: Any) -> str:
    if run is None:
        return ""
    if isinstance(run, str):
        return run
    for attr in ("run_id", "id"):
        v = getattr(run, attr, None)
        if v:
            return str(v)
    if isinstance(run, dict):
        return str(run.get("run_id") or run.get("id") or "")
    return str(run)


def request_gate(run: Any, gate: str, payload: Any) -> GateRequest:
    """Raise a gate request. Validate gate; build interrupt payload.

    ``gate`` ∈ {``gate1``, ``gate2``} (two gates only) or ``pre_existing``
    (separate modal; not a third gate; no per-retry). No timeout. The returned
    `GateRequest` is what the graph `interrupt`s with / persists. Unknown gates
    rejected.
    """
    name = (gate or "").strip()
    if name not in REQUESTABLE:
        raise ValueError(
            f"unknown gate {gate!r}; requestable: {sorted(REQUESTABLE)} "
            "(two gates only + separate pre-existing modal; no per-retry)"
        )
    run_id = _run_id_of(run)
    if isinstance(payload, dict):
        body: dict[str, Any] = dict(payload)
    else:
        body = {"value": payload}
    # pre-existing modal always carries the failure list + options
    if name == PRE_EXISTING_GATE:
        merged = pre_existing_payload(
            body.get("pre_existing", body.get("failures", [])),
            message=body.get("message"),
        )
        merged.update({k: v for k, v in body.items() if k not in merged})
        body = merged
    body.setdefault("gate", name)
    kind = body.get("kind", "")
    # Task 6 / spec §14: gate.requested metric (low-cardinality; guarded; no
    # run_id attribute; no behaviour change).
    from app.observability.metrics import record_gate_requested

    record_gate_requested(gate=name, kind=str(kind or name))
    return GateRequest(run_id=run_id, gate=name, payload=body, kind=str(kind))


async def record_approval(
    store: Any, run_id: str, approval: Approval | dict[str, Any]
) -> Approval:
    """Persist an `Approval` via `store.record_approval`. No timeout."""
    if isinstance(approval, Approval):
        model = approval
    else:
        model = Approval.model_validate(approval)
    if not model.timestamp:
        model = model.model_copy(update={"timestamp": _now()})
    rec = getattr(store, "record_approval", None) if store is not None else None
    if rec is not None and run_id:
        data = model.model_dump(mode="json")
        await rec(run_id, data)
    return model


def _emit_resumed(model: Approval) -> None:
    """Task 6: `gate.resumed` + `pre_existing` exactly-once; guarded `_safe`."""
    from app.observability.metrics import record_gate_resumed, record_pre_existing

    record_gate_resumed(gate=model.gate, decision=model.decision, kind="gate")
    if model.gate == PRE_EXISTING_GATE:
        record_pre_existing(decision=model.decision, kind="pre_existing")


async def approve(
    run: Any,
    gate: str,
    *,
    store: Any = None,
    user: str = "local",
    notes: str = "",
    timestamp: str | None = None,
) -> Approval:
    """Approve a gate; persist `Approval(decision=...)`. No timeout.

    `decision` is `approve` for gate1/gate2, `proceed` for pre-existing.
    """
    name = (gate or "").strip()
    if name not in REQUESTABLE:
        raise ValueError(f"unknown gate {gate!r}; two gates only + pre-existing")
    decision = PROCEED if name == PRE_EXISTING_GATE else APPROVE
    approval = Approval(
        gate=name,
        decision=decision,
        user=user or "local",
        timestamp=timestamp or _now(),
        notes=notes or "",
    )
    result = await record_approval(store, _run_id_of(run), approval)
    _emit_resumed(result)
    return result


async def reject(
    run: Any,
    gate: str,
    *,
    store: Any = None,
    user: str = "local",
    notes: str = "",
    timestamp: str | None = None,
) -> Approval:
    """Reject a gate; persist `Approval`. reject->cancelled. No timeout.

    `decision` is `reject` for gate1/gate2, `abort` for pre-existing.
    """
    name = (gate or "").strip()
    if name not in REQUESTABLE:
        raise ValueError(f"unknown gate {gate!r}; two gates only + pre-existing")
    decision = ABORT if name == PRE_EXISTING_GATE else REJECT
    approval = Approval(
        gate=name,
        decision=decision,
        user=user or "local",
        timestamp=timestamp or _now(),
        notes=notes or "",
    )
    result = await record_approval(store, _run_id_of(run), approval)
    _emit_resumed(result)
    return result


__all__ = ["approve", "record_approval", "reject", "request_gate"]
