"""Verification Engineer output."""

from pydantic import Field

from app.contracts.base import StrictModel
from app.contracts.enums import CheckKind, FailureClass
from app.contracts.warnings import WarningLabel


class CheckResult(StrictModel):
    """Outcome of one configured check, including skipped checks."""

    kind: CheckKind
    tool: str
    passed: bool
    skipped: bool
    output: str
    duration: float


class FailureAnalysis(StrictModel):
    """Root cause and classification for one failing check."""

    check: CheckKind
    location: str
    root_cause: str
    classification: FailureClass
    suggested_fix: str


class VerificationOutput(StrictModel):
    """Per-check results, failure triage, baseline comparison and attempt count."""

    per_check_results: list[CheckResult]
    passed: bool
    failure_analysis: list[FailureAnalysis]
    regressions_vs_baseline: list[str]
    pre_existing: list[FailureAnalysis]
    attempts: int
    original_tests_hash: str = ""
    warnings: list[WarningLabel] = Field(default_factory=list)
