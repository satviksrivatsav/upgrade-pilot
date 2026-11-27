"""Release Researcher output."""

from pydantic import Field

from app.contracts.base import StrictModel
from app.contracts.enums import Direction
from app.contracts.sources import BreakingChange, Citation
from app.contracts.warnings import WarningLabel


class ReleaseResearchOutput(StrictModel):
    """Documented and mechanical findings for the requested version change."""

    dep: str
    from_version: str
    to_version: str
    direction: Direction
    breaking_changes: list[BreakingChange]
    citations: list[Citation]
    api_diff: dict[str, object]
    gaps: list[str]
    warnings: list[WarningLabel] = Field(default_factory=list)
