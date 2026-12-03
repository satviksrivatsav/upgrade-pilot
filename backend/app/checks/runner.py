"""Check runner and baseline capture (Task 7).

Runs verification checks (pytest, mypy/pyright, ruff) against a worktree and
captures a baseline for no-regression comparison. Checks that are not detected
or toggled off are reported as skipped, never as failures.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from app.checks.discovery import conditional_toggles, discover_checks
from app.contracts import CheckKind, CheckResult, CheckToggles, FailureClass
from app.contracts.checks import FailureAnalysis
from app.secrets import safe_subprocess_env
from app.secrets import scrub as _scrub

_CHECK_COMMAND: dict[CheckKind, list[str]] = {
    CheckKind.PYTEST: ["python", "-m", "pytest"],
    CheckKind.TYPECHECK: ["mypy"],
    CheckKind.STATIC: ["ruff", "check"],
    CheckKind.LINT: ["ruff", "check"],
    CheckKind.FORMAT: ["ruff", "format", "--check"],
}

_CHECK_TOOL: dict[CheckKind, str] = {
    CheckKind.PYTEST: "pytest",
    CheckKind.TYPECHECK: "mypy",
    CheckKind.STATIC: "ruff",
    CheckKind.LINT: "ruff",
    CheckKind.FORMAT: "ruff",
}


def _tool_for(kind: CheckKind) -> str:
    return _CHECK_TOOL[kind]


def _is_enabled(toggles: CheckToggles, kind: CheckKind) -> bool:
    return bool(getattr(toggles, kind.value, False))


def _skipped(kind: CheckKind, tool: str) -> CheckResult:
    return CheckResult(
        kind=kind,
        tool=tool,
        passed=True,
        skipped=True,
        output="",
        duration=0.0,
    )


def run_checks(
    worktree: str | Path,
    kinds: list[CheckKind],
    toggles: CheckToggles,
) -> list[CheckResult]:
    """Run the given checks against ``worktree``.

    Checks not in ``toggles.available_checks`` or toggled off are reported as
    skipped (passed=True, skipped=True) rather than failures.
    """
    available = set(toggles.available_checks)
    results: list[CheckResult] = []
    for kind in kinds:
        tool = _tool_for(kind)
        if kind not in available or not _is_enabled(toggles, kind):
            results.append(_skipped(kind, tool))
            continue
        start = time.monotonic()
        check_env = safe_subprocess_env()
        root = Path(worktree).resolve()
        venv_root = root / ".venv"
        site_packages = [str(p) for p in venv_root.glob("lib/python*/site-packages")]
        site_packages += [str(p) for p in venv_root.glob("Lib/site-packages")]
        python_path = [str(root), *site_packages]
        if check_env.get("PYTHONPATH"):
            python_path.append(check_env["PYTHONPATH"])
        check_env["PYTHONPATH"] = os.pathsep.join(python_path)
        proc = subprocess.run(
            _CHECK_COMMAND[kind],
            check=False,
            cwd=str(worktree),
            capture_output=True,
            text=True,
            env=check_env,
        )
        duration = time.monotonic() - start
        output = _scrub((proc.stdout + proc.stderr).strip())
        results.append(
            CheckResult(
                kind=kind,
                tool=tool,
                passed=proc.returncode == 0,
                skipped=False,
                output=output,
                duration=duration,
            )
        )
    return results


def original_tests_hash(worktree: str | Path) -> str:
    """SHA-256 over all test files (``test_*.py`` / ``*_test.py``); re-checkable originals hash."""
    return _hash_test_files(worktree)


def _hash_test_files(worktree: str | Path) -> str:
    """SHA-256 over all test files (``test_*.py`` / ``*_test.py``)."""
    h = hashlib.sha256()
    root = Path(worktree)
    for pattern in ("test_*.py", "*_test.py"):
        for f in sorted(root.rglob(pattern)):
            h.update(f.read_bytes())
    return h.hexdigest()


@dataclass(frozen=True)
class Baseline:
    """Snapshot of check results before migration begins.

    ``original_tests_hash`` proves the original test suite is byte-identical
    when re-checked after migration (Task 12/13 invariant).
    """

    results: list[CheckResult]
    pre_existing: list[FailureAnalysis]
    original_tests_hash: str


def capture_baseline(worktree: str | Path) -> Baseline:
    """Capture the pre-migration baseline: run all detected checks and hash tests.

    Any check that fails on the clean baseline is recorded as
    ``pre_existing`` (not a regression) per spec Q11.
    """
    root = Path(worktree)
    present = discover_checks(root)
    toggles = conditional_toggles(present)
    results = run_checks(root, present, toggles)

    pre_existing: list[FailureAnalysis] = []
    for result in results:
        if not result.passed and not result.skipped:
            pre_existing.append(
                FailureAnalysis(
                    check=result.kind,
                    location=str(root),
                    root_cause=f"{result.tool} check failed on clean baseline",
                    classification=FailureClass.PRE_EXISTING,
                    suggested_fix="Fix pre-existing failure before starting migration",
                )
            )

    return Baseline(
        results=results,
        pre_existing=pre_existing,
        original_tests_hash=_hash_test_files(root),
    )
