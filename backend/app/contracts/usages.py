"""Repository usage findings from the Repository Analyst."""

from pydantic import Field

from app.contracts.base import StrictModel
from app.contracts.enums import CheckKind, Confidence, UsageKind
from app.contracts.warnings import WarningLabel


class Usage(StrictModel):
    """A statically located use of the dependency symbol under migration."""

    file: str
    line: int
    symbol: str
    kind: UsageKind
    confidence: Confidence
    unresolved: bool
    snippet: str


class DynamicUsage(StrictModel):
    """A dynamically resolved use that cannot be pinned statically."""

    file: str
    line: int
    expression: str
    reason: str
    confidence: Confidence
    unresolved: bool
    snippet: str


class RepoAnalystOutput(StrictModel):
    """All usages found in the local repository, including flagged gaps."""

    usages: list[Usage]
    reexports: list[Usage]
    dynamic_usages: list[DynamicUsage]
    project_layout: dict[str, object]
    checks_present: list[CheckKind]
    original_tests_hash: str = ""
    warnings: list[WarningLabel] = Field(default_factory=list)
