"""TDD tests for Task 6: repo inspection, library listing, version selection, direction."""

from __future__ import annotations

import json
import subprocess
import urllib.error
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest

from app.contracts.enums import Direction
from app.gitwork.errors import RepoValidationError
from app.uv.errors import UvError
from app.versions import (
    SelectionConfirmation,
    available_versions,
    check_already_at_target,
    current_version,
    direction,
    inspect_repo,
    list_libraries,
    validate_manual_target,
)

PYPROJECT = """\
[project]
name = "mini"
version = "0.1.0"
description = "mini fixture"
requires-python = ">=3.15"
dependencies = [
    "iniconfig==1.1.1",
    "sqlalchemy[asyncio]>=2.1.9",
]

[project.optional-dependencies]
extra = ["httpx>=0.28.1"]

[dependency-groups]
dev = ["anyio>=4.16.0"]
"""

LOCK = """\
version = 1
revision = 5
requires-python = ">=3.15"

[[package]]
name = "anyio"
version = "4.16.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "httpx"
version = "0.28.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "iniconfig"
version = "1.1.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "mini"
version = "0.1.0"
source = { virtual = "." }

[[package]]
name = "sqlalchemy"
version = "2.1.9"
source = { registry = "https://pypi.org/simple" }
"""


def _git(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], check=False, cwd=str(cwd), capture_output=True, text=True
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A valid git repo on clean `main` with pyproject.toml + uv.lock."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "uv.lock").write_text(LOCK, encoding="utf-8")
    _git("init", cwd=root)
    _git("config", "user.email", "test@test", cwd=root)
    _git("config", "user.name", "Test", cwd=root)
    _git("checkout", "-b", "main", cwd=root)
    _git("add", "pyproject.toml", "uv.lock", cwd=root)
    _git("commit", "-m", "init", cwd=root)
    assert _git("status", "--porcelain", cwd=root).stdout.strip() == ""
    return root


@pytest.fixture
def project(repo: Path) -> Path:
    """Same as `repo` plus a `.venv` with installed dists (for current_version)."""
    site = repo / ".venv" / "lib" / "python3.15" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for name, version in (("iniconfig", "1.1.1"), ("sqlalchemy", "2.1.9")):
        info = site / f"{name}-{version}.dist-info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
            encoding="utf-8",
        )
    return repo


# --- inspect_repo -----------------------------------------------------------


def test_inspect_repo_returns_repo_info(repo: Path) -> None:
    info = inspect_repo(repo)
    assert info.main_branch == "main"
    assert info.current_branch == "main"
    assert info.branches == ("main",)
    assert info.head


def test_inspect_repo_rejects_non_git(tmp_path: Path) -> None:
    not_git = tmp_path / "not_git"
    not_git.mkdir()
    with pytest.raises(RepoValidationError, match="not a git repository"):
        inspect_repo(not_git)


def test_inspect_repo_rejects_dirty(repo: Path) -> None:
    (repo / "dirty.txt").write_text("x", encoding="utf-8")
    with pytest.raises(RepoValidationError, match="clean"):
        inspect_repo(repo)


# --- list_libraries ---------------------------------------------------------


def test_list_libraries_returns_all_declared_names(project: Path) -> None:
    libs = list_libraries(project)
    assert "iniconfig" in libs
    assert "sqlalchemy" in libs
    assert "anyio" in libs
    assert "httpx" in libs


def test_list_libraries_is_sorted_and_deduped(project: Path) -> None:
    libs = list_libraries(project)
    assert libs == sorted(libs)
    assert len(libs) == len(set(libs))


# --- current_version --------------------------------------------------------


def test_current_version_returns_locked_version(project: Path) -> None:
    assert current_version(project, "iniconfig") == "1.1.1"
    assert current_version(project, "sqlalchemy") == "2.1.9"


def test_current_version_rejects_undeclared(project: Path) -> None:
    with pytest.raises(UvError, match="not declared"):
        current_version(project, "requests")


# --- available_versions -----------------------------------------------------


def test_available_versions_uses_pypi_json_and_drops_yanked() -> None:
    payload = {
        "releases": {
            "1.0": [{"yanked": False}],
            "1.1": [{"yanked": True}],
            "1.2": [{"yanked": False}],
        }
    }
    with patch(
        "app.uv.versions.urllib.request.urlopen",
        return_value=BytesIO(json.dumps(payload).encode()),
    ):
        versions = available_versions("packaging")
    assert "1.2" in versions and "1.0" in versions
    assert "1.1" not in versions
    assert versions.cached is False


def test_available_versions_offline_falls_back_flagged(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    wheel = cache / "wheels-v7" / "pypi" / "packaging"
    wheel.mkdir(parents=True)
    (wheel / "25.0-py3-none-any.msgpack").touch()
    with (
        patch.dict("os.environ", {"UV_CACHE_DIR": str(cache)}),
        patch(
            "app.uv.versions.urllib.request.urlopen",
            side_effect=urllib.error.URLError("offline"),
        ),
    ):
        versions = available_versions("packaging")
    assert "25.0" in versions
    assert versions.cached is True


# --- validate_manual_target -------------------------------------------------


def test_validate_manual_target_accepts_valid() -> None:
    name, target = validate_manual_target("iniconfig", "1.2.0")
    assert name == "iniconfig"
    assert target == "1.2.0"


def test_validate_manual_target_normalizes_name() -> None:
    name, _ = validate_manual_target("IniConfig", "1.2.0")
    assert name == "IniConfig"


def test_validate_manual_target_rejects_bad_name() -> None:
    with pytest.raises(UvError, match="invalid dependency name"):
        validate_manual_target("--upgrade", "1.2.0")


def test_validate_manual_target_rejects_bad_version() -> None:
    with pytest.raises(UvError, match="invalid target version"):
        validate_manual_target("iniconfig", "--extra; rm -rf /")


# --- direction --------------------------------------------------------------


def test_direction_upgrade() -> None:
    assert direction("1.0.0", "2.0.0") == Direction.UPGRADE


def test_direction_downgrade() -> None:
    assert direction("2.0.0", "1.0.0") == Direction.DOWNGRADE


def test_direction_same() -> None:
    assert direction("1.1.1", "1.1.1") == Direction.SAME


# --- SelectionConfirmation --------------------------------------------------


def test_selection_confirmation_fields() -> None:
    conf = SelectionConfirmation(
        dep="iniconfig",
        from_version="1.1.1",
        to_version="1.2.0",
        direction=Direction.UPGRADE,
    )
    assert conf.dep == "iniconfig"
    assert conf.from_version == "1.1.1"
    assert conf.to_version == "1.2.0"
    assert conf.direction == Direction.UPGRADE


# --- check_already_at_target ------------------------------------------------


def test_check_already_at_target_true(project: Path) -> None:
    assert check_already_at_target(project, "iniconfig", "1.1.1") is True


def test_check_already_at_target_false(project: Path) -> None:
    assert check_already_at_target(project, "iniconfig", "1.2.0") is False


def test_check_already_at_target_undeclared_returns_false(project: Path) -> None:
    assert check_already_at_target(project, "nonexistent", "1.0.0") is False
