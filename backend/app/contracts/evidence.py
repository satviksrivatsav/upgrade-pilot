"""Per-change evidence written to evidence.json and the migration report."""

from app.contracts.base import StrictModel
from app.contracts.enums import Confidence
from app.contracts.sources import Citation
from app.contracts.usages import Usage


class Evidence(StrictModel):
    """Traceability record for a single applied change."""

    breaking_change: str
    citation: Citation
    usage: Usage
    confidence: Confidence
    before_after: str
    why_safe: str
    tests_added: list[str]
    verification_result: str
