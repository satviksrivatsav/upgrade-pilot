"""Thin git subprocess helper: no shell, no remote operations, explicit errors."""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.gitwork.errors import GitError
from app.gitwork.models import RepoInfo
from app.secrets import safe_subprocess_env
from app.secrets import scrub as _scrub

# Local-only service: these verbs are never allowed through this helper.
_FORBIDDEN_SUBCOMMANDS = frozenset(
    {"push", "fetch", "pull", "clone", "remote", "merge", "rebase"}
)


def _subcommand(args: tuple[str, ...]) -> str | None:
    for arg in args:
        if not arg.startswith("-"):
            return arg
    return None


def as_repo_path(repo: str | Path | RepoInfo) -> Path:
    """Accept a :class:`RepoInfo` or a path without losing the repo top level."""
    if isinstance(repo, RepoInfo):
        return repo.path
    return Path(repo).expanduser().resolve()


def run_git(
    cwd: str | Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run ``git -C <cwd>`` with an argument list (never through a shell)."""
    verb = _subcommand(args)
    if verb in _FORBIDDEN_SUBCOMMANDS:
        raise GitError(f"remote operation is not allowed: git {verb}")
    command = ["git", "-C", str(cwd), *args]
    # Task 10 / spec §14: guarded subprocess step logs + span (scrubbed argv +
    # return code + duration; no env values/secrets; `safe_subprocess_env`
    # unchanged; instrumentation never breaks; exceptions re-raised).
    from app.observability.middleware import subprocess_span

    with subprocess_span("git", command) as _rec:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            env=safe_subprocess_env(),
        )
        _rec.returncode = result.returncode
    if check and result.returncode != 0:
        detail = _scrub((result.stderr or result.stdout).strip())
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
