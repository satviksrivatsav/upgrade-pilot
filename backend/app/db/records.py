"""Read models returned by the run store (never the ORM rows themselves)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts import Direction, RunStatus


class RunRecord(BaseModel):
    """One persisted upgrade run. ``status=None`` means still in flight."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    repo_path: str
    dep: str
    from_version: str
    to_version: str
    direction: Direction
    status: RunStatus | None = None
    error: str | None = None
    original_tests_hash: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


class RunEvent(BaseModel):
    """An ordered, append-only event; ``id`` doubles as the SSE cursor."""

    model_config = ConfigDict(extra="forbid")

    id: int
    run_id: str
    kind: str
    payload: Any = None
    created_at: str = ""


class Approval(BaseModel):
    """A persisted human decision. No timeout or expiry exists in v1."""

    model_config = ConfigDict(extra="allow")

    gate: str
    decision: str
    user: str = "local"
    timestamp: str = ""
    notes: str = ""
    id: int | None = None
    run_id: str = ""
