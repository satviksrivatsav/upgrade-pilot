"""Failure classification for the Verification Engineer (Task 13).

Only ``migration_caused`` blocks and consumes retry budget; ``pre_existing``
(baseline), ``flaky`` (re-run once passes) and ``unrelated`` are not counted.
"""

from __future__ import annotations

from app.contracts import CheckKind, FailureClass


def classify_failure(
    kind: CheckKind,
    *,
    baseline_failed: set[CheckKind],
    rerun_passed: bool,
    unrelated: bool = False,
) -> FailureClass:
    """Classify one failed check.

    Order matters:
    1. ``unrelated`` (e.g. originals-modified hard check) -> UNRELATED
    2. kind failed on the clean baseline -> PRE_EXISTING
    3. re-run once passes -> FLAKY
    4. otherwise a regression vs baseline -> MIGRATION_CAUSED
    """
    if unrelated:
        return FailureClass.UNRELATED
    if kind in baseline_failed:
        return FailureClass.PRE_EXISTING
    if rerun_passed:
        return FailureClass.FLAKY
    return FailureClass.MIGRATION_CAUSED
