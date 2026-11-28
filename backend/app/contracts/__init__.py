"""Flat public vocabulary shared by every Upgrade Pilot agent and API."""

from app.contracts.base import StrictModel
from app.contracts.changes import AppliedChange, MigrationEngineerOutput
from app.contracts.checks import CheckResult, FailureAnalysis, VerificationOutput
from app.contracts.enums import (
    AVAILABLE_CHECKS,
    CheckKind,
    Confidence,
    Direction,
    FailureClass,
    RunStatus,
    Severity,
    UsageKind,
)
from app.contracts.evidence import Evidence
from app.contracts.impact import ImpactAnalystOutput, ImpactEntry
from app.contracts.research import ReleaseResearchOutput
from app.contracts.run import CheckToggles, RunState
from app.contracts.sources import BreakingChange, Citation
from app.contracts.usages import DynamicUsage, RepoAnalystOutput, Usage
from app.contracts.warnings import WarningLabel

available_checks = AVAILABLE_CHECKS

__all__ = [
    "AVAILABLE_CHECKS",
    "AppliedChange",
    "BreakingChange",
    "CheckKind",
    "CheckResult",
    "CheckToggles",
    "Citation",
    "Confidence",
    "Direction",
    "DynamicUsage",
    "Evidence",
    "FailureAnalysis",
    "FailureClass",
    "ImpactAnalystOutput",
    "ImpactEntry",
    "MigrationEngineerOutput",
    "ReleaseResearchOutput",
    "RepoAnalystOutput",
    "RunState",
    "RunStatus",
    "Severity",
    "StrictModel",
    "Usage",
    "UsageKind",
    "VerificationOutput",
    "WarningLabel",
    "available_checks",
]
