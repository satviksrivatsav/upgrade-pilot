"""Citations and breaking changes returned by release research."""

from app.contracts.base import StrictModel


class Citation(StrictModel):
    """A traceable source for a claim; accessed_at is an ISO-8601 timestamp."""

    url_or_path: str
    kind: str
    version: str
    snippet: str
    accessed_at: str


class BreakingChange(StrictModel):
    """One documented breaking change and the citation supporting it."""

    id: str
    summary: str
    affected_versions: list[str]
    source: str
    citation: Citation
    kind: str
