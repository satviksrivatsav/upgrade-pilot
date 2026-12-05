"""Thin uv subprocess helper: argv only, project-scoped cwd, explicit errors."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

from app.secrets import safe_subprocess_env, scrub
from app.uv.errors import UvError


def as_worktree_path(worktree: object) -> Path:
    """Resolve a worktree path and refuse a non-directory up front."""
    raw = getattr(worktree, "path", worktree)
    path = Path(raw).expanduser().resolve()  # type: ignore[arg-type]
    if not path.is_dir():
        raise UvError(f"worktree directory does not exist: {path}")
    return path


def run(
    worktree: str | Path | None,
    *args: str,
    check: bool = True,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``uv`` with an argument list in ``worktree`` (never through a shell)."""
    if not args or any(not isinstance(a, str) or "\x00" in a for a in args):
        raise UvError("uv arguments must be non-empty strings without NUL bytes")
    command = ["uv", *args]
    # Task 22: scope child env; strip secret-named keys, never leak secrets.
    child_env = safe_subprocess_env(env)
    # Task 10 / spec §14: guarded subprocess step logs + span (scrubbed argv +
    # return code + duration; no env values/secrets; `safe_subprocess_env`
    # unchanged; instrumentation never breaks; exceptions re-raised).
    from app.observability.middleware import subprocess_span

    try:
        with subprocess_span("uv", command) as _rec:
            result = subprocess.run(
                command,
                cwd=str(as_worktree_path(worktree)) if worktree is not None else None,
                capture_output=True,
                text=True,
                check=False,
                env=child_env,
            )
            _rec.returncode = result.returncode
    except FileNotFoundError as exc:
        raise UvError("uv executable not found on PATH") from exc
    if check and result.returncode != 0:
        detail = scrub((result.stderr or result.stdout).strip())
        raise UvError(
            f"uv {' '.join(args)} failed ({result.returncode}) in {worktree}: {detail}"
        )
    return result


def uv_version() -> str:
    """Return the installed uv version string."""
    return run(None, "--version").stdout.strip()
