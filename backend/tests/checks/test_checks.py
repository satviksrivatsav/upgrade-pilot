"""TDD tests for Task 7: baseline + checks discovery + conditional toggles."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from unittest.mock import patch

from app.checks import (
    capture_baseline,
    conditional_toggles,
    discover_checks,
    run_checks,
)
from app.contracts import CheckKind, CheckToggles, FailureClass

PYPROJECT_WITH_PYTEST = """\
[project]
name = "mini"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []

[tool.pytest.ini_options]
testpaths = ["tests"]
"""

PYPROJECT_WITH_RUFF = """\
[project]
name = "mini"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []

[tool.ruff]
line-length = 88
"""

PYPROMPTY_WITH_MYPY = """\
[project]
name = "mini"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []

[tool.mypy]
strict = true
"""

PYPROJECT_WITH_PYRIGHT = """\
[project]
name = "mini"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []

[tool.pyright]
typeCheckingMode = "strict"
"""


def _hash_files(path: Path, patterns: tuple[str, ...]) -> str:
    h = hashlib.sha256()
    for pattern in patterns:
        for f in sorted(path.rglob(pattern)):
            h.update(f.read_bytes())
    return h.hexdigest()


# --- discover_checks --------------------------------------------------------


def test_discover_checks_empty_repo(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = []\n',
        encoding="utf-8",
    )
    assert discover_checks(tmp_path) == []


def test_discover_checks_pytest_from_config(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    assert CheckKind.PYTEST in discover_checks(tmp_path)


def test_discover_checks_pytest_from_test_files(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "mini"\nversion = "0.1.0"\nrequires-python = ">=3.15"\ndependencies = []\n',
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_thing.py").write_text(
        "def test_x(): pass\n", encoding="utf-8"
    )
    assert CheckKind.PYTEST in discover_checks(tmp_path)


def test_discover_checks_ruff_from_config(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_RUFF, encoding="utf-8")
    present = discover_checks(tmp_path)
    assert CheckKind.STATIC in present
    assert CheckKind.LINT in present
    assert CheckKind.FORMAT in present


def test_discover_checks_mypy(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROMPTY_WITH_MYPY, encoding="utf-8")
    assert CheckKind.TYPECHECK in discover_checks(tmp_path)


def test_discover_checks_pyright(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYRIGHT, encoding="utf-8")
    assert CheckKind.TYPECHECK in discover_checks(tmp_path)


def test_discover_checks_no_duplicate_kinds(tmp_path: Path) -> None:
    combined = """\
[project]
name = "mini"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []

[tool.pytest.ini_options]
testpaths = ["tests"]

[tool.ruff]
line-length = 88
"""
    (tmp_path / "pyproject.toml").write_text(combined, encoding="utf-8")
    present = discover_checks(tmp_path)
    assert len(present) == len(set(present))


# --- conditional_toggles ----------------------------------------------------


def test_conditional_toggles_enables_only_present(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    present = discover_checks(tmp_path)
    toggles = conditional_toggles(present)
    assert toggles.pytest is True
    assert toggles.typecheck is False
    assert toggles.static is False
    assert toggles.lint is False
    assert toggles.format is False


def test_conditional_toggles_all_present(tmp_path: Path) -> None:
    combined = """\
[project]
name = "mini"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []

[tool.pytest.ini_options]
testpaths = ["tests"]

[tool.ruff]
line-length = 88

[tool.mypy]
strict = true
"""
    (tmp_path / "pyproject.toml").write_text(combined, encoding="utf-8")
    present = discover_checks(tmp_path)
    toggles = conditional_toggles(present)
    assert toggles.pytest is True
    assert toggles.typecheck is True
    assert toggles.static is True
    assert toggles.lint is True
    assert toggles.format is True


def test_conditional_toggles_available_checks_matches_present(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    present = discover_checks(tmp_path)
    toggles = conditional_toggles(present)
    assert toggles.available_checks == present


# --- run_checks -------------------------------------------------------------


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["cmd"], returncode, stdout, stderr)


def test_run_checks_skips_when_not_present(tmp_path: Path) -> None:
    toggles = CheckToggles(
        pytest=True, typecheck=True, static=True, lint=True, format=True
    )
    results = run_checks(tmp_path, [CheckKind.PYTEST], toggles)
    assert len(results) == 1
    assert results[0].kind == CheckKind.PYTEST
    assert results[0].skipped is True
    assert results[0].passed is True  # skipped = not a failure


def test_run_checks_pytest_pass(tmp_path: Path) -> None:
    toggles = CheckToggles(pytest=True, available_checks=[CheckKind.PYTEST])
    with patch(
        "app.checks.runner.subprocess.run",
        return_value=_completed(0, "1 passed", ""),
    ):
        results = run_checks(tmp_path, [CheckKind.PYTEST], toggles)
    assert len(results) == 1
    assert results[0].kind == CheckKind.PYTEST
    assert results[0].skipped is False
    assert results[0].passed is True
    assert results[0].tool == "pytest"


def test_run_checks_pytest_fail(tmp_path: Path) -> None:
    toggles = CheckToggles(pytest=True, available_checks=[CheckKind.PYTEST])
    with patch(
        "app.checks.runner.subprocess.run",
        return_value=_completed(1, "", "FAILED"),
    ):
        results = run_checks(tmp_path, [CheckKind.PYTEST], toggles)
    assert results[0].passed is False
    assert results[0].skipped is False


def test_run_checks_toggle_off_skips(tmp_path: Path) -> None:
    toggles = CheckToggles(pytest=False, available_checks=[CheckKind.PYTEST])
    results = run_checks(tmp_path, [CheckKind.PYTEST], toggles)
    assert results[0].skipped is True


def test_run_checks_records_duration_and_output(tmp_path: Path) -> None:
    toggles = CheckToggles(pytest=True, available_checks=[CheckKind.PYTEST])
    with patch(
        "app.checks.runner.subprocess.run",
        return_value=_completed(0, "ok", ""),
    ):
        results = run_checks(tmp_path, [CheckKind.PYTEST], toggles)
    assert results[0].duration >= 0
    assert results[0].output == "ok"


# --- capture_baseline -------------------------------------------------------


def test_capture_baseline_computes_original_tests_hash(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_thing.py").write_text(
        "def test_x(): pass\n", encoding="utf-8"
    )
    with patch(
        "app.checks.runner.subprocess.run", return_value=_completed(0, "1 passed", "")
    ):
        baseline = capture_baseline(tmp_path)
    expected = _hash_files(tmp_path, ("test_*.py", "*_test.py"))
    assert baseline.original_tests_hash == expected


def test_capture_baseline_records_results(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    with patch(
        "app.checks.runner.subprocess.run", return_value=_completed(0, "1 passed", "")
    ):
        baseline = capture_baseline(tmp_path)
    assert len(baseline.results) == 1
    assert baseline.results[0].passed is True


def test_capture_baseline_pre_existing_when_red(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    with patch(
        "app.checks.runner.subprocess.run",
        return_value=_completed(1, "", "FAILED"),
    ):
        baseline = capture_baseline(tmp_path)
    assert len(baseline.pre_existing) == 1
    assert baseline.pre_existing[0].classification == FailureClass.PRE_EXISTING


def test_capture_baseline_no_pre_existing_when_green(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    with patch(
        "app.checks.runner.subprocess.run", return_value=_completed(0, "1 passed", "")
    ):
        baseline = capture_baseline(tmp_path)
    assert baseline.pre_existing == []


def test_baseline_is_dataclass_with_expected_fields(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT_WITH_PYTEST, encoding="utf-8")
    with patch(
        "app.checks.runner.subprocess.run", return_value=_completed(0, "1 passed", "")
    ):
        baseline = capture_baseline(tmp_path)
    assert hasattr(baseline, "results")
    assert hasattr(baseline, "pre_existing")
    assert hasattr(baseline, "original_tests_hash")
    assert isinstance(baseline.original_tests_hash, str)
    assert baseline.original_tests_hash != ""
