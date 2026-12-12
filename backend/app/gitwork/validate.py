"""Up-front repository validation (Review Focus #1)."""

from __future__ import annotations

from pathlib import Path

from app.gitwork import gitcmd
from app.gitwork.errors import RepoValidationError
from app.gitwork.models import RepoInfo


def _local_branches(repo: Path) -> list[str]:
    out = gitcmd.run_git(
        repo, "for-each-ref", "--format=%(refname:short)", "refs/heads", check=False
    )
    if out.returncode != 0:
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def _pick_default_branch(branches: list[str], checked_out: str) -> str:
    if checked_out and checked_out != "HEAD" and checked_out in branches:
        return checked_out
    for name in ("main", "master"):
        if name in branches:
            return name
    return branches[0] if branches else ""


def validate_repo(path: str | Path) -> RepoInfo:
    """Require: is git, clean working tree, uv-managed; list local base branches.

    The run may be based on any selected local branch (never hardcoded to
    ``main``). The original working tree must be clean (no uncommitted or
    untracked files). Nothing is fetched, cloned, or changed.
    """
    candidate = Path(path).expanduser()
    if not candidate.exists() or not candidate.is_dir():
        raise RepoValidationError(f"repository path does not exist: {candidate}")

    inside = gitcmd.run_git(
        candidate, "rev-parse", "--is-inside-work-tree", check=False
    )
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise RepoValidationError(f"not a git repository: {candidate}")

    repo = Path(gitcmd.git_output(candidate, "rev-parse", "--show-toplevel")).resolve()

    status = gitcmd.run_git(repo, "status", "--porcelain").stdout.strip()
    if status:
        preview = ", ".join(status.splitlines()[:5])
        raise RepoValidationError(
            f"repository {repo} must have a clean working tree (no uncommitted or "
            f"untracked files): {preview}"
        )

    branches = _local_branches(repo)
    if not branches:
        raise RepoValidationError(
            f"repository {repo} has no local branches to base a run on"
        )

    checked_out = gitcmd.git_output(repo, "rev-parse", "--abbrev-ref", "HEAD")
    default_branch = _pick_default_branch(branches, checked_out)

    for required in ("pyproject.toml", "uv.lock"):
        if not (repo / required).is_file():
            raise RepoValidationError(
                f"repository {repo} is not uv-managed: missing {required} at root"
            )

    # Capture the original checkout itself so original_tree_untouched() compares
    # against what was validated, not an abstract ref.
    return RepoInfo(
        path=repo,
        main_branch=default_branch,
        head=gitcmd.git_output(repo, "rev-parse", "HEAD"),
        current_branch="" if checked_out == "HEAD" else checked_out,
        branches=tuple(branches),
    )
