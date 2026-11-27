"""Impact Analyst output."""

from pydantic import Field

from app.contracts.base import StrictModel
from app.contracts.enums import Confidence, Severity
from app.contracts.usages import Usage
from app.contracts.warnings import WarningLabel


class ImpactEntry(StrictModel):
    """Maps one breaking_change id to the usages it affects and a proposed fix."""

    breaking_change: str
    usages: list[Usage]
    proposed_fix: str


class ImpactAnalystOutput(StrictModel):
    """Impact map plus an explicit sufficiency decision; gaps are never hidden."""

    impact_map: list[ImpactEntry]
    severity: Severity
    confidence: Confidence
    sufficient: bool
    gaps: list[str]
    warnings: list[WarningLabel] = Field(default_factory=list)
