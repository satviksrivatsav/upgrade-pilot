"""Internal migration-plan models (not part of the locked contracts).

The plan is produced by the migration planner and consumed by
:func:`app.migration.apply`. Only the *output* vocabulary
(``MigrationEngineerOutput`` / ``AppliedChange``) is contract-pinned.
"""

from __future__ import annotations

from pydantic import Field

from app.contracts import Citation, StrictModel


class PlannedChange(StrictModel):
    """One exact-substring edit the engineer must apply to an existing file."""

    file: str
    before: str
    after: str
    why: str
    breaking_change_id: str
    citation: Citation


class NewTestFile(StrictModel):
    """A brand-new test file the engineer may add when add-tests is enabled."""

    path: str
    content: str


class MigrationPlan(StrictModel):
    """The planner's concrete instruction set for one ``apply()`` attempt."""

    changes: list[PlannedChange] = Field(default_factory=list)
    tests_to_add: list[NewTestFile] = Field(default_factory=list)
    add_tests: bool = False
