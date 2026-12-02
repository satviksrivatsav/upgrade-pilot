"""app.gates — Task 18: gate mechanics + persisted approvals + pre-existing modal.

Two human-approval gates only: **gate1** (pre-migration) + **gate2**
(post-patch, after verification passes); no per-retry gate. A **separate**
pre-existing-failures modal (`pre_existing`, not a "gate"); abort->cancelled /
proceed->continue. **No timeout**; reject->cancelled; **checkpoint resume**
(LangGraph checkpointer + `Command(resume=...)`); persisted via
`app.db.RunStore.record_approval`.

`Approval{gate, decision, user, timestamp, notes}`. `request_gate(run, gate,
payload)`. `approve` / `reject`. Safe-default decision normalization
(unknown/empty/missing/garbage -> reject; pre-existing -> abort; never silently
approve/proceed). Vendor-free.
"""

from __future__ import annotations

from app.gates.decisions import (
    gate_outcome,
    normalize_decision,
    normalize_pre_existing,
    pre_existing_payload,
)
from app.gates.models import Approval, GateRequest
from app.gates.store import (
    approve,
    record_approval,
    reject,
    request_gate,
)

# --- gate names --------------------------------------------------------------
GATE1 = "gate1"
GATE2 = "gate2"
PRE_EXISTING = "pre_existing"
PRE_EXISTING_GATE = PRE_EXISTING  # separate modal; not a "gate"

# Two human-approval gates only. Pre-existing modal is separate. No per-retry.
GATES = frozenset({GATE1, GATE2})
PRE_EXISTING_MODAL = PRE_EXISTING
ALL_REQUESTABLE = frozenset({GATE1, GATE2, PRE_EXISTING})

# Decisions
APPROVE = "approve"
REJECT = "reject"
PROCEED = "proceed"
ABORT = "abort"
CANCELLED = "cancelled"

# No timeout / no expiry in v1.
NO_TIMEOUT = True

__all__ = [
    "ABORT",
    "ALL_REQUESTABLE",
    "APPROVE",
    "CANCELLED",
    "GATE1",
    "GATE2",
    "GATES",
    "NO_TIMEOUT",
    "PRE_EXISTING",
    "PRE_EXISTING_GATE",
    "PRE_EXISTING_MODAL",
    "PROCEED",
    "REJECT",
    "Approval",
    "GateRequest",
    "approve",
    "gate_outcome",
    "normalize_decision",
    "normalize_pre_existing",
    "pre_existing_payload",
    "record_approval",
    "reject",
    "request_gate",
]
