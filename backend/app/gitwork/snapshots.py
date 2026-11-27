"""Per-attempt commit snapshots and explicit, reported rollback."""

from __future__ import annotations

from app.gitwork import gitcmd
from app.gitwork.errors import UnsafeOperationError
from app.gitwork.models import RestoreResult, Snapshot, Worktree
from app.gitwork.worktrees import _worktree_entries


def _ensure_managed_worktree(worktree: Worktree) -> None:
    if not isinstance(worktree, Worktree):
        raise UnsafeOperationError("expected a Worktree returned by create_worktree()")
    registered = _worktree_entries(worktree.repo.path).get(worktree.path.resolve())
    if registered != worktree.branch:
        raise UnsafeOperationError(
            f"worktree {worktree.path} is not registered with branch {worktree.branch}"
        )


def snapshot(worktree: Worktree) -> Snapshot:
    """Capture HEAD and current dirtiness of this worktree (never the original)."""
    _ensure_managed_worktree(worktree)
    commit = gitcmd.git_output(worktree.path, "rev-parse", "HEAD")
    dirty = tuple(
        gitcmd.run_git(worktree.path, "status", "--porcelain").stdout.splitlines()
    )
    return Snapshot(worktree_path=worktree.path.resolve(), commit=commit, dirty=dirty)


def restore(
    worktree: Worktree, snap: Snapshot, *, force: bool = False
) -> RestoreResult:
    """Hard-reset to the snapshot sha, clean untracked files, and report all of it.

    A snapshot taken while the worktree was dirty is refused unless ``force``
    is given: a hard reset cannot reconstruct uncommitted bytes, and silently
    destroying them would violate the no-silent-revert rule.
    """
    _ensure_managed_worktree(worktree)
    if snap.worktree_path.resolve() != worktree.path.resolve():
        raise UnsafeOperationError(
            f"snapshot belongs to a different worktree: {snap.worktree_path}"
        )
    if (
        not snap.commit
        or gitcmd.run_git(
            worktree.path,
            "cat-file",
            "-e",
            "--",
            f"{snap.commit}^{{commit}}",
            check=False,
        ).returncode
        != 0
    ):
        raise UnsafeOperationError(
            f"snapshot commit not found in worktree: {snap.commit!r}"
        )
    if snap.dirty and not force:
        raise UnsafeOperationError(
            "snapshot was taken with uncommitted or untracked changes; restoring "
            f"would discard them ({snap.dirty[0]}); pass force=True to discard explicitly"
        )

    before = gitcmd.git_output(worktree.path, "rev-parse", "HEAD")
    dirty_paths = tuple(
        gitcmd.run_git(worktree.path, "status", "--porcelain").stdout.splitlines()
    )
    discarded = ()
    if before != snap.commit:
        discarded = tuple(
            gitcmd.git_output(
                worktree.path, "rev-list", f"{snap.commit}..{before}"
            ).splitlines()
        )
    # A dirty snapshot's uncommitted content is discarded even with force=True,
    # so that is a change relative to the captured state too.
    changed = before != snap.commit or bool(dirty_paths) or bool(snap.dirty)
    if changed:
        # Ignored files (e.g. .venv) are intentionally kept by plain `git clean -fd`.
        # Trailing `--` ends options so the sha can never be read as a flag.
        gitcmd.run_git(worktree.path, "reset", "--hard", snap.commit, "--")
        gitcmd.run_git(worktree.path, "clean", "-fd")
    after = gitcmd.git_output(worktree.path, "rev-parse", "HEAD")
    return RestoreResult(
        worktree_path=worktree.path.resolve(),
        before=before,
        after=after,
        discarded_commits=discarded,
        dirty_paths=dirty_paths,
        dirty_at_snapshot=snap.dirty,
        changed=changed,
    )


def commit_attempt(worktree: Worktree, msg: str) -> str:
    """Stage everything in the worktree and commit (allow empty); never push."""
    _ensure_managed_worktree(worktree)
    if not isinstance(msg, str) or not msg.strip():
        raise ValueError("commit message must be a non-empty string")
    gitcmd.run_git(worktree.path, "add", "-A")
    gitcmd.run_git(worktree.path, "commit", "--allow-empty", "-m", msg)
    return gitcmd.git_output(worktree.path, "rev-parse", "HEAD")
