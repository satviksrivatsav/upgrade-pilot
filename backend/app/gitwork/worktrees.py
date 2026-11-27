"""Create, inspect and clean up isolated worktrees — original tree untouched."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.gitwork import gitcmd
from app.gitwork.errors import GitError, UnsafeOperationError, WorktreeError
from app.gitwork.locks import repo_lock
from app.gitwork.models import CleanupResult, RepoInfo, Worktree
from app.gitwork.names import branch_name, validate_run_id
from app.gitwork.validate import MAIN, validate_repo


def _tmp_root(settings: Settings | None) -> Path:
    return (
        Path((settings if settings is not None else Settings()).tmp_root)
        .expanduser()
        .resolve()
    )


def _worktree_entries(repo_path: str | Path) -> dict[Path, str]:
    """Map registered worktree paths to their local branch names."""
    output = gitcmd.git_output(repo_path, "worktree", "list", "--porcelain")
    entries: dict[Path, str] = {}
    current: Path | None = None
    for line in output.splitlines():
        if line.startswith("worktree "):
            current = Path(line.removeprefix("worktree ")).resolve()
            entries[current] = ""
        elif line.startswith("branch ") and current is not None:
            entries[current] = line.removeprefix("branch ").removeprefix("refs/heads/")
    return entries


def create_worktree(
    repo: str | Path | RepoInfo,
    run_id: str,
    dep: str,
    from_version: str,
    to_version: str,
    base: str = MAIN,
    *,
    settings: Settings | None = None,
) -> Worktree:
    """Add a fresh worktree off a local ``main`` ref; no fetch, push or merge."""
    info = validate_repo(repo.path if isinstance(repo, RepoInfo) else repo)
    run_id = validate_run_id(run_id)
    branch = branch_name(run_id, dep, from_version, to_version)
    root = (_tmp_root(settings) / "upgrade-pilot").resolve()
    target = (root / run_id).resolve()
    if not target.is_relative_to(root):
        raise UnsafeOperationError(f"worktree path escapes tmp root: {target}")

    with repo_lock(info.path):
        if target.exists():
            raise WorktreeError(f"worktree path already exists: {target}")
        taken = gitcmd.run_git(
            info.path,
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
            check=False,
        )
        if taken.returncode == 0:
            raise WorktreeError(f"branch already exists: {branch}")
        local_base = gitcmd.run_git(
            info.path,
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{base}",
            check=False,
        )
        if (
            local_base.returncode != 0
            and gitcmd.run_git(
                info.path,
                "rev-parse",
                "--verify",
                "--quiet",
                f"{base}^{{commit}}",
                check=False,
            ).returncode
            != 0
        ):
            raise WorktreeError(
                f"unknown local base {base!r}; no remote fetch is performed"
            )

        root.mkdir(parents=True, exist_ok=True)
        gitcmd.run_git(
            info.path, "worktree", "add", "-b", branch, "--no-track", str(target), base
        )
        commit = gitcmd.git_output(target, "rev-parse", "HEAD")
        return Worktree(
            path=target,
            repo=info,
            branch=branch,
            run_id=run_id,
            base=base,
            commit=commit,
        )


def original_tree_untouched(repo: str | Path | RepoInfo) -> bool:
    """True when the original checkout is still clean and at its validated HEAD."""
    path = gitcmd.as_repo_path(repo)
    try:
        inside = gitcmd.run_git(path, "rev-parse", "--is-inside-work-tree", check=False)
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            return False
        if gitcmd.run_git(path, "status", "--porcelain").stdout.strip():
            return False
        if isinstance(repo, RepoInfo) and repo.head:
            return gitcmd.git_output(path, "rev-parse", "HEAD") == repo.head
    except GitError, OSError:
        return False
    return True


def cleanup(
    run_id: str,
    repo: str | Path | RepoInfo,
    *,
    settings: Settings | None = None,
    remove_branch: bool = False,
    force: bool = False,
) -> CleanupResult:
    """Remove this run's registered worktree; keep the branch unless asked."""
    run_id = validate_run_id(run_id)
    path = gitcmd.as_repo_path(repo)
    root = (_tmp_root(settings) / "upgrade-pilot").resolve()
    target = (root / run_id).resolve()
    if not target.is_relative_to(root):
        raise UnsafeOperationError(f"worktree path escapes tmp root: {target}")

    with repo_lock(path):
        branch = _worktree_entries(path).get(target)
        if branch is None:
            raise UnsafeOperationError(
                f"no registered upgrade-pilot worktree for run_id {run_id!r}: {target}"
            )
        if not branch.startswith("upgrade-pilot/") or not branch.endswith(f"-{run_id}"):
            raise UnsafeOperationError(
                f"not an upgrade-pilot worktree for this run: {branch}"
            )

        dirty = gitcmd.run_git(target, "status", "--porcelain").stdout.strip()
        if dirty and not force:
            raise UnsafeOperationError(
                f"worktree {target} has uncommitted or untracked changes; "
                f"pass force=True to discard them: {dirty.splitlines()[0]}"
            )

        gitcmd.run_git(
            path, "worktree", "remove", *(["--force"] if force else []), str(target)
        )
        if remove_branch:
            gitcmd.run_git(path, "branch", "-D", branch)
        return CleanupResult(
            run_id=run_id,
            path=target,
            branch=branch,
            branch_removed=remove_branch,
        )
