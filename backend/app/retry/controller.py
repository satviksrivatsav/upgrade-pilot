"""RetryController: per-stage N=2 retry, only migration-caused consumes budget.

Keep best-verified attempt; analyze -> feedback -> migration; exhausted ->
needs-manual-review (never success); human extend_budget / retrigger. No
silent anything. Works with injected attempt_fn; concrete wiring uses
app.migration.apply + app.verification.verify + app.gitwork snapshot/commit.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from app.contracts import (
    AppliedChange,
    FailureClass,
    RunStatus,
    VerificationOutput,
)

# Per verification stage; configurable. Only migration-caused consumes budget.
DEFAULT_N = 2

AttemptFn = Callable[[str | None], "RetryAttempt"]


@dataclass
class RetryAttempt:
    """One verification attempt; retained (per-attempt commits kept)."""

    attempt: int
    verification: VerificationOutput
    applied_changes: list[AppliedChange] = field(default_factory=list)
    commits: list[str] = field(default_factory=list)
    feedback: str | None = None
    snapshot: object | None = None  # app.gitwork.Snapshot taken before the attempt


@dataclass
class RetryResult:
    """Outcome of a retry loop."""

    status: RunStatus
    best: RetryAttempt | None
    attempts_log: list[RetryAttempt]
    attempts_used: int  # only migration-caused consumed
    recommended_manual_fixes: list[str]
    retry_budget: int

    @property
    def attempts(self) -> list[RetryAttempt]:
        return self.attempts_log


def migration_caused_count(v: VerificationOutput) -> int:
    """Only migration_caused counts; pre_existing/flaky/unrelated do not."""
    return sum(
        1
        for f in v.failure_analysis
        if f.classification == FailureClass.MIGRATION_CAUSED
    )


def build_feedback(v: VerificationOutput) -> str:
    """Analyze -> feedback: compact retry feedback from VerificationOutput."""
    lines: list[str] = []
    if v.regressions_vs_baseline:
        lines.append(
            "migration-caused regressions vs baseline: "
            + ", ".join(v.regressions_vs_baseline)
        )
    for f in v.failure_analysis:
        if f.classification == FailureClass.MIGRATION_CAUSED:
            line = f"[{f.check.value}] {f.root_cause}"
            if f.suggested_fix:
                line += f" -> suggested_fix: {f.suggested_fix}"
            lines.append(line)
    return "\n".join(lines) if lines else "no migration-caused feedback"


def score(attempt: RetryAttempt) -> int:
    """Higher = better-verified. Passed wins; fewer migration-caused/regressions wins."""
    v = attempt.verification
    s = 0
    if v.passed:
        s += 1000
    s -= migration_caused_count(v) * 10
    s -= len(v.regressions_vs_baseline) * 5
    s -= (
        len(
            [
                f
                for f in v.failure_analysis
                if f.classification != FailureClass.PRE_EXISTING
            ]
        )
        * 1
    )
    s += attempt.attempt * 0  # stable; not preferring later attempts
    return s


class RetryController:
    """Per-stage retry controller; N=2 default; only migration-caused consumes budget."""

    def __init__(self, n: int = DEFAULT_N) -> None:
        if n < 0:
            raise ValueError("retry budget n must be >= 0")
        self.n = n

    def extend_budget(self, extra: int) -> None:
        """Human extends retry budget (no silent cap removal)."""
        if extra < 0:
            raise ValueError("extra budget must be >= 0")
        self.n += extra

    def run(
        self,
        attempt_fn: AttemptFn,
        initial_feedback: str | None = None,
        *,
        worktree: object | None = None,
        snapshot_fn: Callable[[object], object] | None = None,
    ) -> RetryResult:
        """Run attempts; snapshot before each attempt when ``worktree`` given.

        Concrete wiring passes ``app.migration.apply`` + ``app.verification.verify``
        + ``app.gitwork.snapshot``; per-attempt commits are retained on each
        RetryAttempt; keep best-verified; ``app.gitwork.restore`` can reset.
        """
        if worktree is not None and snapshot_fn is None:
            from app.gitwork import snapshot as snapshot_fn

        attempts_log: list[RetryAttempt] = []
        attempts_used = 0
        best: RetryAttempt | None = None
        feedback = initial_feedback

        while True:
            snap = (
                snapshot_fn(worktree)
                if (worktree is not None and snapshot_fn is not None)
                else None
            )
            attempt = attempt_fn(feedback)
            attempt.feedback = feedback
            if attempt.snapshot is None:
                attempt.snapshot = snap
            attempts_log.append(attempt)
            # Task 6 / spec §14: retry.attempt metric (low-cardinality; guarded;
            # no run_id / raw text; no behaviour change).
            from app.observability.metrics import record_retry_attempt

            _mc = migration_caused_count(attempt.verification)
            record_retry_attempt(
                kind="verification",
                classification=(
                    "passed"
                    if attempt.verification.passed
                    else ("migration_caused" if _mc else "not_retryable")
                ),
                status="passed" if attempt.verification.passed else "failed",
            )
            if best is None or score(attempt) > score(best):
                best = attempt

            if attempt.verification.passed:
                break

            mc = migration_caused_count(attempt.verification)
            if mc == 0:
                break  # not migration-caused -> not retryable; not success; no budget consumed

            if attempts_used >= self.n:
                break  # exhausted

            attempts_used += 1  # only migration-caused consumes budget
            feedback = build_feedback(
                attempt.verification
            )  # analyze -> feedback -> migration

        status = (
            RunStatus.SUCCESS
            if best is not None and best.verification.passed
            else RunStatus.NEEDS_MANUAL_REVIEW  # exhausted/unfixable: never success
        )
        return RetryResult(
            status=status,
            best=best,  # keep best-verified attempt
            attempts_log=attempts_log,  # full attempts log retained
            attempts_used=attempts_used,
            recommended_manual_fixes=_recommended_manual_fixes(attempts_log, best),
            retry_budget=self.n,
        )

    def retrigger(
        self, attempt_fn: AttemptFn, initial_feedback: str | None = None
    ) -> RetryResult:
        """Human re-trigger a fresh retry loop (per-attempt commits retained)."""
        return self.run(attempt_fn, initial_feedback=initial_feedback)


def _recommended_manual_fixes(
    attempts: list[RetryAttempt], best: RetryAttempt | None
) -> list[str]:
    fixes: list[str] = []
    seen: set[str] = set()
    ordered = ([best] if best else []) + attempts
    for a in ordered:
        if a is None:
            continue
        for f in a.verification.failure_analysis:
            tip = f.suggested_fix.strip()
            if tip and tip not in seen:
                seen.add(tip)
                fixes.append(tip)
    if not fixes:
        fixes.append(
            "manual review: no migration-caused fix suggested; inspect attempts log + originals"
        )
    return fixes
