"""Parse ``uv.lock`` package versions and produce a before/after diff."""

from __future__ import annotations

import difflib
import tomllib
from pathlib import Path

from app.uv.command import as_worktree_path
from app.uv.errors import UvError
from app.uv.models import LockDiff
from app.uv.names import normalize


def versions_from_text(text: str) -> dict[str, str]:
    """Map normalised package name -> locked version."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise UvError(f"invalid uv.lock: {exc}") from exc
    out: dict[str, str] = {}
    for package in data.get("package", []) or []:
        if not isinstance(package, dict):
            continue
        name, version = package.get("name"), package.get("version")
        if isinstance(name, str) and isinstance(version, str):
            out[normalize(name)] = version
    return out


def read_lock(worktree: str | Path) -> dict:
    """Parse the worktree's ``uv.lock`` with clear errors."""
    path = as_worktree_path(worktree) / "uv.lock"
    if not path.is_file():
        raise UvError(f"no uv.lock in worktree: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise UvError(f"invalid uv.lock at {path}: {exc}") from exc
    if "requires-python" not in data:
        raise UvError(f"uv.lock at {path} has no requires-python")
    return data


def lock_versions(worktree: str | Path) -> dict[str, str]:
    """Return locked versions for every package in the worktree."""
    path = as_worktree_path(worktree) / "uv.lock"
    if not path.is_file():
        raise UvError(f"no uv.lock in worktree: {path}")
    return versions_from_text(path.read_text(encoding="utf-8"))


def lock_diff(before: str, after: str) -> LockDiff:
    """Compare locked versions and keep the unified text diff as evidence."""
    before_versions = versions_from_text(before)
    after_versions = versions_from_text(after)
    changed: dict[str, tuple[str, str]] = {}
    for key in sorted(before_versions.keys() | after_versions.keys()):
        old, new = before_versions.get(key, ""), after_versions.get(key, "")
        if old != new:
            changed[key] = (old, new)
    text = "\n".join(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile="uv.lock (before)",
            tofile="uv.lock (after)",
            lineterm="",
        )
    )
    return LockDiff(before=before, after=after, changed_versions=changed, text=text)
