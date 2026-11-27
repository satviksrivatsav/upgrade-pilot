"""Run-level contracts: toggles, status and the strict Pydantic run state."""

from typing import Any

from pydantic import Field

from app.contracts.base import StrictModel
from app.contracts.changes import AppliedChange
from app.contracts.checks import VerificationOutput
from app.contracts.enums import CheckKind, Direction, RunStatus
from app.contracts.evidence import Evidence
from app.contracts.impact import ImpactAnalystOutput
from app.contracts.research import ReleaseResearchOutput
from app.contracts.usages import RepoAnalystOutput
from app.contracts.warnings import WarningLabel


class CheckToggles(StrictModel):
    """Conditional check toggles: run only checks detected in the project."""

    pytest: bool = True
    typecheck: bool = True
    static: bool = True
    lint: bool = True
    format: bool = True
    add_tests: bool = False
    c_strict: bool = False
    available_checks: list[CheckKind] = Field(default_factory=list)


class RunState(StrictModel):
    """Typed Pydantic state shared by pipeline nodes; unknown fields are rejected.

    All fields have safe defaults so a run can start empty. In-flight progress is
    tracked with ``current_node`` (and a still-unset ``status``), not by adding
    non-canonical values to :class:`RunStatus`.
    """

    run_id: str = ""
    repo_path: str = ""
    dep: str = ""
    from_version: str = ""
    to_version: str = ""
    direction: Direction = Direction.SAME
    status: RunStatus | None = None
    toggles: CheckToggles = Field(default_factory=CheckToggles)
    baseline: dict[str, Any] = Field(default_factory=dict)
    research: ReleaseResearchOutput | None = None
    repo_analysis: RepoAnalystOutput | None = None
    impact: ImpactAnalystOutput | None = None
    applied_changes: list[AppliedChange] = Field(default_factory=list)
    verification: VerificationOutput | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    warnings: list[WarningLabel] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    retries: dict[str, int] = Field(default_factory=dict)
    attempts: int = 0
    decision: str | None = None
    current_node: str | None = None
    error: str | None = None
    patch_path: str | None = None
    original_tests_hash: str = ""
