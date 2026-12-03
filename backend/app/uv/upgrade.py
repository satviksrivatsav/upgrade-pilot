"""One-dependency upgrade: controlled lock refresh, clean sync, verified result."""

from __future__ import annotations

import shutil
from pathlib import Path

from app.uv.command import as_worktree_path, run
from app.uv.errors import UvError
from app.uv.lockfile import lock_diff, versions_from_text
from app.uv.models import PinPolicy, PythonState, SyncResult, UpgradeResult
from app.uv.names import normalize, require_name, require_version
from app.uv.pyproject import pin_policy, python_state, read_pyproject, replace_pin
from app.uv.versions import installed_version


def preserve_python(
    worktree: str | Path, expected: PythonState | None = None
) -> PythonState:
    """Snapshot python config, or assert it is unchanged since a prior snapshot."""
    current = python_state(as_worktree_path(worktree))
    if expected is not None and current != expected:
        raise UvError(
            f"python configuration changed unexpectedly: {expected} -> {current}"
        )
    return current


def preserve_pin_policy(
    worktree: str | Path,
    dep: str,
    before: PinPolicy | str,
    after: PinPolicy | str,
) -> PinPolicy:
    """Refuse to change how ``dep`` is declared (exact pin vs floor)."""
    old = (
        before
        if isinstance(before, PinPolicy)
        else pin_policy(worktree, dep, text=before)
    )
    new = (
        after if isinstance(after, PinPolicy) else pin_policy(worktree, dep, text=after)
    )
    if old.style != new.style:
        raise UvError(f"pin policy for {dep} changed from {old.style} to {new.style}")
    if new.style == "pinned" and (
        not new.specifier.startswith("==") or "*" in new.specifier
    ):
        raise UvError(
            f"pin policy for {dep} is no longer an exact pin: {new.specifier!r}"
        )
    if new.style == "floor" and new.specifier != old.specifier:
        raise UvError(
            f"floor specifier for {dep} changed: {old.specifier} -> {new.specifier}"
        )
    return new


def sync(worktree: str | Path) -> SyncResult:
    """Discard any existing ``.venv``, then run a clean ``uv sync``."""
    wt = as_worktree_path(worktree)
    venv = wt / ".venv"
    recreated = venv.exists()
    if recreated:
        if venv.is_symlink() or not venv.is_dir():
            raise UvError(f"unexpected .venv entry at {venv}; refusing to delete it")
        shutil.rmtree(venv)
    result = run(wt, "sync")
    if not venv.is_dir():
        raise UvError(f"uv sync did not create a .venv at {venv}")
    return SyncResult(
        worktree=wt, venv=venv, env_recreated=recreated, stdout=result.stdout
    )


def upgrade_package(worktree: str | Path, dep: str, target: str) -> UpgradeResult:
    """Upgrade exactly ``dep`` to ``target`` and prove it, or raise ``UvError``."""
    wt = as_worktree_path(worktree)
    name = require_name(dep)
    version = require_version(target)
    key = normalize(name)
    pyproject = wt / "pyproject.toml"
    lock = wt / "uv.lock"
    if not lock.is_file():
        raise UvError(f"no uv.lock in worktree: {lock}")
    before_text = read_pyproject(wt)[1]
    before_lock = lock.read_text(encoding="utf-8")
    before_versions = versions_from_text(before_lock)
    from_version = before_versions.get(key)
    if from_version is None:
        raise UvError(f"{name} has no entry in uv.lock")
    if from_version == version:
        raise UvError(
            f"{name} is already at {version}; refusing a silent no-op upgrade"
        )

    before_python = preserve_python(wt)
    before_policy = pin_policy(wt, name, text=before_text)
    if before_policy.style == "pinned":
        after_text = replace_pin(before_text, name, version)
        pyproject.write_text(after_text, encoding="utf-8")
    else:
        after_text = before_text

    run(wt, "lock", "--upgrade-package", f"{name}=={version}")
    after_lock = lock.read_text(encoding="utf-8")
    diff = lock_diff(before_lock, after_lock)
    # A target version may add/drop its own transitive dependencies. What must not
    # happen is changing an already-pinned version of an unrelated package.
    unrelated = {
        k: v for k, v in diff.changed_versions.items() if k != key and v[0] and v[1]
    }
    if unrelated:
        raise UvError(f"upgrade would re-resolve unrelated packages: {unrelated}")
    locked_target = diff.changed_versions.get(key, (from_version, from_version))[1]
    if locked_target != version:
        raise UvError(
            f"uv.lock did not record {name}=={version}: found {locked_target!r}"
        )
    preserve_python(wt, before_python)
    after_policy = preserve_pin_policy(wt, name, before_policy, pin_policy(wt, name))

    sync_result = sync(wt)
    installed = installed_version(wt, name)
    if installed != version:
        raise UvError(
            f"{name} is not installed at target {version} after sync (found {installed!r})"
        )

    changed: list[str] = []
    if after_text != before_text:
        changed.append("pyproject.toml")
    if after_lock != before_lock:
        changed.append("uv.lock")
    if python_state(wt).python_version_file != before_python.python_version_file:
        changed.append(".python-version")
    return UpgradeResult(
        worktree=wt,
        dependency=name,
        from_version=from_version,
        to_version=version,
        installed_version=installed,
        changed_files=tuple(changed),
        lock_diff=diff,
        pin_policy=after_policy,
        python=before_python,
        sync=sync_result,
    )
