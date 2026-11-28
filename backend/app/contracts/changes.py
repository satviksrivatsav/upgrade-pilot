"""Migration Engineer output."""

from pydantic import Field

from app.contracts.base import StrictModel
from app.contracts.sources import Citation
from app.contracts.warnings import WarningLabel


class AppliedChange(StrictModel):
    """One source edit, tied to the breaking change and citation that justify it."""

    file: str
    before: str
    after: str
    why: str
    breaking_change_id: str
    citation: Citation


class MigrationEngineerOutput(StrictModel):
    """Edits, per-attempt commits, added tests and free-form notes."""

    applied_changes: list[AppliedChange]
    commits: list[str]
    tests_added: list[str]
    notes: str
    warnings: list[WarningLabel] = Field(default_factory=list)
