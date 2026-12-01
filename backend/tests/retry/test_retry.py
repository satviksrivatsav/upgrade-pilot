"""Task 14: Retry controller + best-attempt + needs-manual-review."""

from __future__ import annotations

from app.contracts import (
    CheckKind,
    FailureAnalysis,
    FailureClass,
    RunStatus,
    VerificationOutput,
)
from app.retry import (
    RetryAttempt,
    RetryController,
    build_feedback,
    migration_caused_count,
    score,
)


def _vout(
    *,
    passed: bool,
    mc: int = 0,
    regressions: list[str] | None = None,
    pre_existing: int = 0,
) -> VerificationOutput:
    fa = [
        FailureAnalysis(
            check=CheckKind.PYTEST,
            location="x",
            root_cause="r",
            classification=FailureClass.MIGRATION_CAUSED,
            suggested_fix="fix it",
        )
        for _ in range(mc)
    ]
    fa += [
        FailureAnalysis(
            check=CheckKind.PYTEST,
            location="x",
            root_cause="pre",
            classification=FailureClass.PRE_EXISTING,
            suggested_fix="",
        )
        for _ in range(pre_existing)
    ]
    return VerificationOutput(
        per_check_results=[],
        passed=passed,
        failure_analysis=fa,
        regressions_vs_baseline=regressions or [],
        pre_existing=fa[mc:],
        attempts=1,
    )


def _attempt(attempt: int, v: VerificationOutput) -> RetryAttempt:
    return RetryAttempt(
        attempt=attempt,
        verification=v,
        applied_changes=[],
        commits=[f"c{attempt}"],
        feedback=None,
        snapshot=None,
    )


def test_migration_caused_count_only_counts_migration_caused() -> None:
    v = _vout(passed=False, mc=2, pre_existing=3)
    assert migration_caused_count(v) == 2


def test_two_retries_then_needs_manual_review_not_success() -> None:
    # always migration-caused failure
    calls = {"n": 0}

    def attempt_fn(feedback: str | None) -> RetryAttempt:
        calls["n"] += 1
        return _attempt(calls["n"], _vout(passed=False, mc=1, regressions=["pytest"]))

    ctl = RetryController(n=2)
    res = ctl.run(attempt_fn)
    assert res.status == RunStatus.NEEDS_MANUAL_REVIEW
    assert res.status != RunStatus.SUCCESS
    assert calls["n"] == 1 + 2  # initial + 2 retries
    assert len(res.attempts_log) == 3
    assert res.best is not None  # best attempt retained
    assert res.recommended_manual_fixes  # recommended manual fixes
    assert res.attempts_used == 2  # only migration-caused consumed budget


def test_only_migration_caused_consumes_budget() -> None:
    # failure that is NOT migration-caused and not passed -> no budget consumed
    def attempt_fn(feedback: str | None) -> RetryAttempt:
        return _attempt(1, _vout(passed=False, mc=0, pre_existing=1))

    ctl = RetryController(n=2)
    res = ctl.run(attempt_fn)
    assert res.attempts_used == 0  # nothing consumed
    assert res.status != RunStatus.SUCCESS
    assert len(res.attempts_log) == 1  # no retries since not migration-caused


def test_best_verified_attempt_kept() -> None:
    seq = [
        _attempt(1, _vout(passed=False, mc=3, regressions=["a", "b", "c"])),
        _attempt(2, _vout(passed=False, mc=1, regressions=["a"])),
        _attempt(3, _vout(passed=False, mc=2, regressions=["a", "b"])),
    ]
    it = iter(seq)

    ctl = RetryController(n=2)
    res = ctl.run(lambda feedback: next(it))
    assert res.best is not None
    assert res.best.attempt == 2  # fewest migration-caused / highest score


def test_passing_attempt_stops_and_not_needs_manual_review() -> None:
    seq = [
        _attempt(1, _vout(passed=False, mc=1, regressions=["a"])),
        _attempt(2, _vout(passed=True)),
    ]
    it = iter(seq)
    ctl = RetryController(n=2)
    res = ctl.run(lambda feedback: next(it))
    assert res.status != RunStatus.NEEDS_MANUAL_REVIEW
    assert res.best is not None and res.best.verification.passed
    assert len(res.attempts_log) == 2


def test_analyze_feedback_migration_threading() -> None:
    seen: list[str | None] = []

    def attempt_fn(feedback: str | None) -> RetryAttempt:
        seen.append(feedback)
        n = len(seen)
        return _attempt(n, _vout(passed=False, mc=1, regressions=["pytest"]))

    ctl = RetryController(n=2)
    ctl.run(attempt_fn, initial_feedback="start")
    assert seen[0] == "start"
    # after a migration-caused attempt, feedback is rebuilt and passed forward
    assert seen[1] is not None and seen[1] != "start"
    assert seen[2] is not None


def test_build_feedback_includes_suggested_fixes() -> None:
    v = _vout(passed=False, mc=1, regressions=["pytest"])
    fb = build_feedback(v)
    assert "fix it" in fb  # suggested_fix threaded
    assert "pytest" in fb


def test_extend_budget_and_retrigger() -> None:
    calls = {"n": 0}

    def attempt_fn(feedback: str | None) -> RetryAttempt:
        calls["n"] += 1
        return _attempt(calls["n"], _vout(passed=False, mc=1, regressions=["a"]))

    ctl = RetryController(n=2)
    res = ctl.run(attempt_fn)
    assert res.status == RunStatus.NEEDS_MANUAL_REVIEW
    n_before = calls["n"]
    ctl.extend_budget(1)  # human extends budget
    res2 = ctl.retrigger(attempt_fn)  # human re-trigger
    assert calls["n"] > n_before
    assert res2.status == RunStatus.NEEDS_MANUAL_REVIEW
    assert res2.status != RunStatus.SUCCESS


def test_score_prefers_passed_then_fewer_migration_caused() -> None:
    passed = _attempt(1, _vout(passed=True))
    failed1 = _attempt(1, _vout(passed=False, mc=1, regressions=["a"]))
    failed3 = _attempt(1, _vout(passed=False, mc=3, regressions=["a", "b", "c"]))
    assert score(passed) > score(failed1) > score(failed3)


def test_n_configurable() -> None:
    calls = {"n": 0}

    def attempt_fn(feedback: str | None) -> RetryAttempt:
        calls["n"] += 1
        return _attempt(calls["n"], _vout(passed=False, mc=1, regressions=["a"]))

    res = RetryController(n=0).run(attempt_fn)  # N=0 -> no retries
    assert calls["n"] == 1
    assert res.status == RunStatus.NEEDS_MANUAL_REVIEW
