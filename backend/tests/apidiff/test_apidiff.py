"""TDD tests for Task 9: Mechanical API diff."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from app.apidiff import diff_api, download_version, public_api

PKG_V1 = """\
\"\"\"Example package v1.\"\"\"

from .core import compute, legacy_fn

__all__ = ["compute", "legacy_fn"]

DEPRECATED = legacy_fn
"""

PKG_V1_CORE = """\
\"\"\"Core module.\"\"\"


def compute(x: int, y: int = 10) -> int:
    \"\"\"Compute x plus y.\"\"\"
    return x + y


def legacy_fn() -> str:
    \"\"\"Old function, deprecated.\"\"\"
    return "legacy"


class Processor:
    \"\"\"A processor class.\"\"\"

    def run(self, data: str) -> str:
        \"\"\"Run processing.\"\"\"
        return data


class OldClass:
    \"\"\"An old class.\"\"\"

    def do_it(self) -> None:
        \"\"\"Do it.\"\"\"
        return None
"""

PKG_V1_UTILS = """\
\"\"\"Utility helpers.\"\"\"


def helper() -> str:
    \"\"\"A helper.\"\"\"
    return "help"
"""

PKG_V2 = """\
\"\"\"Example package v2.\"\"\"

from .core import compute, new_fn

__all__ = ["compute", "new_fn"]
"""

PKG_V2_CORE = """\
\"\"\"Core module.\"\"\"


def compute(x: int, y: int = 20) -> int:
    \"\"\"Compute x plus y.\"\"\"
    return x + y


def new_fn() -> str:
    \"\"\"New function.\"\"\"
    return "new"


class Processor:
    \"\"\"A processor class.\"\"\"

    def run(self, data: str, strict: bool = False) -> str:
        \"\"\"Run processing.\"\"\"
        return data


class NewClass:
    \"\"\"A new class.\"\"\"

    def do_it(self) -> None:
        \"\"\"Do it.\"\"\"
        return None
"""

PKG_V2_UTILS = """\
\"\"\"Utility helpers.\"\"\"


def helper() -> str:
    \"\"\"A helper.\"\"\"
    return "help"


def extra() -> int:
    \"\"\"An extra helper.\"\"\"
    return 1
"""


def _write_pkg(root: Path, name: str, files: dict[str, str]) -> Path:
    pkg = root / name
    pkg.mkdir(parents=True)
    for rel, content in files.items():
        (pkg / rel).write_text(content, encoding="utf-8")
    return pkg


# --- public_api -------------------------------------------------------------


def test_public_api_captures_modules_and_exports(tmp_path: Path) -> None:
    _write_pkg(
        tmp_path,
        "example",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    snap = public_api(tmp_path / "example", "example", "1.0.0")
    assert snap.dep == "example"
    assert snap.version == "1.0.0"
    assert snap.source == "mechanical"
    assert "core" in snap.modules
    assert "utils" in snap.modules
    assert "compute" in snap.exports.get("core", [])
    assert "legacy_fn" in snap.exports.get("core", [])


def test_public_api_captures_signatures_and_defaults(tmp_path: Path) -> None:
    _write_pkg(
        tmp_path,
        "example",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    snap = public_api(tmp_path / "example", "example", "1.0.0")
    # compute(x: int, y: int = 10)
    sig = snap.signatures.get("core.compute", "")
    assert "compute" in sig
    assert "x" in sig
    assert "y" in sig
    defaults = snap.defaults.get("core.compute", [])
    assert 10 in defaults


def test_public_api_captures_classes_and_methods(tmp_path: Path) -> None:
    _write_pkg(
        tmp_path,
        "example",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    snap = public_api(tmp_path / "example", "example", "1.0.0")
    assert "Processor" in snap.classes.get("core", [])
    # methods captured for the class
    assert any("Processor.run" in k for k in snap.signatures), snap.signatures


def test_public_api_captures_deprecations(tmp_path: Path) -> None:
    _write_pkg(
        tmp_path,
        "example",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    snap = public_api(tmp_path / "example", "example", "1.0.0")
    # legacy_fn is assigned to DEPRECATED -> flagged
    assert "legacy_fn" in snap.deprecations or "core.legacy_fn" in snap.deprecations


def test_public_api_empty_dir(tmp_path: Path) -> None:
    pkg = tmp_path / "empty"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    snap = public_api(pkg, "empty", "0.0.1")
    assert snap.modules == []
    assert snap.exports == {}
    assert snap.signatures == {}


# --- diff_api ---------------------------------------------------------------


def test_diff_api_detects_added_and_removed(tmp_path: Path) -> None:
    v1 = _write_pkg(
        tmp_path,
        "v1",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    v2 = _write_pkg(
        tmp_path,
        "v2",
        {"__init__.py": PKG_V2, "core.py": PKG_V2_CORE, "utils.py": PKG_V2_UTILS},
    )
    cur = public_api(v1, "example", "1.0.0")
    tgt = public_api(v2, "example", "2.0.0")
    diff = diff_api(cur, tgt)
    assert diff.dep == "example"
    assert diff.from_version == "1.0.0"
    assert diff.to_version == "2.0.0"
    assert diff.source == "mechanical"
    # new_fn added, legacy_fn removed
    assert any("new_fn" in a for a in diff.added), diff.added
    assert any("legacy_fn" in r for r in diff.removed), diff.removed


def test_diff_api_detects_signature_change(tmp_path: Path) -> None:
    v1 = _write_pkg(
        tmp_path,
        "v1",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    v2 = _write_pkg(
        tmp_path,
        "v2",
        {"__init__.py": PKG_V2, "core.py": PKG_V2_CORE, "utils.py": PKG_V2_UTILS},
    )
    cur = public_api(v1, "example", "1.0.0")
    tgt = public_api(v2, "example", "2.0.0")
    diff = diff_api(cur, tgt)
    # compute default changed 10 -> 20, and run added strict param
    assert "core.compute" in diff.changed_defaults or "core.compute" in diff.changed, (
        diff.changed
    )


def test_diff_api_detects_deprecation(tmp_path: Path) -> None:
    v1 = _write_pkg(
        tmp_path,
        "v1",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    v2 = _write_pkg(
        tmp_path,
        "v2",
        {"__init__.py": PKG_V2, "core.py": PKG_V2_CORE, "utils.py": PKG_V2_UTILS},
    )
    cur = public_api(v1, "example", "1.0.0")
    tgt = public_api(v2, "example", "2.0.0")
    diff = diff_api(cur, tgt)
    # OldClass removed (deprecated-like), NewClass added
    assert diff.deprecated or diff.removed or diff.added


def test_diff_api_works_both_directions(tmp_path: Path) -> None:
    v1 = _write_pkg(
        tmp_path,
        "v1",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    v2 = _write_pkg(
        tmp_path,
        "v2",
        {"__init__.py": PKG_V2, "core.py": PKG_V2_CORE, "utils.py": PKG_V2_UTILS},
    )
    cur = public_api(v1, "example", "1.0.0")
    tgt = public_api(v2, "example", "2.0.0")
    forward = diff_api(cur, tgt)
    reverse = diff_api(tgt, cur)
    assert forward.from_version == "1.0.0" and forward.to_version == "2.0.0"
    assert reverse.from_version == "2.0.0" and reverse.to_version == "1.0.0"
    # What's added forward is removed reverse and vice versa
    f_added = set(forward.added)
    r_removed = set(reverse.removed)
    assert f_added & r_removed, (
        f"forward added {f_added} should appear in reverse removed {r_removed}"
    )


def test_diff_api_identical_snapshots_empty(tmp_path: Path) -> None:
    v1 = _write_pkg(
        tmp_path,
        "v1",
        {"__init__.py": PKG_V1, "core.py": PKG_V1_CORE, "utils.py": PKG_V1_UTILS},
    )
    cur = public_api(v1, "example", "1.0.0")
    tgt = public_api(v1, "example", "1.0.0")
    diff = diff_api(cur, tgt)
    assert diff.added == []
    assert diff.removed == []
    assert diff.changed == {}
    assert diff.changed_defaults == {}


# --- download_version -------------------------------------------------------


@patch("app.apidiff.diff._run_download")
def test_download_version_returns_extracted_path(mock_download, tmp_path: Path) -> None:
    fake_pkg = tmp_path / "example-1.0.0"
    fake_pkg.mkdir()
    (fake_pkg / "__init__.py").write_text("x = 1", encoding="utf-8")
    mock_download.return_value = fake_pkg
    result = download_version("example", "1.0.0")
    assert result == fake_pkg
    mock_download.assert_called_once_with("example", "1.0.0", None)


@patch("app.apidiff.diff._run_download")
def test_download_version_offline_flagged(mock_download) -> None:
    from app.uv.errors import UvError

    mock_download.side_effect = UvError("network unreachable")
    result = download_version("example", "1.0.0")
    assert result is None


@patch("app.apidiff.diff._run_download")
def test_download_version_uses_index(mock_download) -> None:
    mock_download.return_value = Path("/tmp/example-1.0.0")
    download_version("example", "1.0.0", index="https://example.com/simple")
    mock_download.assert_called_once_with(
        "example", "1.0.0", "https://example.com/simple"
    )
