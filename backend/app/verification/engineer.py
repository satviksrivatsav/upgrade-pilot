"""Verification Engineer (Task 13).

Run checks on the target worktree, classify failures, compare against the
baseline, re-run suspected flaky checks once, and re-check that original
tests are byte-identical. Only ``migration_caused`` (and an originals-modified
hard check) make ``passed`` false; pre-existing/flaky/unrelated are surfaced,
never hidden. No silent anything.
"""

from __future__ import annotations

from pathlib import Path

from app.checks import Baseline, original_tests_hash, run_checks
from app.contracts import (
    CheckKind,
    CheckResult,
    CheckToggles,
    FailureAnalysis,
    FailureClass,
    VerificationOutput,
    WarningLabel,
)
from app.gitwork import Worktree, gitcmd
from app.secrets import safe_subprocess_env
from app.uv import sync as uv_sync
from app.verification.classify import classify_failure

_ORIGINALS_WARNING = "originals-modified"


def _baseline_failed_kinds(baseline: Baseline) -> set[CheckKind]:
    kinds: set[CheckKind] = set()
    for r in baseline.results:
        if not r.passed and not r.skipped:
            kinds.add(r.kind)
    for fa in baseline.pre_existing:
        kinds.add(fa.check)
    return kinds


def _failed(results: list[CheckResult]) -> list[CheckResult]:
    return [r for r in results if not r.passed and not r.skipped]


def verify(
    worktree: Worktree | str | Path,
    baseline: Baseline,
    checks: list[CheckKind],
    toggles: CheckToggles,
    attempts: int,
) -> VerificationOutput:
    """Run ``checks`` on ``worktree`` and triage failures vs ``baseline``.

    ``attempts`` is the number of prior verification attempts; output
    ``attempts`` is ``attempts + 1`` (this run). Flaky checks are re-run once.
    Originals byte-identical is re-checked via ``original_tests_hash``.
    """
    root = _root_path(worktree)

    warnings: list[WarningLabel] = []

    # Clean `uv sync` environment on target; never silently skip a failed sync.
    warnings.extend(_sync_env(root))

    # Run all checks once.
    first = run_checks(root, checks, toggles)

    baseline_failed = _baseline_failed_kinds(baseline)

    # Re-run suspected flaky checks exactly once.
    rerun: dict[CheckKind, bool] = {}
    for r in _failed(first):
        if r.kind in baseline_failed:
            continue  # pre-existing, not a flaky candidate
        again = run_checks(root, [r.kind], toggles)
        rerun[r.kind] = not _failed(again)  # passes on re-run => flaky

    # Originals byte-identical re-check: original tests unchanged; ADDED new tests allowed.
    current_hash = original_tests_hash(root)
    originals_modified = _originals_modified(
        root, worktree, baseline.original_tests_hash, current_hash
    )

    failure_analysis: list[FailureAnalysis] = []
    regressions: list[str] = []
    pre_existing: list[FailureAnalysis] = []
    migration_caused_blocking = False

    for r in _failed(first):
        rerun_passed = rerun.get(r.kind, False)
        classification = classify_failure(
            r.kind,
            baseline_failed=baseline_failed,
            rerun_passed=rerun_passed,
            unrelated=False,
        )
        fa = FailureAnalysis(
            check=r.kind,
            location=str(root),
            root_cause=_root_cause(r, classification),
            classification=classification,
            suggested_fix=_suggested_fix(classification),
        )
        failure_analysis.append(fa)
        if classification == FailureClass.PRE_EXISTING:
            pre_existing.append(fa)
        elif classification == FailureClass.MIGRATION_CAUSED:
            regressions.append(r.kind.value)
            migration_caused_blocking = True
        # FLAKY / UNRELATED not counted as regressions; not blocking here

    originals_blocking = False
    if originals_modified:
        originals_blocking = True
        warn = WarningLabel(
            kind=_ORIGINALS_WARNING,
            message="original test suite is not byte-identical vs baseline",
            details={"baseline": baseline.original_tests_hash, "current": current_hash},
        )
        warnings.append(warn)
        fa = FailureAnalysis(
            check=CheckKind.PYTEST,
            location=str(root),
            root_cause="original test file(s) modified, deleted, or added: originals not byte-identical vs baseline",
            classification=FailureClass.UNRELATED,
            suggested_fix="restore original test files byte-identical; add-tests may only add NEW test files",
        )
        failure_analysis.append(fa)

    passed = (not migration_caused_blocking) and (not originals_blocking)

    # Task 6 / spec §14: verification.result metric (low-cardinality; guarded;
    # no run_id / raw text; no behaviour change).
    from app.observability.metrics import record_verification

    record_verification(
        status="passed" if passed else "failed",
        kind="verification",
        classification=(
            "migration_caused"
            if migration_caused_blocking
            else ("originals_modified" if originals_blocking else "none")
        ),
    )

    return VerificationOutput(
        per_check_results=first,
        passed=passed,
        failure_analysis=failure_analysis,
        regressions_vs_baseline=regressions,
        pre_existing=pre_existing,
        attempts=attempts + 1,
        original_tests_hash=current_hash,
        warnings=warnings,
    )


def _root_path(worktree: object) -> Path:
    """Resolve a worktree (gitwork Worktree or path) to its filesystem root."""
    p = getattr(worktree, "path", worktree)
    return Path(p)  # type: ignore[arg-type]


def _originals_modified(
    root: Path, worktree: object, baseline_hash: str, current_hash: str
) -> bool:
    """True if an original test file was modified/deleted. ADDED new tests do not count.

    Git-aware (originals = tests at the worktree base commit, byte-identical
    check) when a `Worktree` base is available; otherwise total-hash vs baseline.
    """
    base = getattr(worktree, "commit", None)
    if isinstance(worktree, Worktree) and base:
        try:
            listed = gitcmd.git_output(
                root, "ls-tree", "-r", "--name-only", base
            ).splitlines()
            for rel in listed:
                if not _is_test_name(rel):
                    continue
                target = root / rel
                if not target.exists():
                    return True  # original test deleted
                base_bytes = _blob_bytes(root, base, rel)
                if base_bytes is not None and target.read_bytes() != base_bytes:
                    return True  # original test modified
            return False  # added new tests ignored
        except Exception:  # noqa: BLE001 - fall back to hash compare, don't hide
            return bool(baseline_hash) and current_hash != baseline_hash
    return bool(baseline_hash) and current_hash != baseline_hash


def _is_test_name(rel: str) -> bool:
    name = Path(rel).name
    return (name.startswith("test_") and name.endswith(".py")) or name.endswith(
        "_test.py"
    )


def _blob_bytes(root: Path, commit: str, rel: str) -> bytes | None:
    import subprocess

    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{commit}:{rel}"],
        check=False,
        capture_output=True,
        env=safe_subprocess_env(),
    )
    return proc.stdout if proc.returncode == 0 else None


def _sync_env(root: Path) -> list[WarningLabel]:
    """Best-effort clean ``uv sync``; skip non-uv trees; warn (not silent) on failure."""
    if not (root / "pyproject.toml").is_file():
        return []
    try:
        uv_sync(root)
    except Exception as exc:  # noqa: BLE001 - surface, don't hide
        return [
            WarningLabel(
                kind="uv-sync-failed",
                message=f"clean uv sync failed: {exc}",
                details={},
            )
        ]
    return []


def _root_cause(r: CheckResult, classification: FailureClass) -> str:
    tail = (r.output or "").strip().splitlines()
    last = tail[-1] if tail else ""
    base = f"{r.tool} {r.kind.value} check failed"
    if last:
        base += f": {last}"
    return f"{base} [{classification.value}]"


def _suggested_fix(classification: FailureClass) -> str:
    if classification == FailureClass.PRE_EXISTING:
        return (
            "pre-existing on baseline; not a regression — fix separately; not blocking"
        )
    if classification == FailureClass.FLAKY:
        return "flaky: passed on re-run once; not counted as regression; not blocking"
    if classification == FailureClass.UNRELATED:
        return "not migration-caused; verify originals byte-identical; not counted"
    return "migration-caused regression; fix the applied change; consumes retry budget"
