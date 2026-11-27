"""Dataclass results returned by the git/worktree manager."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RepoInfo:
    """A validated local repository (top level, ``main`` ref, clean tree)."""

    path: Path
    main_branch: str = "main"
    head: str = ""


@dataclass(frozen=True)
class Worktree:
    """An isolated worktree created off ``main`` for one run."""

    path: Path
    repo: RepoInfo
    branch: str
    run_id: str
    base: str = "main"
    commit: str = ""


@dataclass(frozen=True)
class Snapshot:
    """HEAD sha and porcelain names at snapshot time (uncommitted bytes are not stored)."""

    worktree_path: Path
    commit: str
    dirty: tuple[str, ...] = ()


@dataclass(frozen=True)
class RestoreResult:
    """What :func:`app.gitwork.restore` actually changed (never a silent revert)."""

    worktree_path: Path
    before: str
    after: str
    discarded_commits: tuple[str, ...] = ()
    dirty_paths: tuple[str, ...] = ()
    dirty_at_snapshot: tuple[str, ...] = ()
    changed: bool = False


@dataclass(frozen=True)
class CleanupResult:
    """What :func:`app.gitwork.cleanup` removed."""

    run_id: str
    path: Path
    branch: str
    branch_removed: bool = False
