"""Safe, deterministic run ids and git ref names (no traversal, no injection)."""

from __future__ import annotations

import re

_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_DASHES = re.compile(r"-+")
_DOTS = re.compile(r"\.{2,}")


def validate_run_id(run_id: str) -> str:
    """Require a single safe path segment; no ``..``, slashes or git metachars."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id) or ".." in run_id:
        raise ValueError(f"invalid run_id for git worktree: {run_id!r}")
    return run_id


def sanitize(value: str, label: str) -> str:
    """Fold arbitrary dependency/version text into one safe ref component."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string, got {value!r}")
    cleaned = _UNSAFE.sub("-", value.strip())
    cleaned = _DASHES.sub("-", cleaned)
    cleaned = _DOTS.sub(".", cleaned)
    cleaned = cleaned.strip("-.")
    if not cleaned:
        raise ValueError(f"{label} has no usable characters: {value!r}")
    return cleaned


def branch_name(run_id: str, dep: str, from_version: str, to_version: str) -> str:
    """Build ``upgrade-pilot/<dep>-<from>-to-<to>-<runid>``."""
    parts = (
        sanitize(dep, "dep"),
        sanitize(from_version, "from_version"),
        sanitize(to_version, "to_version"),
        validate_run_id(run_id),
    )
    branch = f"upgrade-pilot/{parts[0]}-{parts[1]}-to-{parts[2]}-{parts[3]}"
    if len(branch) > 250:
        raise ValueError(f"branch name too long: {branch!r}")
    return branch
