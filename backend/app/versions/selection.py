"""Repo inspection, library listing, version selection, and direction (Task 6).

Builds on Task 4 (`validate_repo`) and Task 5 (`read_current_version`,
`list_dependencies`, `list_available_versions`) so every interface below is a
thin, typed wrapper around already-TDD'd machinery.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.contracts.enums import Direction
from app.gitwork.models import RepoInfo
from app.gitwork.validate import validate_monorepo
from app.uv import (
    AvailableVersions,
    UvError,
    list_available_versions,
    list_dependencies,
    read_current_version,
)
from app.uv.names import require_name, require_version


class SelectionError(UvError):
    """Raised when a selection cannot be made (invalid dep, bad target, etc.)."""


def inspect_repo(path: str | Path, mono_repo: bool = False) -> RepoInfo:
    """Validate the local repo (Task 4) and return its :class:`RepoInfo`.

    When ``mono_repo`` is true, discovers and validates a uv-managed python
    sub-repo under the git root (see :func:`app.gitwork.validate.validate_monorepo`);
    otherwise validates at the git root exactly as before.

    Requires: is git, clean working tree, uv-managed, has local branches.
    Nothing is fetched, cloned, or changed in the repository.
    """
    return validate_monorepo(path, mono_repo=mono_repo)


def list_libraries(path: str | Path) -> list[str]:
    """Return declared dependency names from ``pyproject.toml``.

    Covers runtime deps, every ``dependency-groups`` group, and every
    ``optional-dependencies`` extra. Sorted and de-duplicated.
    """
    deps = list_dependencies(path)
    return sorted({d.name for d in deps})


def current_version(path: str | Path, dep: str) -> str:
    """Locked + installed version for ``dep`` (wraps Task 5 `read_current_version`).

    Validates manifest vs ``uv.lock`` vs installed ``.venv`` version.
    """
    return read_current_version(path, dep)


def available_versions(dep: str) -> AvailableVersions:
    """Versions from the configured index for the target dropdown (wraps Task 5).

    Network failures never raise: cached versions are returned with
    ``cached=True`` and the reason in ``error``.
    """
    return list_available_versions(dep)


def validate_manual_target(dep: str, version: str) -> tuple[str, str]:
    """Validate a manual ``dep@target`` entry; return normalized ``(name, version)``.

    Rejects injection-style names/versions (leading ``-``, shell metachars, etc.).
    """
    name = require_name(dep)
    target = require_version(version)
    return name, target


def direction(from_version: str, to_version: str) -> Direction:
    """Compare two versions: :data:`Direction.UPGRADE`, :data:`Direction.DOWNGRADE`,
    or :data:`Direction.SAME`."""
    from app.uv.versions import _compare

    cmp = _compare(from_version, to_version)
    if cmp > 0:
        return Direction.DOWNGRADE
    if cmp < 0:
        return Direction.UPGRADE
    return Direction.SAME


@dataclass(frozen=True)
class SelectionConfirmation:
    """Payload for the confirmation modal (upgrade vs downgrade)."""

    dep: str
    from_version: str
    to_version: str
    direction: Direction


def check_already_at_target(path: str | Path, dep: str, target: str) -> bool:
    """Return True if ``dep`` is already at ``target`` version.

    Returns False (never raises) when the dep is undeclared or not installed,
    so the UI can treat it as "not at target" rather than erroring.
    """
    try:
        current = current_version(path, dep)
    except UvError:
        return False
    return current == target
