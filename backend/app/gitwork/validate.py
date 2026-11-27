"""Up-front repository validation (Review Focus #1)."""

from __future__ import annotations

from pathlib import Path

from app.gitwork import gitcmd
from app.gitwork.errors import RepoValidationError
from app.gitwork.models import RepoInfo

MAIN = "main"


def validate_repo(path: str | Path) -> RepoInfo:
    """Require: is git, has local ``main`` checked out and clean, and is uv-managed.

    Every refusal is a :class:`RepoValidationError` with a clear reason; nothing
    is fetched, cloned, or otherwise changed in the repository.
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
    has_main = gitcmd.run_git(
        repo,
        "show-ref",
        "--verify",
        "--quiet",
        "--",
        f"refs/heads/{MAIN}",
        check=False,
    )
    if has_main.returncode != 0:
        raise RepoValidationError(f"repository {repo} has no local '{MAIN}' branch")

    status = gitcmd.run_git(repo, "status", "--porcelain").stdout.strip()
    if status:
        preview = ", ".join(status.splitlines()[:5])
        raise RepoValidationError(
            f"repository {repo} must have a clean {MAIN} (no uncommitted or "
            f"untracked files): {preview}"
        )

    checked_out = gitcmd.git_output(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if checked_out != MAIN:
        raise RepoValidationError(
            f"repository {repo} must have clean {MAIN} checked out "
            f"(currently on {checked_out!r})"
        )

    for required in ("pyproject.toml", "uv.lock"):
        if not (repo / required).is_file():
            raise RepoValidationError(
                f"repository {repo} is not uv-managed: missing {required} at root"
            )

    # Capture the original checkout itself so original_tree_untouched() compares
    # against what was validated, not an abstract main ref.
    return RepoInfo(
        path=repo,
        main_branch=MAIN,
        head=gitcmd.git_output(repo, "rev-parse", "HEAD"),
    )
