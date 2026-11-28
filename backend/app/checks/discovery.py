"""Check discovery and conditional toggles (Task 7).

Inspects a worktree to determine which verification checks are configured,
then builds :class:`CheckToggles` that enable only the detected checks.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from app.contracts import CheckKind, CheckToggles


def _pyproject(worktree: Path) -> dict:
    path = worktree / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError, OSError:
        return {}


def _has_pytest(worktree: Path) -> bool:
    """pytest is present if configured or if test files exist."""
    data = _pyproject(worktree)
    if data.get("tool", {}).get("pytest"):
        return True
    for name in ("pytest.ini", "setup.cfg", "tox.ini"):
        if (worktree / name).is_file():
            return True
    # setup.cfg may hold [tool:pytest] outside pyproject
    setup_cfg = worktree / "setup.cfg"
    if setup_cfg.is_file() and "tool:pytest" in setup_cfg.read_text(
        encoding="utf-8", errors="replace"
    ):
        return True
    # test files on disk
    for pattern in ("test_*.py", "*_test.py"):
        if any(worktree.rglob(pattern)):
            return True
    return False


def _has_typecheck(worktree: Path) -> bool:
    """Type checking present if mypy or pyright is configured."""
    data = _pyproject(worktree)
    if data.get("tool", {}).get("mypy") or data.get("tool", {}).get("pyright"):
        return True
    for name in ("mypy.ini", "pyrightconfig.json"):
        if (worktree / name).is_file():
            return True
    return False


def _has_ruff(worktree: Path) -> bool:
    """Ruff present if configured in pyproject.toml or ruff.toml."""
    data = _pyproject(worktree)
    if data.get("tool", {}).get("ruff"):
        return True
    return bool((worktree / "ruff.toml").is_file())


def discover_checks(worktree: str | Path) -> list[CheckKind]:
    """Return the check kinds detected in ``worktree``.

    Detection is configuration-based only: no tools are invoked.
    Result is sorted and de-duplicated.
    """
    root = Path(worktree)
    present: set[CheckKind] = set()
    if _has_pytest(root):
        present.add(CheckKind.PYTEST)
    if _has_typecheck(root):
        present.add(CheckKind.TYPECHECK)
    if _has_ruff(root):
        present.update({CheckKind.STATIC, CheckKind.LINT, CheckKind.FORMAT})
    return sorted(present, key=lambda k: k.value)


def conditional_toggles(checks_present: list[CheckKind]) -> CheckToggles:
    """Build :class:`CheckToggles` enabling exactly the checks that are present.

    All other checks are disabled (skipped at run time). ``available_checks``
    mirrors ``checks_present`` so runners know what exists.
    """
    present = set(checks_present)
    return CheckToggles(
        pytest=CheckKind.PYTEST in present,
        typecheck=CheckKind.TYPECHECK in present,
        static=CheckKind.STATIC in present,
        lint=CheckKind.LINT in present,
        format=CheckKind.FORMAT in present,
        available_checks=list(checks_present),
    )
