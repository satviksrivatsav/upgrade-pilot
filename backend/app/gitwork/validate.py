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


def find_sub_repo(root: Path) -> Path | None:
    """Find a uv-managed python sub-repo among the immediate subdirectories of root.

    A candidate is a directory containing both ``pyproject.toml`` and ``uv.lock``.
    Returns the single candidate, or ``None`` when there is none. Raises
    :class:`RepoValidationError` when there are multiple candidates (no silent,
    arbitrary pick — the user must disambiguate).

    Search is bounded to immediate subdirectories only (no recursive search).
    """
    candidates: list[Path] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        if (entry / "pyproject.toml").is_file() and (entry / "uv.lock").is_file():
            candidates.append(entry)
    if len(candidates) > 1:
        names = ", ".join(str(c.relative_to(root)) for c in candidates)
        raise RepoValidationError(
            f"multiple uv-managed sub-repos found under {root}: {names}; "
            "mono_repo requires exactly one backend/python sub-repo"
        )
    return candidates[0] if candidates else None


def validate_monorepo(path: str | Path, mono_repo: bool = False) -> RepoInfo:
    """Validate a repo, optionally discovering a uv-managed python sub-repo.

    When ``mono_repo`` is false, behaviour is identical to :func:`validate_repo`
    (validate at the git root).

    When ``mono_repo`` is true:
      1. Resolve the git root via ``git rev-parse --show-toplevel``.
      2. Search immediate subdirectories of the root for a directory containing
         both ``pyproject.toml`` and ``uv.lock`` (:func:`find_sub_repo`).
      3. Validate that sub-repo as a uv-managed git project: clean working tree
         on the sub-repo, local branches available, ``pyproject.toml`` +
         ``uv.lock`` present at the sub-repo root.
      4. Return a :class:`RepoInfo`` whose ``path`` is the discovered sub-repo.

    The git root stays the repo for git operations; uv/pyproject operations
    target the discovered sub-repo. Nothing is fetched, cloned, or changed.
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

    if not mono_repo:
        return _validate_at_root(repo)

    sub = find_sub_repo(repo)
    if sub is None:
        raise RepoValidationError(
            f"no uv-managed python sub-repo found under {repo}; "
            "expected an immediate subdirectory with pyproject.toml + uv.lock "
            "(enable Mono repo only for a monorepo root)"
        )

    # Validate the discovered sub-repo: clean tree + branches + uv-managed.
    status = gitcmd.run_git(sub, "status", "--porcelain").stdout.strip()
    if status:
        preview = ", ".join(status.splitlines()[:5])
        raise RepoValidationError(
            f"sub-repo {sub} must have a clean working tree (no uncommitted or "
            f"untracked files): {preview}"
        )

    branches = _local_branches(sub)
    if not branches:
        raise RepoValidationError(
            f"sub-repo {sub} has no local branches to base a run on"
        )

    checked_out = gitcmd.git_output(sub, "rev-parse", "--abbrev-ref", "HEAD")
    default_branch = _pick_default_branch(branches, checked_out)

    for required in ("pyproject.toml", "uv.lock"):
        if not (sub / required).is_file():
            raise RepoValidationError(
                f"sub-repo {sub} is not uv-managed: missing {required} at sub-repo root"
            )

    return RepoInfo(
        path=sub.resolve(),
        main_branch=default_branch,
        head=gitcmd.git_output(sub, "rev-parse", "HEAD"),
        current_branch="" if checked_out == "HEAD" else checked_out,
        branches=tuple(branches),
    )


def _validate_at_root(repo: Path) -> RepoInfo:
    """validate_repo's body factored out so validate_monorepo can reuse it."""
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

    return RepoInfo(
        path=repo,
        main_branch=default_branch,
        head=gitcmd.git_output(repo, "rev-parse", "HEAD"),
        current_branch="" if checked_out == "HEAD" else checked_out,
        branches=tuple(branches),
    )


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

    return _validate_at_root(repo)
