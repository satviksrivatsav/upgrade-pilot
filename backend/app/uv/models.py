"""Small result types returned by :mod:`app.uv`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Dependency:
    """A declared dependency with its locked version and declaration origin."""

    name: str
    version: str
    specifier: str
    group: str = "runtime"
    extras: tuple[str, ...] = ()
    already_at_target: bool = False


@dataclass(frozen=True)
class PinPolicy:
    """How a dependency is declared: exact ``==`` pin, ``>=`` floor, or other."""

    style: str
    specifier: str
    extras: tuple[str, ...] = ()
    group: str = "runtime"


@dataclass(frozen=True)
class PythonState:
    """The two python configuration points an upgrade must never touch."""

    requires_python: str
    python_version_file: str


@dataclass(frozen=True)
class LockDiff:
    """Before/after ``uv.lock`` text, changed package versions, unified diff."""

    before: str
    after: str
    changed_versions: dict[str, tuple[str, str]]
    text: str


@dataclass(frozen=True)
class SyncResult:
    """Outcome of a clean ``uv sync`` (the previous ``.venv`` was discarded)."""

    worktree: Path
    venv: Path
    env_recreated: bool
    stdout: str


@dataclass(frozen=True)
class UpgradeResult:
    """Evidence that one named dependency was upgraded and nothing else moved."""

    worktree: Path
    dependency: str
    from_version: str
    to_version: str
    installed_version: str
    changed_files: tuple[str, ...]
    lock_diff: LockDiff
    pin_policy: PinPolicy
    python: PythonState
    sync: SyncResult | None = None
