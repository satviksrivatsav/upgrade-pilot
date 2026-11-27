"""Contract vocabulary: JSON round trips, enum values, required fields, strictness."""

from enum import Enum
from typing import get_type_hints

import pytest
from pydantic import BaseModel, ValidationError

from app.contracts import (
    AVAILABLE_CHECKS,
    AppliedChange,
    BreakingChange,
    CheckKind,
    CheckResult,
    CheckToggles,
    Citation,
    Confidence,
    Direction,
    DynamicUsage,
    Evidence,
    FailureAnalysis,
    FailureClass,
    ImpactAnalystOutput,
    ImpactEntry,
    MigrationEngineerOutput,
    ReleaseResearchOutput,
    RepoAnalystOutput,
    RunState,
    RunStatus,
    Severity,
    Usage,
    UsageKind,
    VerificationOutput,
    WarningLabel,
)


def sample_citation() -> Citation:
    return Citation(
        url_or_path="https://example.test/guide",
        kind="migration_guide",
        version="2.0",
        snippet="renamed foo to bar",
        accessed_at="2026-11-27T00:00:00Z",
    )


def sample_usage() -> Usage:
    return Usage(
        file="src/app.py",
        line=12,
        symbol="foo",
        kind=UsageKind.CALL,
        confidence=Confidence.HIGH,
        unresolved=False,
        snippet="foo()",
    )


def sample_check_result() -> CheckResult:
    return CheckResult(
        kind=CheckKind.PYTEST,
        tool="pytest",
        passed=True,
        skipped=False,
        output="1 passed",
        duration=0.25,
    )


def sample_failure() -> FailureAnalysis:
    return FailureAnalysis(
        check=CheckKind.PYTEST,
        location="tests/test_app.py:10",
        root_cause="foo was removed",
        classification=FailureClass.MIGRATION_CAUSED,
        suggested_fix="call bar instead",
    )


def sample_warning() -> WarningLabel:
    return WarningLabel(
        kind="pre_existing",
        message="baseline already red",
        details={"check": "pytest"},
    )


def sample_breaking_change() -> BreakingChange:
    return BreakingChange(
        id="BC-1",
        summary="foo renamed to bar",
        affected_versions=["2.0"],
        source="migration guide",
        citation=sample_citation(),
        kind="rename",
    )


def sample_dynamic_usage() -> DynamicUsage:
    return DynamicUsage(
        file="src/app.py",
        line=30,
        expression="getattr(mod, name)",
        reason="dynamic attribute lookup",
        confidence=Confidence.UNVERIFIED,
        unresolved=True,
        snippet="getattr(mod, name)",
    )


def sample_models() -> list[BaseModel]:
    """One concrete instance of every exported Pydantic schema."""
    return [
        sample_citation(),
        sample_warning(),
        sample_breaking_change(),
        sample_usage(),
        sample_dynamic_usage(),
        sample_check_result(),
        sample_failure(),
        ReleaseResearchOutput(
            dep="demo",
            from_version="1.0",
            to_version="2.0",
            direction=Direction.UPGRADE,
            breaking_changes=[sample_breaking_change()],
            citations=[sample_citation()],
            api_diff={"added": [], "removed": ["foo"]},
            gaps=["no release notes"],
        ),
        RepoAnalystOutput(
            usages=[sample_usage()],
            reexports=[],
            dynamic_usages=[sample_dynamic_usage()],
            project_layout={"src": ["app.py"]},
            checks_present=[CheckKind.PYTEST],
        ),
        ImpactEntry(
            breaking_change="BC-1",
            usages=[sample_usage()],
            proposed_fix="replace foo() with bar()",
        ),
        ImpactAnalystOutput(
            impact_map=[
                ImpactEntry(
                    breaking_change="BC-1",
                    usages=[sample_usage()],
                    proposed_fix="replace foo() with bar()",
                )
            ],
            severity=Severity.HIGH,
            confidence=Confidence.MEDIUM,
            sufficient=False,
            gaps=["unresolved dynamic usage"],
        ),
        AppliedChange(
            file="src/app.py",
            before="foo()",
            after="bar()",
            why="foo was renamed",
            breaking_change_id="BC-1",
            citation=sample_citation(),
        ),
        MigrationEngineerOutput(
            applied_changes=[
                AppliedChange(
                    file="src/app.py",
                    before="foo()",
                    after="bar()",
                    why="foo was renamed",
                    breaking_change_id="BC-1",
                    citation=sample_citation(),
                )
            ],
            commits=["abc1234"],
            tests_added=["tests/test_bar.py"],
            notes="done",
        ),
        VerificationOutput(
            per_check_results=[sample_check_result()],
            passed=True,
            failure_analysis=[sample_failure()],
            regressions_vs_baseline=[],
            pre_existing=[sample_failure()],
            attempts=1,
        ),
        Evidence(
            breaking_change="BC-1",
            citation=sample_citation(),
            usage=sample_usage(),
            confidence=Confidence.HIGH,
            before_after="foo() -> bar()",
            why_safe="bar has the same signature",
            tests_added=["tests/test_bar.py"],
            verification_result="passed",
        ),
        CheckToggles(),
        RunState(),
    ]


@pytest.mark.parametrize("model", sample_models(), ids=lambda m: type(m).__name__)
def test_json_round_trip(model: BaseModel) -> None:
    restored = type(model).model_validate_json(model.model_dump_json())

    assert restored == model


@pytest.mark.parametrize(
    ("enum_cls", "expected"),
    [
        (Confidence, {"high", "medium", "low", "unverified"}),
        (
            UsageKind,
            {
                "import",
                "call",
                "subclass",
                "reexport",
                "attribute",
                "config",
                "string",
                "dynamic",
                "other",
            },
        ),
        (CheckKind, {"pytest", "typecheck", "static", "lint", "format"}),
        (FailureClass, {"migration_caused", "pre_existing", "flaky", "unrelated"}),
        (Direction, {"upgrade", "downgrade", "same"}),
        (Severity, {"low", "medium", "high", "critical"}),
    ],
)
def test_enum_values(enum_cls: type[Enum], expected: set[str]) -> None:
    assert {member.value for member in enum_cls} == expected
    assert all(isinstance(member, str) for member in enum_cls)


def test_run_status_values() -> None:
    assert {member.value for member in RunStatus} == {
        "success",
        "success-with-warnings",
        "needs-manual-review",
        "cancelled",
        "error",
    }
    assert RunStatus.SUCCESS.value == "success"
    assert RunStatus.SUCCESS_WITH_WARNINGS.value == "success-with-warnings"
    assert RunStatus.NEEDS_MANUAL_REVIEW.value == "needs-manual-review"


@pytest.mark.parametrize("model", sample_models(), ids=lambda m: type(m).__name__)
def test_extra_fields_forbidden(model: BaseModel) -> None:
    payload = model.model_dump()
    payload["unexpected"] = "not allowed"

    with pytest.raises(ValidationError):
        type(model).model_validate(payload)


@pytest.mark.parametrize(
    ("model_cls", "payload", "missing"),
    [
        (Citation, {"url_or_path": "x"}, "kind"),
        (Usage, {"file": "a.py"}, "line"),
        (BreakingChange, {"id": "BC-1"}, "summary"),
        (CheckResult, {"kind": "pytest"}, "tool"),
        (FailureAnalysis, {"check": "pytest"}, "location"),
        (ReleaseResearchOutput, {"dep": "demo"}, "from_version"),
        (RepoAnalystOutput, {"usages": []}, "dynamic_usages"),
        (ImpactEntry, {"breaking_change": "BC-1"}, "usages"),
        (AppliedChange, {"file": "a.py"}, "before"),
        (MigrationEngineerOutput, {"applied_changes": []}, "commits"),
        (VerificationOutput, {"per_check_results": []}, "passed"),
        (Evidence, {"breaking_change": "BC-1"}, "citation"),
        (WarningLabel, {"kind": "pre_existing"}, "message"),
    ],
)
def test_required_fields(
    model_cls: type[BaseModel], payload: dict[str, object], missing: str
) -> None:
    with pytest.raises(ValidationError, match=missing):
        model_cls.model_validate(payload)


def test_check_toggles_defaults() -> None:
    toggles = CheckToggles()

    assert toggles.pytest is True
    assert toggles.typecheck is True
    assert toggles.static is True
    assert toggles.lint is True
    assert toggles.format is True
    assert toggles.add_tests is False
    assert toggles.c_strict is False
    assert toggles.available_checks == []


def test_check_toggles_custom() -> None:
    toggles = CheckToggles(pytest=False, add_tests=True, c_strict=True)

    assert toggles.pytest is False
    assert toggles.add_tests is True
    assert toggles.c_strict is True


def test_available_checks_constant() -> None:
    assert set(AVAILABLE_CHECKS) == set(CheckKind)


def test_run_state_is_strict_pydantic_model_with_run_fields() -> None:
    assert issubclass(RunState, BaseModel)
    assert RunState.model_config.get("extra") == "forbid"

    hints = get_type_hints(RunState)
    expected = {
        "run_id",
        "repo_path",
        "dep",
        "from_version",
        "to_version",
        "direction",
        "status",
        "toggles",
        "current_node",
    }

    assert expected <= hints.keys()

    state = RunState(run_id="run-1", status=RunStatus.SUCCESS)
    assert state.run_id == "run-1"
    assert state.status is RunStatus.SUCCESS

    with pytest.raises(ValidationError):
        RunState.model_validate({"unexpected": "not allowed"})
