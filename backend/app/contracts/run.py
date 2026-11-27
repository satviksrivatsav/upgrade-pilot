"""Run-level contracts: toggles, status and the LangGraph state superset."""

from __future__ import annotations

from typing import Any, TypedDict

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


class RunState(TypedDict, total=False):
    """Minimal-but-complete LangGraph state shared by all pipeline nodes."""

    run_id: str
    repo_path: str
    dep: str
    from_version: str
    to_version: str
    direction: Direction
    status: RunStatus
    toggles: CheckToggles
    baseline: dict[str, Any]
    research: ReleaseResearchOutput | None
    repo_analysis: RepoAnalystOutput | None
    impact: ImpactAnalystOutput | None
    applied_changes: list[AppliedChange]
    verification: VerificationOutput | None
    evidence: list[Evidence]
    warnings: list[WarningLabel]
    gaps: list[str]
    retries: dict[str, int]
    attempts: int
    decision: str | None
    current_node: str | None
    error: str | None
    patch_path: str | None
    original_tests_hash: str
