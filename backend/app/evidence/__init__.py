"""Evidence (Task 15): per-change evidence + status + originals proof + warnings."""

from app.evidence.evidence import (
    VERIFICATION_FAILED,
    VERIFICATION_NEEDS_MANUAL_REVIEW,
    VERIFICATION_PASSED,
    build_evidence,
    determine_status,
    originals_proof,
    persistent_warning,
    warning_label,
)

__all__ = [
    "VERIFICATION_FAILED",
    "VERIFICATION_NEEDS_MANUAL_REVIEW",
    "VERIFICATION_PASSED",
    "build_evidence",
    "determine_status",
    "originals_proof",
    "persistent_warning",
    "warning_label",
]
