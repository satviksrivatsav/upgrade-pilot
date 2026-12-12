"""Small state access + reconstruction helpers (no vendor imports)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.gitwork import Worktree
from app.gitwork.models import RepoInfo

_SENTINEL = object()


def get(state: Any, key: str, default: Any = None) -> Any:
    """Read ``key`` from a Pydantic state model or a plain mapping."""
    if isinstance(state, dict):
        return state.get(key, default)
    val = getattr(state, key, _SENTINEL)
    if val is _SENTINEL:
        return default
    return val


def worktree_from_state(state: Any) -> Worktree:
    """Reconstruct a :class:`app.gitwork.Worktree` from serialized channels."""
    repo_path = Path(get(state, "repo_path", "") or ".").expanduser().resolve()
    base = get(state, "worktree_base", "") or "main"
    repo = RepoInfo(
        path=repo_path,
        main_branch=base,
        head=get(state, "worktree_repo_head", "") or "",
    )
    return Worktree(
        path=Path(get(state, "worktree_path", "") or repo_path),
        repo=repo,
        branch=get(state, "worktree_branch", "") or "",
        run_id=get(state, "run_id", "") or "",
        base=base,
        commit=get(state, "worktree_commit", "") or "",
    )
