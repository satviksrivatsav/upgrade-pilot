"""Gate models: `Approval` + `GateRequest`. Locked contracts untouched."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Approval(BaseModel):
    """A persisted human gate decision. **No timeout or expiry exists in v1.**

    ``gate``: ``gate1`` | ``gate2`` | ``pre_existing``.
    ``decision``: ``approve`` | ``reject`` (gates) | ``proceed`` | ``abort``
    (pre-existing modal). ``user`` defaults to ``local``. ``timestamp`` ISO-8601;
    ``notes`` free text. Persisted verbatim by ``RunStore.record_approval``.
    """

    model_config = ConfigDict(extra="forbid")

    gate: str
    decision: str
    user: str = "local"
    timestamp: str = ""
    notes: str = ""


class GateRequest(BaseModel):
    """A gate request raised by ``request_gate``; interrupt payload + metadata."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    gate: str
    payload: dict[str, Any] = Field(default_factory=dict)
    kind: str = ""


__all__ = ["Approval", "GateRequest"]
