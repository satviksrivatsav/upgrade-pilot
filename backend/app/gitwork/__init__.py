"""Local-only git/worktree manager for isolated dependency upgrades."""

from app.gitwork import gitcmd
from app.gitwork.errors import (
    GitError,
    GitWorkError,
    RepoLockError,
    RepoValidationError,
    UnsafeOperationError,
    WorktreeError,
)
from app.gitwork.locks import repo_lock
from app.gitwork.models import (
    CleanupResult,
    RepoInfo,
    RestoreResult,
    Snapshot,
    Worktree,
)
from app.gitwork.snapshots import commit_attempt, restore, snapshot
from app.gitwork.validate import validate_repo
from app.gitwork.worktrees import cleanup, create_worktree, original_tree_untouched

__all__ = [
    "CleanupResult",
    "GitError",
    "GitWorkError",
    "RepoInfo",
    "RepoLockError",
    "RepoValidationError",
    "RestoreResult",
    "Snapshot",
    "UnsafeOperationError",
    "Worktree",
    "WorktreeError",
    "cleanup",
    "commit_attempt",
    "create_worktree",
    "gitcmd",
    "original_tree_untouched",
    "repo_lock",
    "restore",
    "snapshot",
    "validate_repo",
]
