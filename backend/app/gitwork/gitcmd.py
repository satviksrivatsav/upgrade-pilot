"""Thin git subprocess helper: no shell, no remote operations, explicit errors."""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.gitwork.errors import GitError
from app.gitwork.models import RepoInfo


def as_repo_path(repo: str | Path | RepoInfo) -> Path:
    """Accept a :class:`RepoInfo` or a path without losing the repo top level."""
    if isinstance(repo, RepoInfo):
        return repo.path
    return Path(repo).expanduser().resolve()


def run_git(
    cwd: str | Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run ``git -C <cwd>`` with an argument list (never through a shell)."""
    command = ["git", "-C", str(cwd), *args]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        shown = " ".join(args)
        raise GitError(f"git {shown} failed ({result.returncode}) in {cwd}: {detail}")
    return result


def git_output(cwd: str | Path, *args: str) -> str:
    """Return stripped stdout of a successful git invocation."""
    return run_git(cwd, *args).stdout.strip()


def git_common_dir(path: str | Path) -> Path:
    """Resolve the shared ``.git`` dir, including for linked worktrees."""
    raw = git_output(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(raw).resolve()
