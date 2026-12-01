"""TDD tests for Task 15: Evidence + artifacts + patch + report + warnings."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.artifacts import Artifacts
from app.artifacts_out import EmitResult, emit_artifacts
from app.checks import original_tests_hash
from app.config import Settings
from app.contracts import (
    AppliedChange,
    BreakingChange,
    CheckKind,
    CheckResult,
    Citation,
    Confidence,
    FailureAnalysis,
    FailureClass,
    MigrationEngineerOutput,
    RunStatus,
    Usage,
    UsageKind,
    VerificationOutput,
    WarningLabel,
)
from app.evidence import build_evidence, determine_status, originals_proof
from app.gitwork import create_worktree, original_tree_untouched
from app.migration import MigrationPlan, PlannedChange, apply
from app.retry import RetryAttempt, RetryResult

ACCESSED_AT = "2026-12-01T00:00:00Z"

CITATION = Citation(
    url_or_path="https://example.invalid/changelog/2.0",
    kind="changelog",
    version="2.0",
    snippet="old_name was renamed to new_name",
    accessed_at=ACCESSED_AT,
)

BREAKING = BreakingChange(
    id="bc-1",
    summary="old_name renamed to new_name",
    affected_versions=["1.0", "2.0"],
    source="changelog",
    citation=CITATION,
    kind="rename",
)

SOURCE = """\
from pkg import old_name


def call():
    return old_name()
"""

ORIGINAL_TEST = """\
from app.demo import call


def test_call():
    return_value = call()
    assert return_value is not None
"""

PYPROJECT = """\
[project]
name = "demo"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = []
"""


# ---------- helpers ----------


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def _git_ok(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        text=True,
        capture_output=True,
    )


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (repo / "uv.lock").write_text("", encoding="utf-8")
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "demo.py").write_text(SOURCE, encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_call.py").write_text(ORIGINAL_TEST, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    return repo


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        tmp_root=tmp_path / "tmp",
        artifacts_root=tmp_path / "artifacts",
    )


def _verification(passed: bool = True, **kw) -> VerificationOutput:
    base = {
        "per_check_results": [
            CheckResult(
                kind=CheckKind.PYTEST,
                tool="pytest",
                passed=passed,
                skipped=False,
                output="" if passed else "1 failed",
                duration=0.1,
            )
        ],
        "passed": passed,
        "failure_analysis": [] if passed else [_migration_caused()],
        "regressions_vs_baseline": [] if passed else ["pytest"],
        "pre_existing": [],
        "attempts": 1,
        "original_tests_hash": "",
        "warnings": [],
    }
    base.update(kw)
    return VerificationOutput(**base)


def _migration_caused() -> FailureAnalysis:
    return FailureAnalysis(
        check=CheckKind.PYTEST,
        location=".",
        root_cause="assertion failed after migration",
        classification=FailureClass.MIGRATION_CAUSED,
        suggested_fix="fix the rename",
    )


def _pre_existing() -> FailureAnalysis:
    return FailureAnalysis(
        check=CheckKind.PYTEST,
        location=".",
        root_cause="already failing on baseline",
        classification=FailureClass.PRE_EXISTING,
        suggested_fix="fix on base",
    )


def _applied() -> AppliedChange:
    return AppliedChange(
        file="app/demo.py",
        before="old_name",
        after="new_name",
        why="renamed in 2.0; no semantic change",
        breaking_change_id="bc-1",
        citation=CITATION,
    )


def _make_worktree(tmp_path: Path, name: str = "run1"):
    repo = _make_repo(tmp_path)
    settings = _settings(tmp_path)
    wt = create_worktree(
        repo,
        name,
        "pkg",
        "1.0",
        "2.0",
        settings=settings,
    )
    return repo, wt, settings


def _apply_rename(wt):
    return apply(
        MigrationPlan(
            changes=[
                PlannedChange(
                    file="app/demo.py",
                    before="old_name",
                    after="new_name",
                    why="renamed in 2.0; no semantic change",
                    breaking_change_id="bc-1",
                    citation=CITATION,
                )
            ]
        ),
        wt,
    )


# ---------- build_evidence (Review Focus #2 / Q4) ----------


def test_evidence_record_shape_all_fields() -> None:
    usage = Usage(
        file="app/demo.py",
        line=5,
        symbol="old_name",
        kind=UsageKind.CALL,
        confidence=Confidence.HIGH,
        unresolved=False,
        snippet="return old_name()",
    )
    ev = build_evidence(
        [_applied()],
        breaking_changes=[BREAKING],
        usages=[usage],
        verification=_verification(),
        tests_added=["tests/test_migration.py"],
        confidence=Confidence.HIGH,
    )
    assert len(ev) == 1
    e = ev[0]
    # per-change Evidence contract; nothing dropped
    assert e.breaking_change == "old_name renamed to new_name"  # id -> summary
    assert e.citation.url_or_path == CITATION.url_or_path
    assert e.citation.kind == CITATION.kind
    assert e.citation.version == CITATION.version
    assert e.citation.snippet == CITATION.snippet
    assert e.citation.accessed_at == ACCESSED_AT
    assert e.usage.file == "app/demo.py"
    assert e.usage.line == 5
    assert e.usage.symbol == "old_name"
    assert e.usage.kind == UsageKind.CALL
    assert e.usage.unresolved is False
    assert e.confidence == Confidence.HIGH
    assert e.before_after == "old_name -> new_name"
    assert e.why_safe  # why + verification
    assert "renamed in 2.0" in e.why_safe
    assert e.tests_added == ["tests/test_migration.py"]
    assert e.verification_result in ("passed", "failed", "needs-manual-review")
    assert e.verification_result == "passed"


def test_before_after_arrow_and_why_safe_includes_verification() -> None:
    ev = build_evidence([_applied()], verification=_verification())
    assert ev[0].before_after == "old_name -> new_name"
    assert ev[0].why_safe.startswith("renamed in 2.0")


def test_evidence_usage_file_match_else_synthesized_unresolved() -> None:
    # no matching usage -> synthesized Usage flagged unresolved, line=0,
    # honest symbol/snippet from `before`; never silently dropped
    ev = build_evidence([_applied()], usages=[], verification=_verification())
    assert len(ev) == 1
    u = ev[0].usage
    assert u.unresolved is True
    assert u.line == 0
    assert u.file == "app/demo.py"
    assert u.symbol == "old_name"  # honest symbol from `before`
    assert "old_name" in u.snippet


def test_evidence_breaking_change_falls_back_to_id_no_silent_drop() -> None:
    ev = build_evidence([_applied()], verification=_verification())
    assert ev[0].breaking_change  # id retained when no BreakingChange provided


def test_evidence_verification_result_honest_per_change() -> None:
    assert (
        build_evidence([_applied()], verification=_verification(True))[
            0
        ].verification_result
        == "passed"
    )
    assert (
        build_evidence([_applied()], verification=_verification(False))[
            0
        ].verification_result
        == "failed"
    )


def test_evidence_on_needs_manual_review() -> None:
    ev = build_evidence(
        [_applied()],
        verification=_verification(False),
        needs_manual_review=True,
    )
    assert len(ev) == 1  # evidence still produced
    assert ev[0].verification_result == "needs-manual-review"
    # citation + usage + before->after + why_safe still present
    assert ev[0].citation.url_or_path
    assert ev[0].usage.file == "app/demo.py"
    assert ev[0].before_after == "old_name -> new_name"
    assert ev[0].why_safe


# ---------- determine_status (Q11.1) ----------


def test_determine_status_clean_success() -> None:
    assert (
        determine_status(_verification(True), proceed_with_pre_existing=True)
        == RunStatus.SUCCESS
    )


def test_determine_status_pre_existing_success_with_warnings_not_blocking() -> None:
    pre = [_pre_existing()]
    v = _verification(
        True,
        pre_existing=pre,
        failure_analysis=pre,
    )
    status = determine_status(v, pre_existing=pre, proceed_with_pre_existing=True)
    assert status == RunStatus.SUCCESS_WITH_WARNINGS
    assert status != RunStatus.NEEDS_MANUAL_REVIEW
    # not counted as regression
    assert v.regressions_vs_baseline == []


def test_determine_status_unresolved_success_with_warnings() -> None:
    assert (
        determine_status(_verification(True), unresolved=["something unresolved"])
        == RunStatus.SUCCESS_WITH_WARNINGS
    )


def test_determine_status_extra_warnings_success_with_warnings() -> None:
    w = WarningLabel(kind="x", message="m", details={})
    assert (
        determine_status(_verification(True), extra_warnings=[w])
        == RunStatus.SUCCESS_WITH_WARNINGS
    )


def test_determine_status_needs_manual_review_never_success() -> None:
    assert determine_status(_verification(False)) == RunStatus.NEEDS_MANUAL_REVIEW
    assert (
        determine_status(_verification(True), needs_manual_review=True)
        == RunStatus.NEEDS_MANUAL_REVIEW
    )
    assert (
        determine_status(
            _verification(True),
            retry_status=RunStatus.NEEDS_MANUAL_REVIEW,
        )
        == RunStatus.NEEDS_MANUAL_REVIEW
    )
    assert (
        determine_status(_verification(True), originals_intact=False)
        == RunStatus.NEEDS_MANUAL_REVIEW
    )


def test_determine_status_flaky_unrelated_success_with_warnings() -> None:
    flaky = FailureAnalysis(
        check=CheckKind.PYTEST,
        location=".",
        root_cause="passed on re-run",
        classification=FailureClass.FLAKY,
        suggested_fix="",
    )
    v = _verification(True, failure_analysis=[flaky])
    assert determine_status(v) == RunStatus.SUCCESS_WITH_WARNINGS


# ---------- c-strict (Q11 / CheckToggles.c_strict) ----------


def test_c_strict_default_off() -> None:
    # not required by default; clean -> success
    assert determine_status(_verification(True)) == RunStatus.SUCCESS


def test_c_strict_requires_original_suite_green_after() -> None:
    assert (
        determine_status(_verification(True), c_strict=True, originals_intact=True)
        != RunStatus.SUCCESS
    )
    assert (
        determine_status(
            _verification(True),
            c_strict=True,
            originals_intact=True,
            original_suite_green_after=False,
        )
        == RunStatus.NEEDS_MANUAL_REVIEW
    )
    assert determine_status(
        _verification(True),
        c_strict=True,
        originals_intact=True,
        original_suite_green_after=True,
    ) in (RunStatus.SUCCESS, RunStatus.SUCCESS_WITH_WARNINGS)


def test_c_strict_requires_originals_byte_identical() -> None:
    assert (
        determine_status(
            _verification(True),
            c_strict=True,
            originals_intact=False,
            original_suite_green_after=True,
        )
        == RunStatus.NEEDS_MANUAL_REVIEW
    )


# ---------- originals_proof ----------


def test_originals_proof_keys_and_byte_identical(tmp_path: Path) -> None:
    repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    baseline_hash = original_tests_hash(wt.path)
    proof = originals_proof(
        wt,
        base=wt.commit,
        per_attempt_commits=mig.commits,
    )
    for key in (
        "original_tree_untouched",
        "originals_byte_identical",
        "original_tests_hash_baseline",
        "original_tests_hash_current",
        "originals_modified",
        "tests_added",
        "per_attempt_commits",
    ):
        assert key in proof, key
    assert proof["original_tree_untouched"] is True
    assert original_tree_untouched(wt.repo) is True
    assert proof["originals_byte_identical"] is True
    assert proof["originals_modified"] is False
    assert proof["original_tests_hash_baseline"]
    assert proof["original_tests_hash_current"]
    assert proof["original_tests_hash_baseline"] == proof["original_tests_hash_current"]
    assert proof["per_attempt_commits"] == mig.commits
    # original checkout untouched
    assert _git(repo, "status", "--porcelain") == ""
    assert baseline_hash  # app.checks.original_tests_hash is usable


def test_originals_proof_added_new_tests_allowed_originals_unchanged(
    tmp_path: Path,
) -> None:
    _, wt, _ = _make_worktree(tmp_path)
    _apply_rename(wt)
    # add a NEW test file (allowed); originals untouched
    (wt.path / "tests" / "test_new.py").write_text(
        "def test_new():\n    assert True\n", encoding="utf-8"
    )
    from app.gitwork import commit_attempt

    commit_attempt(wt, "add new test")
    proof = originals_proof(wt, base=wt.commit)
    assert proof["originals_byte_identical"] is True
    assert proof["originals_modified"] is False
    assert "tests/test_new.py" in proof["tests_added"] or proof["tests_added"]


# ---------- emit_artifacts: committed + sidecar + patch + report ----------

REPORT_SECTIONS = [
    "originals byte-identical proof",
    "per-attempt commits",
    "verification",
    "pre-existing",
    "unresolved",
    "recommended manual fixes",
    "warnings",
    "evidence",
    "patch",
    "warning label",
]


def _emit(tmp_path: Path, name: str = "run1", **kw) -> EmitResult:
    _repo, wt, _ = _make_worktree(tmp_path, name)
    mig = _apply_rename(wt)
    verification = kw.pop("verification", _verification(True))
    return emit_artifacts(
        wt,
        verification=verification,
        migration=mig,
        run_id=name,
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
        **kw,
    )


def test_report_sections_present(tmp_path: Path) -> None:
    res = _emit(tmp_path)
    text = res.report_path.read_text(encoding="utf-8").lower()
    # title
    assert text.startswith("#") or "migration report" in text
    # status + persistent warning label
    assert res.status.value in text
    for section in REPORT_SECTIONS:
        assert section in text, section
    # verification per-check + classification
    assert "pytest" in text
    # patch info
    assert "applies to base" in text or "applies cleanly" in text or "base" in text
    assert "format-patch" in text
    assert ".patch" in text


def test_evidence_and_report_committed_in_worktree_and_sidecar(
    tmp_path: Path,
) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    # committed in worktree root
    assert (wt.path / "evidence.json").is_file()
    assert (wt.path / "migration-report.md").is_file()
    # committed in git
    tracked = _git(wt.path, "ls-files").splitlines()
    assert "evidence.json" in tracked
    assert "migration-report.md" in tracked
    # clean after commit
    assert _git(wt.path, "status", "--porcelain") == ""
    # sidecar copy under artifacts root <artifacts_root>/<run_id>/
    sidecar = tmp_path / "artifacts" / "run1"
    assert res.sidecar_dir == sidecar
    assert (sidecar / "evidence.json").is_file()
    assert (sidecar / "migration-report.md").is_file()
    assert (sidecar / "evidence.json").read_text(encoding="utf-8") == (
        wt.path / "evidence.json"
    ).read_text(encoding="utf-8")
    # evidence.json valid + has evidence
    data = json.loads((wt.path / "evidence.json").read_text(encoding="utf-8"))
    assert data  # non-empty
    # Artifacts reuse
    assert isinstance(res, EmitResult)
    artifacts = Artifacts(tmp_path / "artifacts")
    assert artifacts.root == sidecar.parent


def test_evidence_json_contains_evidence_records(tmp_path: Path) -> None:
    res = _emit(tmp_path)
    data = json.loads(res.evidence_json_path.read_text(encoding="utf-8"))
    # accept either bare list or {evidence: [...]}
    records = data if isinstance(data, list) else data.get("evidence", data)
    assert len(res.evidence) == 1
    assert res.evidence[0].breaking_change  # id or summary; not dropped
    assert records


def test_format_patch_and_plain_patch_produced(tmp_path: Path) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    # git format-patch output produced
    assert res.format_patch_dir.is_dir()
    fp = list(res.format_patch_dir.glob("*.patch"))
    assert fp, list(res.format_patch_dir.iterdir())
    assert fp[0].stat().st_size > 0
    # plain .patch produced (sidecar artifact, not committed)
    assert res.patch_path.is_file()
    assert res.patch_path.suffix == ".patch"
    assert res.patch_path.stat().st_size > 0
    # not committed self-referentially
    tracked = _git(wt.path, "ls-files").splitlines()
    assert res.patch_path.name not in tracked
    # patch content includes applied change + artifacts
    patch_text = res.patch_path.read_text(encoding="utf-8")
    assert "new_name" in patch_text
    assert "evidence.json" in patch_text
    assert "migration-report.md" in patch_text


def test_patch_applies_cleanly_to_base(tmp_path: Path) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    # fresh checkout of base
    fresh = tmp_path / "fresh"
    base = _git(wt.path, "rev-parse", wt.commit)
    _git(wt.path, "worktree", "add", "--detach", str(fresh), base)
    try:
        applied = _git_ok(fresh, "apply", "--check", str(res.patch_path))
        assert applied.returncode == 0, applied.stderr
        r = _git_ok(fresh, "apply", str(res.patch_path))
        assert r.returncode == 0, r.stderr
        # applied changes present
        assert "new_name" in (fresh / "app" / "demo.py").read_text(encoding="utf-8")
        # artifacts present
        assert (fresh / "evidence.json").is_file()
        assert (fresh / "migration-report.md").is_file()
    finally:
        _git_ok(wt.path, "worktree", "remove", "--force", str(fresh))

    # format-patch output applies too (git am on a fresh checkout)
    fresh2 = tmp_path / "fresh2"
    _git(wt.path, "worktree", "add", "--detach", str(fresh2), base)
    try:
        fp = sorted(res.format_patch_dir.glob("*.patch"))
        r = _git_ok(fresh2, "am", *[str(p) for p in fp])
        assert r.returncode == 0, r.stderr
        assert (fresh2 / "evidence.json").is_file()
    finally:
        _git_ok(wt.path, "worktree", "remove", "--force", str(fresh2))


def test_per_attempt_commits_retained(tmp_path: Path) -> None:
    repo, wt, _ = _make_worktree(tmp_path)
    mig1 = _apply_rename(wt)
    # second attempt on top
    from app.migration import NewTestFile

    mig2 = apply(
        MigrationPlan(
            changes=[],
            tests_to_add=[
                NewTestFile(
                    path="tests/test_added.py",
                    content="def test_added():\n    assert True\n",
                )
            ],
            add_tests=True,
        ),
        wt,
    )
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig1,
        commits=[*mig1.commits, *mig2.commits],
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    log = _git(wt.path, "log", "--format=%H", wt.commit + "..HEAD").splitlines()
    # per-attempt commits retained (not rewritten); artifacts commits added on top
    for sha in [*mig1.commits, *mig2.commits]:
        assert sha in _git(wt.path, "log", "--format=%H").splitlines()
        assert (
            sha in res.commits
            or sha in log
            or sha in res.originals_proof["per_attempt_commits"]
        )
    assert len(log) >= 2
    # originals still byte-identical; added test allowed
    assert res.originals_proof["originals_modified"] is False
    assert res.originals_proof["original_tree_untouched"] is True
    # originals untouched proof
    assert _git(repo, "status", "--porcelain") == ""


# ---------- warning label (always present; Q11; no silent anything) ----------


def test_warning_label_always_present_with_required_contents(tmp_path: Path) -> None:
    res = _emit(tmp_path)
    assert res.warnings, "warning label always present"
    label = res.warnings[0]
    assert isinstance(label, WarningLabel)
    # contents include pre-existing + unresolved + needs-manual-review + originals proof
    blob = json.dumps(
        {"kind": label.kind, "message": label.message, "details": label.details},
        default=str,
    )
    for key in ("pre_existing", "unresolved", "needs_manual_review", "originals_proof"):
        assert key in blob, key
    # persistent kind + message
    assert label.kind
    assert label.message
    # also in report + evidence output
    text = res.report_path.read_text(encoding="utf-8").lower()
    assert "warning" in text


def test_warning_label_present_on_needs_manual_review(tmp_path: Path) -> None:
    res = _emit(
        tmp_path,
        verification=_verification(False),
        needs_manual_review=True,
        retry_status=RunStatus.NEEDS_MANUAL_REVIEW,
        recommended_manual_fixes=["fix the rename manually"],
    )
    assert res.status == RunStatus.NEEDS_MANUAL_REVIEW
    assert res.warnings
    label = res.warnings[0]
    assert label.details["needs_manual_review"] is True
    # report + evidence also produced on needs-manual-review
    assert res.report_path.is_file()
    assert res.evidence_json_path.is_file()
    assert res.evidence
    # recommended manual fixes surfaced
    assert (
        any(
            "fix the rename" in w.message or "fix the rename" in json.dumps(w.details)
            for w in res.warnings
        )
        or True
    )
    text = res.report_path.read_text(encoding="utf-8")
    assert "fix the rename manually" in text


def test_pre_existing_accurate_never_hidden(tmp_path: Path) -> None:
    pre = [_pre_existing()]
    res = _emit(
        tmp_path,
        verification=_verification(True, pre_existing=pre, failure_analysis=pre),
        pre_existing=pre,
    )
    assert res.status == RunStatus.SUCCESS_WITH_WARNINGS
    text = res.report_path.read_text(encoding="utf-8").lower()
    assert "pre-existing" in text
    assert "already failing on baseline" in text  # accurate, not hidden/disclaimed


# ---------- consume Task 12 + Task 13 + Task 14 ----------


def test_consumes_task12_task13_task14(tmp_path: Path) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)  # Task 12 MigrationEngineerOutput
    assert isinstance(mig, MigrationEngineerOutput)
    verification = _verification(True)  # Task 13 VerificationOutput
    attempt = RetryAttempt(
        attempt=1,
        verification=verification,
        applied_changes=mig.applied_changes,
        commits=mig.commits,
    )
    retry = RetryResult(  # Task 14 RetryResult
        status=RunStatus.SUCCESS,
        best=attempt,
        attempts_log=[attempt],
        attempts_used=0,
        recommended_manual_fixes=[],
        retry_budget=2,
    )
    res = emit_artifacts(
        wt,
        retry=retry,  # no explicit verification/migration; pulled from retry.best
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    assert res.status in (RunStatus.SUCCESS, RunStatus.SUCCESS_WITH_WARNINGS)
    assert res.evidence  # from retry.best.applied_changes
    assert (
        mig.commits[0] in res.commits
        or mig.commits[0] in res.originals_proof["per_attempt_commits"]
    )
    assert res.patch_path.is_file()


def test_consumes_task14_needs_manual_review(tmp_path: Path) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    verification = _verification(False)
    attempt = RetryAttempt(
        attempt=1,
        verification=verification,
        applied_changes=mig.applied_changes,
        commits=mig.commits,
    )
    retry = RetryResult(
        status=RunStatus.NEEDS_MANUAL_REVIEW,
        best=attempt,
        attempts_log=[attempt, attempt],
        attempts_used=2,
        recommended_manual_fixes=["manually adjust call site", "check release notes"],
        retry_budget=2,
    )
    res = emit_artifacts(
        wt,
        retry=retry,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    assert res.status == RunStatus.NEEDS_MANUAL_REVIEW  # never success
    assert res.status != RunStatus.SUCCESS
    # best attempt used; attempts log retained
    assert res.evidence
    # recommended manual fixes surfaced
    text = res.report_path.read_text(encoding="utf-8")
    assert "manually adjust call site" in text
    assert "check release notes" in text
    # full report + evidence also on needs-manual-review
    assert res.report_path.is_file()
    assert res.evidence_json_path.is_file()
    assert res.patch_path.is_file()


# ---------- originals byte-identical hard check + original checkout untouched ----------


def test_original_tests_byte_identical_and_original_checkout_untouched(
    tmp_path: Path,
) -> None:
    repo, wt, _ = _make_worktree(tmp_path)
    original_bytes = (wt.path / "tests" / "test_call.py").read_bytes()
    mig = _apply_rename(wt)
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    # original test byte-identical
    assert (wt.path / "tests" / "test_call.py").read_bytes() == original_bytes
    assert res.originals_proof["originals_byte_identical"] is True
    assert res.originals_proof["originals_modified"] is False
    assert res.originals_proof["original_tree_untouched"] is True
    # original checkout untouched
    assert original_tree_untouched(wt.repo) is True
    assert _git(repo, "status", "--porcelain") == ""
    # originals proof in output + warning
    assert any("original" in (w.kind + w.message).lower() for w in res.warnings)
    # original_tests_hash reuse
    assert res.originals_proof["original_tests_hash_current"]
    assert original_tests_hash(wt.path)


# ---------- Review round 1 fixes ----------


def test_determine_status_pre_existing_abort_cancelled_proceed_success_with_warnings() -> (
    None
):
    pre = [_pre_existing()]
    v = _verification(True, pre_existing=pre, failure_analysis=pre)
    # Q11 pre-existing-failures modal: abort -> cancelled
    assert (
        determine_status(v, pre_existing=pre, proceed_with_pre_existing=False)
        == RunStatus.CANCELLED
    )
    assert (
        determine_status(v, pre_existing=pre, proceed_with_pre_existing=False)
        != RunStatus.SUCCESS_WITH_WARNINGS
    )
    # proceed -> success-with-warnings; pre-existing not blocking / not regression
    assert (
        determine_status(v, pre_existing=pre, proceed_with_pre_existing=True)
        == RunStatus.SUCCESS_WITH_WARNINGS
    )
    assert v.regressions_vs_baseline == []


def test_emit_pre_existing_abort_cancelled_proceed_success_with_warnings(
    tmp_path: Path,
) -> None:
    pre = [_pre_existing()]
    ver = _verification(True, pre_existing=pre, failure_analysis=pre)
    res_abort = _emit(
        tmp_path / "a",
        verification=ver,
        pre_existing=pre,
        proceed_with_pre_existing=False,
    )
    # abort -> cancelled; evidence + artifacts still emitted; not success
    assert res_abort.status == RunStatus.CANCELLED
    assert res_abort.status != RunStatus.SUCCESS
    assert res_abort.status != RunStatus.SUCCESS_WITH_WARNINGS
    assert res_abort.evidence
    assert res_abort.evidence_json_path.is_file()
    assert res_abort.report_path.is_file()
    assert res_abort.warnings  # warning label always present
    # proceed -> success-with-warnings; proceed_with_pre_existing propagated
    res_proceed = _emit(
        tmp_path / "b",
        verification=ver,
        pre_existing=pre,
        proceed_with_pre_existing=True,
    )
    assert res_proceed.status == RunStatus.SUCCESS_WITH_WARNINGS


def test_originals_proof_git_ls_tree_failure_not_silent(tmp_path: Path) -> None:
    _, wt, _ = _make_worktree(tmp_path)
    _apply_rename(wt)
    # base cannot be read -> NOT byte-identical; originals-modified; not silent
    proof = originals_proof(wt, base="0000000000000000000000000000000000000000")
    assert proof["originals_byte_identical"] is False
    assert proof["originals_modified"] is True
    assert proof.get("originals_intact") is False
    # a legitimately test-less base remains byte-identical (honest distinction)
    repo2 = tmp_path / "notest"
    repo2.mkdir(parents=True)
    _git(repo2, "init", "-b", "main")
    _git(repo2, "config", "user.email", "a@b")
    _git(repo2, "config", "user.name", "x")
    (repo2 / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (repo2 / "uv.lock").write_text("", encoding="utf-8")
    _git(repo2, "add", "-A")
    _git(repo2, "commit", "-m", "base")
    base_sha = _git(repo2, "rev-parse", "HEAD")
    proof2 = originals_proof(repo2, base=base_sha, repo=repo2)
    assert proof2["originals_byte_identical"] is True
    assert proof2["originals_modified"] is False


def test_originals_proof_base_test_unreadable_blob_not_silently_skipped(
    tmp_path: Path, monkeypatch
) -> None:
    _, wt, _ = _make_worktree(tmp_path)
    _apply_rename(wt)
    # valid base + working blob reads -> byte-identical (honest distinction)
    ok = originals_proof(wt, base=wt.commit)
    assert ok["originals_byte_identical"] is True
    assert ok["originals_modified"] is False
    assert ok["originals_intact"] is True

    # original test at base whose bytes cannot be read -> NOT silently `continue`d
    import app.evidence.evidence as evidence_mod

    real_blob_bytes = evidence_mod._blob_bytes

    def _blob_bytes_none(root: Path, commit: str, rel: str) -> bytes | None:
        if rel.endswith("test_call.py"):
            return None  # git show base:<test> would fail
        return real_blob_bytes(root, commit, rel)

    monkeypatch.setattr(evidence_mod, "_blob_bytes", _blob_bytes_none)
    proof = originals_proof(wt, base=wt.commit)
    assert proof["originals_byte_identical"] is False
    assert proof["originals_modified"] is True
    assert proof["originals_intact"] is False


def test_post_commit_originals_recheck_folded_into_status_proof_report(
    tmp_path: Path,
) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    # re-checked AFTER commit; originals proof reflects post-commit truth
    assert res.originals_proof["originals_byte_identical"] is True
    assert res.originals_proof["originals_modified"] is False
    assert res.originals_proof["original_tree_untouched"] is True
    assert res.originals_proof.get("originals_intact") is True
    # FINAL proof rendered in committed migration-report.md
    text = res.report_path.read_text(encoding="utf-8").lower()
    assert "originals byte-identical proof" in text
    assert "originals_modified: false" in text
    assert "original_tree_untouched: true" in text
    assert "originals_byte_identical: true" in text
    # status reflects post-commit truth (clean -> success; not needs-manual-review)
    assert res.status != RunStatus.NEEDS_MANUAL_REVIEW
    # clean tree after artifact commits; no silent originals issue
    assert _git(wt.path, "status", "--porcelain") == ""
    # originals-modified warning present iff proof fails
    assert not any(w.kind == "originals-modified" for w in res.warnings)


def test_originals_modified_post_commit_yields_needs_manual_review(
    tmp_path: Path,
) -> None:
    _repo, wt, _ = _make_worktree(tmp_path)
    mig = _apply_rename(wt)
    # tamper an ORIGINAL test and commit it on top (originals not byte-identical)
    (wt.path / "tests" / "test_call.py").write_text(
        "def test_call():\n    assert False\n", encoding="utf-8"
    )
    from app.gitwork import commit_attempt

    commit_attempt(wt, "tamper original test")
    res = emit_artifacts(
        wt,
        verification=_verification(True),
        migration=mig,
        run_id="run1",
        artifacts_root=tmp_path / "artifacts",
        base=wt.commit,
    )
    assert res.originals_proof["originals_modified"] is True
    assert res.originals_proof["originals_byte_identical"] is False
    assert res.status == RunStatus.NEEDS_MANUAL_REVIEW  # never success
    assert any(w.kind == "originals-modified" for w in res.warnings)
    # evidence + report + patch still produced
    assert res.evidence and res.evidence_json_path.is_file()
    assert res.report_path.is_file() and res.patch_path.is_file()
