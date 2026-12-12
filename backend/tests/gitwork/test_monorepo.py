"""TDD tests for monorepo sub-repo discovery + validation (Task 1).

Covers: find_sub_repo (bounded immediate-subdirectory search for pyproject.toml
+ uv.lock, error on multiple candidates) and validate_monorepo (root git resolve,
sub-repo discovery, sub-repo clean-tree/branches/uv validation).
No network; tmp_path fixtures only.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.gitwork.errors import RepoValidationError
from app.gitwork.validate import find_sub_repo, validate_monorepo


def _git(
    repo: Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        text=True,
        capture_output=True,
    )


def make_repo(tmp_path: Path, name: str, uv: bool = False) -> Path:
    """Init a git repo at ``tmp_path/name``; optionally uv-managed."""
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    if uv:
        (repo / "pyproject.toml").write_text(
            '[project]\nname = "fixture"\nversion = "0.0.0"\n',
            encoding="utf-8",
        )
        (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
        (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def make_monorepo(tmp_path: Path, subdirs_uv: list[str] | None = None) -> Path:
    """A git root (NOT uv-managed) with optional uv-managed immediate subdirs."""
    if subdirs_uv is None:
        subdirs_uv = ["backend"]
    root = tmp_path / "mono"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    (root / "README.md").write_text("# mono\n", encoding="utf-8")
    for sub in subdirs_uv:
        d = root / sub
        d.mkdir()
        (d / "pyproject.toml").write_text(
            f'[project]\nname = "{sub}"\nversion = "0.0.0"\n', encoding="utf-8"
        )
        (d / "uv.lock").write_text("version = 1\n", encoding="utf-8")
        (d / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "init")
    return root


# --- find_sub_repo ---------------------------------------------------------


def test_find_sub_repo_finds_pyproject_and_uv_lock(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=["backend"])
    found = find_sub_repo(root)
    assert found is not None
    assert found == root / "backend"
    assert (found / "pyproject.toml").is_file()
    assert (found / "uv.lock").is_file()


def test_find_sub_repo_none_when_no_candidate(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=[])
    # a plain non-uv subdir does not count
    (root / "docs").mkdir()
    (root / "docs" / "readme.md").write_text("hi\n", encoding="utf-8")
    assert find_sub_repo(root) is None


def test_find_sub_repo_errors_on_multiple_candidates(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=["backend", "python"])
    with pytest.raises(RepoValidationError, match="multiple uv-managed sub-repos"):
        find_sub_repo(root)


# --- validate_monorepo (mono_repo=False stays validate_repo behaviour) ----


def test_validate_repo_unchanged_when_mono_false(tmp_path: Path) -> None:
    uv_root = make_repo(tmp_path, "uvroot", uv=True)
    info = validate_monorepo(uv_root, mono_repo=False)
    assert info.path == uv_root.resolve()
    assert "main" in info.branches


def test_validate_monorepo_returns_subrepo_path(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=["backend"])
    info = validate_monorepo(root, mono_repo=True)
    assert info.path == (root / "backend").resolve()
    assert "main" in info.branches
    assert info.current_branch == "main"


def test_validate_monorepo_dirty_subrepo_rejected(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=["backend"])
    (root / "backend" / "app.py").write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(RepoValidationError, match="clean working tree"):
        validate_monorepo(root, mono_repo=True)


def test_validate_monorepo_no_sub_repo_rejected(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=[])
    with pytest.raises(RepoValidationError, match="no uv-managed python sub-repo"):
        validate_monorepo(root, mono_repo=True)


def test_validate_monorepo_missing_uv_lock_rejected(tmp_path: Path) -> None:
    root = make_monorepo(tmp_path, subdirs_uv=[])
    d = root / "backend"
    d.mkdir()
    (d / "pyproject.toml").write_text(
        '[project]\nname = "backend"\nversion = "0.0.0"\n', encoding="utf-8"
    )
    # deliberately no uv.lock
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "add backend pyproject only")
    with pytest.raises(RepoValidationError, match="no uv-managed python sub-repo"):
        validate_monorepo(root, mono_repo=True)
