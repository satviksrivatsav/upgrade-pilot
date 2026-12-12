"""TDD tests for the local-only git/worktree manager (Task 4)."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from app.config import Settings
from app.gitwork import (
    GitError,
    RepoLockError,
    RepoValidationError,
    UnsafeOperationError,
    cleanup,
    commit_attempt,
    create_worktree,
    original_tree_untouched,
    repo_lock,
    restore,
    snapshot,
    validate_repo,
)
from app.gitwork.gitcmd import run_git


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        text=True,
        capture_output=True,
    )


@pytest.fixture
def uv_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(tmp_path, "init", "-b", "main", str(repo))
    git(repo, "config", "user.name", "UpgradePilot Tests")
    git(repo, "config", "user.email", "tests@example.invalid")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        'requires-python = ">=3.11"\ndependencies = ["requests>=2.0"]\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text("# demo lock\n", encoding="utf-8")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "initial")
    return repo


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Explicit tmp root keeps every worktree out of the repository under test.
    return Settings(tmp_root=tmp_path / "tmp")


def make_worktree(repo: Path, settings: Settings, run_id: str = "run-1"):
    return create_worktree(
        repo, run_id, "requests", "2.31.0", "2.32.0", settings=settings
    )


# --- validate_repo: Review Focus #1 -------------------------------------------------


def test_validate_repo_accepts_clean_uv_main_repo(uv_repo: Path) -> None:
    info = validate_repo(uv_repo)
    assert info.path == uv_repo.resolve()
    assert info.main_branch == "main"
    assert info.current_branch == "main"
    assert "main" in info.branches
    # head is the validated original checkout, not an abstract ref.
    assert info.head == git(uv_repo, "rev-parse", "HEAD").stdout.strip()


def test_validate_repo_allows_clean_repo_checked_out_on_non_main_branch(uv_repo: Path) -> None:
    git(uv_repo, "checkout", "-q", "-b", "feature")
    (uv_repo / "NEXT.txt").write_text("ahead of main\n", encoding="utf-8")
    git(uv_repo, "add", "-A")
    git(uv_repo, "commit", "-qm", "ahead")
    assert git(uv_repo, "status", "--porcelain").stdout == ""
    info = validate_repo(uv_repo)
    assert info.current_branch == "feature"
    assert info.main_branch == "feature"
    assert set(info.branches) >= {"main", "feature"}


@pytest.mark.parametrize("kind", ["modified", "untracked"])
def test_validate_repo_rejects_dirty_repo(uv_repo: Path, kind: str) -> None:
    if kind == "modified":
        (uv_repo / "README.md").write_text("dirty\n", encoding="utf-8")
    else:
        (uv_repo / "new.txt").write_text("untracked\n", encoding="utf-8")
    with pytest.raises(RepoValidationError, match="clean"):
        validate_repo(uv_repo)


def test_validate_repo_rejects_non_git(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (plain / "uv.lock").write_text("", encoding="utf-8")
    with pytest.raises(RepoValidationError, match="not a git"):
        validate_repo(plain)


def test_validate_repo_accepts_repo_without_main_branch(tmp_path: Path) -> None:
    repo = tmp_path / "no-main"
    repo.mkdir()
    git(tmp_path, "init", "-b", "master", str(repo))
    git(repo, "config", "user.name", "UpgradePilot Tests")
    git(repo, "config", "user.email", "tests@example.invalid")
    (repo / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (repo / "uv.lock").write_text("", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "initial")
    info = validate_repo(repo)
    assert info.current_branch == "master"
    assert info.main_branch == "master"
    assert info.branches == ("master",)


@pytest.mark.parametrize("missing", ["pyproject.toml", "uv.lock"])
def test_validate_repo_rejects_non_uv(uv_repo: Path, missing: str) -> None:
    (uv_repo / missing).unlink()
    with pytest.raises(RepoValidationError, match=missing):
        validate_repo(uv_repo)


def test_validate_repo_rejects_missing_path(tmp_path: Path) -> None:
    with pytest.raises(RepoValidationError, match="does not exist"):
        validate_repo(tmp_path / "absent")


# --- create_worktree ------------------------------------------------------------------


def test_create_worktree_off_main_with_expected_branch(
    uv_repo: Path, settings: Settings
) -> None:
    main_head = git(uv_repo, "rev-parse", "main").stdout.strip()
    wt = make_worktree(uv_repo, settings)
    assert wt.branch == "upgrade-pilot/requests-2.31.0-to-2.32.0-run-1"
    assert wt.run_id == "run-1"
    assert wt.base == "main"
    assert wt.path == (settings.tmp_root / "upgrade-pilot" / "run-1").resolve()
    assert wt.path.is_dir()
    assert wt.commit == main_head
    assert git(wt.path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == wt.branch
    assert git(wt.path, "rev-parse", "HEAD").stdout.strip() == main_head
    assert (wt.path / "README.md").read_text(encoding="utf-8") == "demo\n"


def test_branch_names_are_sanitized(uv_repo: Path, settings: Settings) -> None:
    wt = create_worktree(
        uv_repo, "r42", "@scope/My.Pkg", "1.0.0+rc.1", "2.0.0-beta.1", settings=settings
    )
    assert wt.branch == "upgrade-pilot/scope-My.Pkg-1.0.0-rc.1-to-2.0.0-beta.1-r42"


def test_create_worktree_rejects_unsafe_run_id(
    uv_repo: Path, settings: Settings
) -> None:
    with pytest.raises(ValueError, match="run_id"):
        create_worktree(uv_repo, "../escape", "requests", "1", "2", settings=settings)
    assert not (settings.tmp_root / "upgrade-pilot" / "escape").exists()


def test_create_worktree_rejects_duplicate_branch(
    uv_repo: Path, settings: Settings
) -> None:
    make_worktree(uv_repo, settings)
    with pytest.raises(RuntimeError, match="already exists"):
        make_worktree(uv_repo, settings)


def test_create_worktree_rejects_dirty_main(uv_repo: Path, settings: Settings) -> None:
    (uv_repo / "README.md").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(RepoValidationError, match="clean"):
        make_worktree(uv_repo, settings)


def test_branch_name_rejects_unusable_dep(uv_repo: Path, settings: Settings) -> None:
    with pytest.raises(ValueError, match="dep"):
        create_worktree(uv_repo, "run-x", "!!!", "1", "2", settings=settings)


@pytest.mark.parametrize(
    "run_id", ["foo.lock", "foo.", "foo-", "foo..bar", ".hidden", "bad/id"]
)
def test_create_worktree_rejects_invalid_git_ref_run_id(
    uv_repo: Path, settings: Settings, run_id: str
) -> None:
    with pytest.raises(ValueError, match="run_id"):
        create_worktree(uv_repo, run_id, "requests", "1", "2", settings=settings)


@pytest.mark.parametrize(
    "base", ["--force", "-b", "--no-track", "origin/main", "HEAD", "../main"]
)
def test_create_worktree_rejects_unsafe_base(
    uv_repo: Path, settings: Settings, base: str
) -> None:
    with pytest.raises(RuntimeError, match="base"):
        create_worktree(
            uv_repo, "run-base", "requests", "1", "2", base=base, settings=settings
        )
    assert not (settings.tmp_root / "upgrade-pilot" / "run-base").exists()
    assert git(uv_repo, "status", "--porcelain").stdout == ""


def test_create_worktree_accepts_local_commit_sha_base(
    uv_repo: Path, settings: Settings
) -> None:
    sha = git(uv_repo, "rev-parse", "main").stdout.strip()
    wt = create_worktree(
        uv_repo, "run-sha", "requests", "1", "2", base=sha, settings=settings
    )
    assert wt.base == sha
    assert wt.commit == sha
    assert git(wt.path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == wt.branch

def test_create_worktree_off_selected_non_main_branch(
    uv_repo: Path, settings: Settings
) -> None:
    git(uv_repo, "checkout", "-b", "feature")
    (uv_repo / "README.md").write_text("feature\n", encoding="utf-8")
    git(uv_repo, "add", "-A")
    git(uv_repo, "commit", "-m", "feature")
    feature_head = git(uv_repo, "rev-parse", "feature").stdout.strip()
    wt = create_worktree(
        uv_repo, "run-feat", "requests", "1", "2", base="feature", settings=settings
    )
    assert wt.base == "feature"
    assert wt.commit == feature_head
    assert git(wt.path, "rev-parse", "HEAD").stdout.strip() == feature_head



@pytest.mark.parametrize(
    "verb", ["push", "fetch", "pull", "clone", "remote", "merge", "rebase"]
)
def test_run_git_blocks_remote_subcommands(uv_repo: Path, verb: str) -> None:
    with (
        patch("app.gitwork.gitcmd.subprocess.run") as mocked,
        pytest.raises(GitError, match="not allowed"),
    ):
        run_git(uv_repo, verb, "origin", "main")
    mocked.assert_not_called()


def test_default_tmp_root_is_outside_any_repo(
    uv_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TMP_ROOT", raising=False)
    root = Settings().tmp_root
    assert root.is_absolute()
    assert root.name == "upgrade-pilot-tmp"
    assert not root.is_relative_to(uv_repo)


def test_create_worktree_rejects_tmp_root_inside_repo(uv_repo: Path) -> None:
    inside_repo = Settings(tmp_root=uv_repo / ".upgrade-pilot" / "tmp")
    with pytest.raises(UnsafeOperationError, match="outside the original repository"):
        create_worktree(
            uv_repo, "run-inside", "requests", "1", "2", settings=inside_repo
        )
    assert git(uv_repo, "status", "--porcelain").stdout == ""


def test_original_tree_untouched_after_create(
    uv_repo: Path, settings: Settings
) -> None:
    before_head = git(uv_repo, "rev-parse", "HEAD").stdout.strip()
    assert original_tree_untouched(uv_repo) is True
    wt = make_worktree(uv_repo, settings)
    assert original_tree_untouched(wt.repo) is True
    assert git(uv_repo, "rev-parse", "HEAD").stdout.strip() == before_head
    assert git(uv_repo, "status", "--porcelain").stdout == ""

    commit_attempt(wt, "attempt")
    assert original_tree_untouched(uv_repo) is True
    assert git(uv_repo, "rev-parse", "main").stdout.strip() == before_head


# --- no remote operations -------------------------------------------------------------


def test_no_push_fetch_or_remote_ops(uv_repo: Path, settings: Settings) -> None:
    calls: list[list[str]] = []
    real_run = subprocess.run

    def recording_run(cmd: object, *args: object, **kwargs: object):
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            calls.append([str(part) for part in cmd])
        return real_run(cmd, *args, **kwargs)  # type: ignore[arg-type]

    with patch("app.gitwork.gitcmd.subprocess.run", side_effect=recording_run):
        wt = make_worktree(uv_repo, settings)
        commit_attempt(wt, "no push")
        cleanup(wt.run_id, wt.repo, settings=settings)

    assert calls, "expected git subprocess calls"
    assert any("worktree" in call and "add" in call for call in calls)
    forbidden = {"push", "fetch", "pull", "clone", "merge", "rebase", "remote"}
    assert not [call for call in calls if forbidden.intersection(call[2:])], (
        f"remote operation attempted: {calls!r}"
    )


# --- snapshot / restore / commit ------------------------------------------------------


def test_commit_attempt_allows_empty_and_returns_sha(
    uv_repo: Path, settings: Settings
) -> None:
    wt = make_worktree(uv_repo, settings)
    (wt.path / "README.md").write_text("migrated\n", encoding="utf-8")
    first = commit_attempt(wt, "attempt 1")
    assert len(first) == 40
    assert git(wt.path, "log", "-1", "--format=%s").stdout.strip() == "attempt 1"
    assert git(wt.path, "status", "--porcelain").stdout == ""

    second = commit_attempt(wt, "attempt 2")
    assert second != first
    assert git(wt.path, "rev-parse", "HEAD~1").stdout.strip() == first
    assert git(wt.path, "log", "-1", "--format=%s").stdout.strip() == "attempt 2"


def test_snapshot_restore_rolls_back_and_reports_changes(
    uv_repo: Path, settings: Settings
) -> None:
    wt = make_worktree(uv_repo, settings)
    snap = snapshot(wt)
    assert snap.commit == wt.commit

    (wt.path / "README.md").write_text("broken attempt\n", encoding="utf-8")
    dropped = commit_attempt(wt, "failed attempt")
    (wt.path / "scratch.txt").write_text("temp\n", encoding="utf-8")

    result = restore(wt, snap)
    assert result.before == dropped
    assert result.after == snap.commit
    assert result.changed is True
    assert dropped in result.discarded_commits
    assert any("scratch.txt" in item for item in result.dirty_paths)
    assert git(wt.path, "rev-parse", "HEAD").stdout.strip() == snap.commit
    assert git(wt.path, "status", "--porcelain").stdout == ""
    assert not (wt.path / "scratch.txt").exists()
    assert (wt.path / "README.md").read_text(encoding="utf-8") == "demo\n"


def test_restore_dirty_snapshot_requires_explicit_force(
    uv_repo: Path, settings: Settings
) -> None:
    wt = make_worktree(uv_repo, settings)
    (wt.path / "README.md").write_text("uncommitted\n", encoding="utf-8")
    snap = snapshot(wt)
    assert any("README.md" in item for item in snap.dirty)

    with pytest.raises(UnsafeOperationError, match="uncommitted"):
        restore(wt, snap)
    # Refusing must not destroy the uncommitted content.
    assert (wt.path / "README.md").read_text(encoding="utf-8") == "uncommitted\n"

    result = restore(wt, snap, force=True)
    assert result.changed is True
    assert git(wt.path, "rev-parse", "HEAD").stdout.strip() == snap.commit
    assert any("README.md" in item for item in result.dirty_paths)
    assert any("README.md" in item for item in result.dirty_at_snapshot)
    assert (wt.path / "README.md").read_text(encoding="utf-8") == "demo\n"


def test_restore_noop_reports_no_change(uv_repo: Path, settings: Settings) -> None:
    wt = make_worktree(uv_repo, settings)
    result = restore(wt, snapshot(wt))
    assert result.changed is False
    assert result.discarded_commits == ()
    assert result.dirty_paths == ()


def test_restore_rejects_foreign_snapshot(uv_repo: Path, settings: Settings) -> None:
    first = make_worktree(uv_repo, settings, "run-a")
    second = make_worktree(uv_repo, settings, "run-b")
    with pytest.raises(UnsafeOperationError, match="worktree"):
        restore(second, snapshot(first))


# --- cleanup and per-repo lock --------------------------------------------------------


def test_cleanup_removes_worktree_and_keeps_branch(
    uv_repo: Path, settings: Settings
) -> None:
    wt = make_worktree(uv_repo, settings)
    commit_attempt(wt, "keep for review")
    result = cleanup(wt.run_id, uv_repo, settings=settings)
    assert result.branch == wt.branch
    assert result.branch_removed is False
    assert not wt.path.exists()
    assert (
        git(
            uv_repo, "show-ref", "--verify", "--quiet", f"refs/heads/{wt.branch}"
        ).returncode
        == 0
    )
    assert wt.branch not in git(uv_repo, "worktree", "list", "--porcelain").stdout


def test_cleanup_can_remove_branch_on_request(
    uv_repo: Path, settings: Settings
) -> None:
    wt = make_worktree(uv_repo, settings)
    result = cleanup(wt.run_id, uv_repo, settings=settings, remove_branch=True)
    assert result.branch_removed is True
    assert (
        git(
            uv_repo,
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{wt.branch}",
            check=False,
        ).returncode
        != 0
    )


def test_cleanup_rejects_unregistered_or_unsafe_run(
    uv_repo: Path, settings: Settings
) -> None:
    with pytest.raises(ValueError, match="run_id"):
        cleanup("../escape", uv_repo, settings=settings)
    with pytest.raises(UnsafeOperationError, match="worktree"):
        cleanup("never-created", uv_repo, settings=settings)


def test_cleanup_rejects_dirty_worktree(uv_repo: Path, settings: Settings) -> None:
    wt = make_worktree(uv_repo, settings)
    (wt.path / "scratch.txt").write_text("untracked\n", encoding="utf-8")
    with pytest.raises(UnsafeOperationError, match="uncommitted or untracked"):
        cleanup(wt.run_id, uv_repo, settings=settings)
    assert wt.path.is_dir()


def test_repo_lock_rejects_concurrent_holder(uv_repo: Path) -> None:
    outcomes: list[str] = []

    def concurrent_attempt() -> None:
        try:
            with repo_lock(uv_repo):
                outcomes.append("acquired")
        except RepoLockError:
            outcomes.append("rejected")

    with repo_lock(uv_repo) as lock_path:
        assert lock_path == uv_repo / ".git" / "upgrade-pilot.lock"
        thread = threading.Thread(target=concurrent_attempt)
        thread.start()
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert outcomes == ["rejected"]


def test_create_worktree_under_outer_repo_lock(
    uv_repo: Path, settings: Settings
) -> None:
    with repo_lock(uv_repo):
        wt = make_worktree(uv_repo, settings)
    assert wt.path.is_dir()
