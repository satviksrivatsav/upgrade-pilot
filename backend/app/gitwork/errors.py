"""Explicit failures from the local git/worktree manager."""


class GitWorkError(RuntimeError):
    """Base class for every refusal in this package."""


class GitError(GitWorkError):
    """A git subprocess invocation failed."""


class RepoValidationError(GitWorkError, ValueError):
    """A repository failed the up-front git/clean-working-tree/uv checks."""


class WorktreeError(GitWorkError):
    """A worktree operation was refused."""


class UnsafeOperationError(WorktreeError):
    """The request targets a path or worktree outside this run's ownership."""


class RepoLockError(GitWorkError):
    """The per-repository lock is already held by another run."""
