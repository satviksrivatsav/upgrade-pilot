"""TDD tests for the uv layer (Task 5): tiny fixture project, offline + network."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest

from app.uv import (
    Dependency,
    UvError,
    list_available_versions,
    list_dependencies,
    lock_versions,
    pin_policy,
    preserve_pin_policy,
    preserve_python,
    python_state,
    read_current_version,
    sync,
    upgrade_package,
    uv_version,
)
from app.uv.command import run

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


def fake_dist(project: Path, name: str, version: str) -> None:
    site = project / ".venv" / "lib" / "python3.15" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for old in site.glob(f"{name}-*.dist-info"):
        import shutil

        shutil.rmtree(old)
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8"
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    wt = tmp_path / "mini"
    wt.mkdir()
    (wt / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (wt / "uv.lock").write_text(LOCK, encoding="utf-8")
    (wt / ".python-version").write_text("3.15\n", encoding="utf-8")
    fake_dist(wt, "iniconfig", "1.1.1")
    fake_dist(wt, "sqlalchemy", "2.1.9")
    return wt


def fake_uv(
    project: Path,
    *,
    lock_changes: dict[str, str] | None = None,
    installs: dict[str, str] | None = None,
    python_file: str | None = None,
):
    """Offline stand-in for uv: rewrite named lock versions and installed metadata."""

    calls: list[tuple[str, ...]] = []

    def _run(
        worktree: Path, *args: str, **_: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append(tuple(args))
        if args[0] == "lock":
            text = (project / "uv.lock").read_text(encoding="utf-8")
            for old, new in (lock_changes or {}).items():
                text = text.replace(f'version = "{old}"', f'version = "{new}"')
            (project / "uv.lock").write_text(text, encoding="utf-8")
            if python_file is not None:
                (project / ".python-version").write_text(python_file, encoding="utf-8")
        elif args[0] == "sync":
            (project / ".venv").mkdir(exist_ok=True)
            for name, version in (installs or {}).items():
                fake_dist(project, name, version)
        return subprocess.CompletedProcess(["uv", *args], 0, "ok\n", "")

    return _run, calls


# --- read_current_version ---------------------------------------------------------


def test_read_current_version_validates_manifest_lock_and_installed(
    project: Path,
) -> None:
    assert read_current_version(project, "iniconfig") == "1.1.1"
    # a floor specifier resolves to the locked version, not the floor.
    assert read_current_version(project, "sqlalchemy") == "2.1.9"


def test_read_current_version_rejects_undeclared_dependency(project: Path) -> None:
    with pytest.raises(UvError, match="not declared"):
        read_current_version(project, "requests")


def test_read_current_version_rejects_lock_outside_specifier(project: Path) -> None:
    lock = (project / "uv.lock").read_text(encoding="utf-8")
    (project / "uv.lock").write_text(
        lock.replace('version = "1.1.1"', 'version = "2.0.0"'), encoding="utf-8"
    )
    with pytest.raises(UvError, match="does not satisfy|pin"):
        read_current_version(project, "iniconfig")


def test_read_current_version_rejects_installed_mismatch(project: Path) -> None:
    fake_dist(project, "iniconfig", "1.0.0")
    with pytest.raises(UvError, match="installed"):
        read_current_version(project, "iniconfig")


def test_read_current_version_rejects_missing_venv(project: Path) -> None:
    import shutil

    shutil.rmtree(project / ".venv")
    with pytest.raises(UvError, match="sync"):
        read_current_version(project, "iniconfig")


# --- list_dependencies ------------------------------------------------------------


def test_list_dependencies_covers_runtime_groups_extras_and_target_flag(
    project: Path,
) -> None:
    deps = list_dependencies(project, targets={"iniconfig": "1.1.1"})
    by_name = {(d.name, d.group): d for d in deps}
    assert isinstance(by_name[("iniconfig", "runtime")], Dependency)
    assert by_name[("iniconfig", "runtime")].version == "1.1.1"
    assert by_name[("iniconfig", "runtime")].specifier == "==1.1.1"
    assert by_name[("iniconfig", "runtime")].already_at_target is True
    assert by_name[("sqlalchemy", "runtime")].extras == ("asyncio",)
    assert by_name[("sqlalchemy", "runtime")].already_at_target is False
    assert by_name[("anyio", "dev")].version == "4.16.0"
    assert by_name[("httpx", "extra:extra")].version == "0.28.1"


# --- list_available_versions ------------------------------------------------------


def test_list_available_versions_uses_configured_index_and_drops_yanked() -> None:
    payload = {
        "releases": {
            "1.0": [{"yanked": False}],
            "1.1": [{"yanked": True}],
            "1.2": [{"yanked": False}],
        }
    }
    with patch(
        "app.uv.versions.urllib.request.urlopen",
        return_value=io.BytesIO(json.dumps(payload).encode()),
    ) as urlopen:
        versions = list_available_versions("packaging")
    assert "1.2" in versions and "1.0" in versions
    assert "1.1" not in versions
    assert versions.cached is False
    assert urlopen.call_args.args[0] == "https://pypi.org/pypi/packaging/json"


def test_list_available_versions_reads_custom_simple_index() -> None:
    html = (
        '<a href="https://idx.invalid/p/foo-1.0.tar.gz#sha256=aa">foo-1.0.tar.gz</a>'
        '<a href="https://idx.invalid/p/foo-1.1-py3-none-any.whl" data-yanked="">1.1</a>'
        '<a href="https://idx.invalid/p/foo-1.2-py3-none-any.whl">1.2</a>'
    )
    with patch(
        "app.uv.versions.urllib.request.urlopen",
        return_value=io.BytesIO(html.encode()),
    ):
        versions = list_available_versions(
            "Foo_Bar", index="https://idx.invalid/simple/"
        )
    assert "1.0" in versions and "1.2" in versions
    assert "1.1" not in versions
    assert versions.cached is False


def test_list_available_versions_offline_falls_back_flagged(
    project: Path, tmp_path: Path
) -> None:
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
        versions = list_available_versions("packaging", worktree=project)
    assert "25.0" in versions
    assert versions.cached is True
    assert versions.index


# --- run / uv_version / sync ------------------------------------------------------


def test_run_is_argv_based_and_scoped_to_worktree(project: Path) -> None:
    with patch("app.uv.command.subprocess.run") as subprocess_run:
        subprocess_run.return_value = subprocess.CompletedProcess(
            ["uv"], 0, "uv 9\n", ""
        )
        assert uv_version() == "uv 9"
        run(project, "sync")
    first, second = subprocess_run.call_args_list
    assert first.args[0] == ["uv", "--version"]
    assert first.kwargs.get("cwd") is None
    assert second.args[0] == ["uv", "sync"]
    assert second.kwargs["cwd"] == str(project)
    assert "shell" not in second.kwargs


def test_sync_recreates_clean_venv(project: Path) -> None:
    fake, calls = fake_uv(project, installs={"iniconfig": "1.1.1"})
    with patch("app.uv.upgrade.run", fake):
        result = sync(project)
    assert calls == [("sync",)]
    assert result.env_recreated is True
    assert (project / ".venv").is_dir()
    assert read_current_version(project, "iniconfig") == "1.1.1"


# --- upgrade_package (offline, mocked uv) -----------------------------------------


def test_upgrade_pinned_preserves_policy_python_and_only_named_dep(
    project: Path,
) -> None:
    fake, calls = fake_uv(
        project,
        lock_changes={"1.1.1": "1.2.0"},
        installs={"iniconfig": "1.2.0"},
    )
    with patch("app.uv.upgrade.run", fake):
        result = upgrade_package(project, "iniconfig", "1.2.0")
    assert calls == [("lock", "--upgrade-package", "iniconfig==1.2.0"), ("sync",)]
    assert "iniconfig==1.2.0" in (project / "pyproject.toml").read_text()
    assert "sqlalchemy[asyncio]>=2.1.9" in (project / "pyproject.toml").read_text()
    assert lock_versions(project)["anyio"] == "4.16.0"
    assert lock_versions(project)["iniconfig"] == "1.2.0"
    assert set(result.lock_diff.changed_versions) == {"iniconfig"}
    assert '-version = "1.1.1"' in result.lock_diff.text
    assert result.python.requires_python == ">=3.15"
    assert (project / ".python-version").read_text() == "3.15\n"
    assert result.pin_policy.style == "pinned"
    assert result.installed_version == "1.2.0"
    assert "pyproject.toml" in result.changed_files
    assert "uv.lock" in result.changed_files
    assert ".python-version" not in result.changed_files


def test_upgrade_floor_specifier_keeps_pyproject_untouched(project: Path) -> None:
    before = (project / "pyproject.toml").read_text(encoding="utf-8")
    fake, _ = fake_uv(
        project,
        lock_changes={"2.1.9": "2.1.10"},
        installs={"sqlalchemy": "2.1.10"},
    )
    with patch("app.uv.upgrade.run", fake):
        result = upgrade_package(project, "sqlalchemy", "2.1.10")
    assert (project / "pyproject.toml").read_text(encoding="utf-8") == before
    assert result.pin_policy.style == "floor"
    assert result.installed_version == "2.1.10"
    assert "pyproject.toml" not in result.changed_files


def test_upgrade_refuses_unrelated_lock_changes(project: Path) -> None:
    fake, _ = fake_uv(
        project,
        lock_changes={"1.1.1": "1.2.0", "4.16.0": "4.17.0"},
        installs={"iniconfig": "1.2.0"},
    )
    with patch("app.uv.upgrade.run", fake), pytest.raises(UvError, match="unrelated"):
        upgrade_package(project, "iniconfig", "1.2.0")


def test_upgrade_refuses_unrelated_lock_removal(project: Path) -> None:
    """A target may add its own transitive deps, but cannot drop unrelated pins."""
    fake, _ = fake_uv(
        project,
        lock_changes={"1.1.1": "1.2.0"},
        installs={"iniconfig": "1.2.0"},
    )

    def removing_uv(worktree, *args, check=True, env=None):
        result = fake(worktree, *args, check=check, env=env)
        if args[:1] == ("lock",):
            lock = project / "uv.lock"
            text = lock.read_text(encoding="utf-8")
            lock.write_text(
                text.replace('name = "anyio"', 'name = "removed-anyio"'),
                encoding="utf-8",
            )
        return result

    with (
        patch("app.uv.upgrade.run", removing_uv),
        pytest.raises(UvError, match="unrelated"),
    ):
        upgrade_package(project, "iniconfig", "1.2.0")


def test_upgrade_refuses_python_file_change(project: Path) -> None:
    fake, _ = fake_uv(
        project,
        lock_changes={"1.1.1": "1.2.0"},
        installs={"iniconfig": "1.2.0"},
        python_file="3.14\n",
    )
    with patch("app.uv.upgrade.run", fake), pytest.raises(UvError, match="python"):
        upgrade_package(project, "iniconfig", "1.2.0")


def test_upgrade_refuses_when_target_not_installed(project: Path) -> None:
    fake, _ = fake_uv(project, lock_changes={"1.1.1": "1.2.0"})
    with patch("app.uv.upgrade.run", fake), pytest.raises(UvError, match="installed"):
        upgrade_package(project, "iniconfig", "1.2.0")


def test_list_available_versions_uses_index_from_pyproject(project: Path) -> None:
    manifest = (project / "pyproject.toml").read_text(encoding="utf-8")
    (project / "pyproject.toml").write_text(
        manifest
        + '\n[[tool.uv.index]]\nname = "private"\n'
        + 'url = "https://idx.invalid/simple/"\ndefault = true\n',
        encoding="utf-8",
    )
    html = '<a href="https://idx.invalid/p/iniconfig-1.2.0.tar.gz">1.2.0</a>'
    with patch(
        "app.uv.versions.urllib.request.urlopen",
        return_value=io.BytesIO(html.encode()),
    ) as urlopen:
        versions = list_available_versions("iniconfig", worktree=project)
    assert "1.2.0" in versions
    assert urlopen.call_args.args[0] == "https://idx.invalid/simple/iniconfig/"


def test_upgrade_rejects_injection_style_arguments(project: Path) -> None:
    with pytest.raises(UvError, match="invalid dependency name"):
        upgrade_package(project, "--upgrade", "1.2.0")
    with pytest.raises(UvError, match="invalid target version"):
        upgrade_package(project, "iniconfig", "--extra; rm -rf /")


def test_preserve_guards_and_pin_policy(project: Path) -> None:
    before = python_state(project)
    assert preserve_python(project, before) == before
    (project / ".python-version").write_text("3.14\n", encoding="utf-8")
    with pytest.raises(UvError, match="python"):
        preserve_python(project, before)
    pinned = pin_policy(project, "iniconfig")
    assert pinned.style == "pinned"
    with pytest.raises(UvError, match="pin policy"):
        preserve_pin_policy(
            project, "iniconfig", pinned, pin_policy(project, "sqlalchemy")
        )


# --- network-tagged integration with real uv --------------------------------------


def _index_reachable() -> bool:
    try:
        with urllib.request.urlopen("https://pypi.org/simple/", timeout=8):
            return True
    except urllib.error.URLError, TimeoutError, OSError:
        return False


network = pytest.mark.skipif(
    not _index_reachable(), reason="configured index unreachable"
)


@network
@pytest.mark.network
def test_upgrade_package_real_uv_end_to_end(tmp_path: Path) -> None:
    project = tmp_path / "real"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "real"\nversion = "0.1.0"\n'
        'requires-python = ">=3.15"\n'
        'dependencies = ["iniconfig==1.1.1", "packaging==24.2"]\n',
        encoding="utf-8",
    )
    (project / ".python-version").write_text("3.15\n", encoding="utf-8")
    sync(project)
    assert read_current_version(project, "packaging") == "24.2"
    python_before = python_state(project)
    result = upgrade_package(project, "packaging", "25.0")
    assert result.installed_version == "25.0"
    assert read_current_version(project, "packaging") == "25.0"
    assert set(result.lock_diff.changed_versions) == {"packaging"}
    assert preserve_python(project, python_before) == python_before
    assert result.pin_policy.style == "pinned"
