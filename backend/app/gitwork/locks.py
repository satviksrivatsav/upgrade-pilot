"""Non-blocking per-repository file lock shared by CLI and API callers."""

from __future__ import annotations

import fcntl
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.gitwork import gitcmd
from app.gitwork.errors import RepoLockError
from app.gitwork.models import RepoInfo

# Re-entrancy is scoped to one thread: an outer lock held by the orchestrator
# stays compatible with create_worktree()'s own internal lock, while a second
# thread or process is still rejected by flock.
_held: threading.local = threading.local()


@contextmanager
def repo_lock(repo_path: str | Path | RepoInfo) -> Iterator[Path]:
    """Lock ``<repo>/.git/upgrade-pilot.lock``; raise if another run holds it."""
    path = gitcmd.as_repo_path(repo_path)
    lock_path = gitcmd.git_common_dir(path) / "upgrade-pilot.lock"
    key = str(lock_path)
    held: set[str] = getattr(_held, "paths", None) or set()
    if key in held:
        yield lock_path
        return

    lock_file = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError as exc:
            raise RepoLockError(
                f"repo {path} is already locked by another run ({lock_path})"
            ) from exc
        held.add(key)
        _held.paths = held
        yield lock_path
    finally:
        if acquired:
            held.discard(key)
            fcntl.flock(lock_file, fcntl.LOCK_UN)
        os.close(lock_file)
