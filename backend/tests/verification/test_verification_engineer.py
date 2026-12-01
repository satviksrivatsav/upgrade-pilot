"""Task 13: Verification Engineer — checks + classification + regressions + flaky + failure analysis."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.checks import Baseline, original_tests_hash
from app.contracts import (
    CheckKind,
    CheckResult,
    CheckToggles,
    FailureClass,
)
from app.verification import verify
from app.verification.classify import classify_failure


def _result(
    kind: CheckKind, passed: bool, *, skipped: bool = False, tool: str = "t"
) -> CheckResult:
    return CheckResult(
        kind=kind,
        tool=tool,
        passed=passed,
        skipped=skipped,
        output="boom" if not passed else "",
        duration=0.0,
    )


def _toggles() -> CheckToggles:
    return CheckToggles(available_checks=list(CheckKind))


def _write_test(
    root: Path,
    name: str = "tests/test_x.py",
    body: str = "def test_x():\n    assert True\n",
) -> Path:
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


# ---- pure classification ----


def test_classify_migration_caused() -> None:
    assert (
        classify_failure(CheckKind.PYTEST, baseline_failed=set(), rerun_passed=False)
        == FailureClass.MIGRATION_CAUSED
    )


def test_classify_pre_existing() -> None:
    assert (
        classify_failure(
            CheckKind.PYTEST, baseline_failed={CheckKind.PYTEST}, rerun_passed=False
        )
        == FailureClass.PRE_EXISTING
    )


def test_classify_flaky() -> None:
    assert (
        classify_failure(CheckKind.PYTEST, baseline_failed=set(), rerun_passed=True)
        == FailureClass.FLAKY
    )


def test_classify_unrelated() -> None:
    assert (
        classify_failure(
            CheckKind.PYTEST, baseline_failed=set(), rerun_passed=False, unrelated=True
        )
        == FailureClass.UNRELATED
    )


# ---- originals ----


def test_original_tests_hash_changes_when_test_modified(tmp_path: Path) -> None:
    p = _write_test(tmp_path)
    before = original_tests_hash(tmp_path)
    p.write_text("def test_x():\n    assert False\n", encoding="utf-8")
    after = original_tests_hash(tmp_path)
    assert before != after


# ---- verify integration ----


def test_green_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_test(tmp_path)
    base_hash = original_tests_hash(tmp_path)
    results = [_result(CheckKind.PYTEST, True)]
    monkeypatch.setattr("app.verification.engineer.run_checks", lambda *a, **k: results)
    baseline = Baseline(
        results=[_result(CheckKind.PYTEST, True)],
        pre_existing=[],
        original_tests_hash=base_hash,
    )
    out = verify(str(tmp_path), baseline, [CheckKind.PYTEST], _toggles(), 0)
    assert out.passed is True
    assert out.failure_analysis == []
    assert out.regressions_vs_baseline == []
    assert out.original_tests_hash == base_hash
    assert out.attempts == 1


def test_regression_is_migration_caused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_test(tmp_path)
    base_hash = original_tests_hash(tmp_path)
    baseline = Baseline(
        results=[_result(CheckKind.PYTEST, True)],
        pre_existing=[],
        original_tests_hash=base_hash,
    )
    monkeypatch.setattr(
        "app.verification.engineer.run_checks",
        lambda *a, **k: [_result(CheckKind.PYTEST, False)],
    )
    out = verify(str(tmp_path), baseline, [CheckKind.PYTEST], _toggles(), 0)
    assert out.passed is False
    assert out.regressions_vs_baseline  # non-empty
    assert any(
        f.classification == FailureClass.MIGRATION_CAUSED for f in out.failure_analysis
    )
    assert all(f.suggested_fix for f in out.failure_analysis)
    assert all(f.root_cause for f in out.failure_analysis)


def test_pre_existing_not_counted_and_not_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_test(tmp_path)
    base_hash = original_tests_hash(tmp_path)
    baseline = Baseline(
        results=[_result(CheckKind.PYTEST, False)],
        pre_existing=[],
        original_tests_hash=base_hash,
    )
    monkeypatch.setattr(
        "app.verification.engineer.run_checks",
        lambda *a, **k: [_result(CheckKind.PYTEST, False)],
    )
    out = verify(str(tmp_path), baseline, [CheckKind.PYTEST], _toggles(), 0)
    assert out.passed is True  # pre-existing not blocking
    assert out.regressions_vs_baseline == []  # not counted as regression
    assert out.pre_existing
    assert out.pre_existing[0].classification == FailureClass.PRE_EXISTING
    assert any(
        f.classification == FailureClass.PRE_EXISTING for f in out.failure_analysis
    )


def test_flaky_rerun_once_then_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_test(tmp_path)
    base_hash = original_tests_hash(tmp_path)
    baseline = Baseline(
        results=[_result(CheckKind.PYTEST, True)],
        pre_existing=[],
        original_tests_hash=base_hash,
    )
    calls = {"n": 0}

    def flaky(*a, **k):  # fail once, pass on re-run
        calls["n"] += 1
        return [_result(CheckKind.PYTEST, calls["n"] >= 2)]

    monkeypatch.setattr("app.verification.engineer.run_checks", flaky)
    out = verify(str(tmp_path), baseline, [CheckKind.PYTEST], _toggles(), 0)
    assert calls["n"] == 2  # re-run exactly once
    assert out.passed is True
    assert any(f.classification == FailureClass.FLAKY for f in out.failure_analysis)
    assert out.regressions_vs_baseline == []  # flaky not counted


def test_originals_modified_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _write_test(tmp_path)
    base_hash = original_tests_hash(tmp_path)
    baseline = Baseline(
        results=[_result(CheckKind.PYTEST, True)],
        pre_existing=[],
        original_tests_hash=base_hash,
    )
    p.write_text(
        "def test_x():\n    assert False\n", encoding="utf-8"
    )  # modify original test
    monkeypatch.setattr(
        "app.verification.engineer.run_checks",
        lambda *a, **k: [_result(CheckKind.PYTEST, True)],
    )
    out = verify(str(tmp_path), baseline, [CheckKind.PYTEST], _toggles(), 0)
    assert out.passed is False
    assert out.original_tests_hash != baseline.original_tests_hash


def test_added_new_test_does_not_count_as_originals_modified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # real git worktree via Task 4; add a NEW test; originals stay byte-identical
    import subprocess

    from app.config import Settings
    from app.gitwork import create_worktree, validate_repo

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main", str(repo)], check=True, capture_output=True
    )
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "t@e.invalid"], check=True
    )
    (repo / "pyproject.toml").write_text(
        '[project]\nname="d"\nversion="0.1.0"\nrequires-python=">=3.11"\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text("# x\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_orig.py").write_text(
        "def test_o():\n    assert True\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )

    info = validate_repo(repo)
    wt = create_worktree(
        info,
        "run-13",
        "pkg",
        "1.0.0",
        "2.0.0",
        settings=Settings(tmp_root=tmp_path / "tmp"),
    )
    wroot = wt.path
    base_hash = original_tests_hash(wroot)

    # add a NEW test file in the worktree
    (wroot / "tests" / "test_added.py").write_text(
        "def test_new():\n    assert True\n", encoding="utf-8"
    )

    monkeypatch.setattr("app.verification.engineer.uv_sync", lambda *a, **k: None)
    monkeypatch.setattr(
        "app.verification.engineer.run_checks",
        lambda *a, **k: [_result(CheckKind.PYTEST, True)],
    )
    baseline = Baseline(
        results=[_result(CheckKind.PYTEST, True)],
        pre_existing=[],
        original_tests_hash=base_hash,
    )
    out = verify(wt, baseline, [CheckKind.PYTEST], _toggles(), 0)
    assert out.passed is True
    assert not any(w.kind == "originals-modified" for w in out.warnings)
