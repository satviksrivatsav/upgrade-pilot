"""Structured warning labels attached to agent outputs."""

from app.contracts.base import StrictModel


class WarningLabel(StrictModel):
    """A flagged condition that must surface to the user, never be swallowed."""

    kind: str
    message: str
    details: dict[str, object]
