"""Decision normalization. **Safe defaults**; never silently approve/proceed.

Moved out of `app.graph.nodes`; `app.graph` re-exports thin wrappers
(`_norm_decision` / `_norm_pre_existing`). reject->cancelled; pre-existing
abort->cancelled / proceed->continue.
"""

from __future__ import annotations

from typing import Any

GATE1 = "gate1"
GATE2 = "gate2"
PRE_EXISTING_GATE = "pre_existing"

_APPROVE_TOKENS = frozenset(
    {"approve", "approved", "accept", "accepted", "yes", "true", "1", "ok"}
)
_REJECT_PREFIXES = ("reject", "cancel", "deny", "no", "false", "abort")

_PROCEED_TOKENS = frozenset(
    {
        "proceed",
        "proceed-with-warnings",
        "proceed_with_pre_existing",
        "continue",
        "accept",
        "yes",
        "true",
        "1",
        "ok",
    }
)
_PRE_EXISTING_ABORT = ("abort", "cancel", "cancelled", "reject", "deny", "no", "false")


def _truthy(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in (
            "1",
            "true",
            "yes",
            "approve",
            "approved",
            "proceed",
            "ok",
        )
    return bool(v)


def _is_reject(val: str) -> bool:
    return any(val.startswith(p) for p in _REJECT_PREFIXES) or val in {
        "rejected",
        "denied",
    }


def normalize_decision(resume: Any, *, kind: str | None = None) -> str:
    """Normalize a gate resume value. **Safe default = reject**.

    Requires an explicit approval token; unknown/empty/missing/garbage ->
    reject. ``approve: false`` (or ``approved: false``) always -> reject, even
    if ``decision`` says approve. Reject tokens match ``reject*``/``cancel*``/
    etc. For the pre-existing modal use :func:`normalize_pre_existing`.
    """
    if kind == PRE_EXISTING_GATE:
        return normalize_pre_existing(resume)[0]
    if isinstance(resume, bool):
        return "approve" if resume else "reject"
    if isinstance(resume, dict):
        for key in ("approve", "approved", "accept", "accepted"):
            if key in resume and not _truthy(resume.get(key)):
                return "reject"
        for rk in ("reject", "rejected", "cancel", "cancelled", "abort", "deny"):
            if rk in resume and _truthy(resume.get(rk)):
                return "reject"
        if resume.get("decision") is not None:
            raw = resume.get("decision")
        elif resume.get("action") is not None:
            raw = resume.get("action")
        elif resume.get("answer") is not None:
            raw = resume.get("answer")
        elif "approve" in resume:
            raw = "approve" if _truthy(resume.get("approve")) else "reject"
        elif "approved" in resume:
            raw = "approve" if _truthy(resume.get("approved")) else "reject"
        else:
            raw = ""
    else:
        raw = resume
    val = str(raw).strip().lower() if raw is not None else ""
    if val in _APPROVE_TOKENS:
        return "approve"
    if _is_reject(val):
        return "reject"
    return "reject"  # safe default; never silently approve


def normalize_pre_existing(resume: Any) -> tuple[str, bool]:
    """Pre-existing modal. **Safe default = abort**; requires explicit `proceed`.

    Returns ``(decision, attest)``; ``attest`` recorded, doesn't change
    proceed/abort. Unknown/empty/missing/garbage -> abort.
    """
    attest = False
    if isinstance(resume, bool):
        return ("proceed" if resume else "abort"), False
    if isinstance(resume, dict):
        attest = bool(resume.get("attest") or resume.get("attested"))
        if resume.get("proceed") is not None:
            return ("proceed" if _truthy(resume.get("proceed")) else "abort"), attest
        if resume.get("decision") is not None:
            raw = str(resume.get("decision")).strip().lower()
        elif resume.get("action") is not None:
            raw = str(resume.get("action")).strip().lower()
        elif resume.get("answer") is not None:
            raw = str(resume.get("answer")).strip().lower()
        else:
            raw = ""
    else:
        raw = str(resume).strip().lower() if resume is not None else ""
    if raw in _PROCEED_TOKENS:
        return "proceed", attest
    if raw in _PRE_EXISTING_ABORT or raw.startswith(("cancel", "abort", "reject")):
        return "abort", attest
    return "abort", attest  # safe default; never silently proceed


def gate_outcome(decision: str) -> str:
    """Map a normalized decision to a routing outcome.

    reject->cancelled; pre-existing abort->cancelled; approve->approve;
    pre-existing proceed->continue. (reject==abort==cancelled; safe.)
    """
    d = (decision or "").strip().lower()
    if d in {"reject", "rejected", "abort", "cancel", "cancelled", "deny", "no"}:
        return "cancelled"
    if d == "proceed":
        return "continue"
    if d == "approve":
        return "approve"
    return "cancelled"  # safe default; never silently approve


def pre_existing_payload(
    pre_existing: Any, *, message: str | None = None
) -> dict[str, Any]:
    """Pre-existing-failures modal payload. **List** of failures; abort/proceed."""
    failures = list(pre_existing or [])
    return {
        "gate": PRE_EXISTING_GATE,
        "kind": "pre-existing-failures",
        "pre_existing": failures,
        "count": len(failures),
        "message": message
        or (
            "pre-existing failures on clean baseline; "
            "abort->cancelled / proceed->continue"
        ),
        "options": ["abort", "proceed"],
        "persistent_warning": True,
    }


__all__ = [
    "gate_outcome",
    "normalize_decision",
    "normalize_pre_existing",
    "pre_existing_payload",
]
