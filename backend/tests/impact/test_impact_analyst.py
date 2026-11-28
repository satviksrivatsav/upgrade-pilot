"""TDD tests for Task 11: Impact Analyst (mapping + sufficiency + gaps)."""

from __future__ import annotations

from app.contracts import (
    BreakingChange,
    CheckKind,
    Citation,
    Confidence,
    Direction,
    DynamicUsage,
    ReleaseResearchOutput,
    RepoAnalystOutput,
    Severity,
    Usage,
    UsageKind,
    WarningLabel,
)
from app.impact import analyze_impact

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

ACCESSED_AT = "2026-11-28T00:00:00Z"


def _citation(
    url: str = "https://example.org/guide", snippet: str = "`Foo` removed"
) -> Citation:
    return Citation(
        url_or_path=url,
        kind="migration-guide",
        version="2.0.0",
        snippet=snippet,
        accessed_at=ACCESSED_AT,
    )


def _breaking_change(
    *,
    id: str = "dep-removed-Foo",
    summary: str = "`Foo` removed",
    affected_versions: list[str] | None = None,
    kind: str = "removed",
    citation: Citation | None = None,
    source: str = "migration-guide",
) -> BreakingChange:
    return BreakingChange(
        id=id,
        summary=summary,
        affected_versions=["1.0.0", "2.0.0"]
        if affected_versions is None
        else affected_versions,
        source=source,
        citation=_citation() if citation is None else citation,
        kind=kind,
    )


def _mechanical_api_diff(
    *,
    removed: list[str] | None = None,
    changed: dict[str, list[str]] | None = None,
    changed_defaults: dict[str, list[object]] | None = None,
    deprecated: dict[str, str] | None = None,
    added: list[str] | None = None,
) -> dict[str, object]:
    return {
        "source": "mechanical",
        "mechanical": {
            "dep": "dep",
            "from_version": "1.0.0",
            "to_version": "2.0.0",
            "added": added or [],
            "removed": removed or [],
            "changed": changed or {},
            "changed_defaults": changed_defaults or {},
            "deprecated": deprecated or {},
            "source": "mechanical",
        },
        "offline": False,
    }


def _research(
    *,
    breaking_changes: list[BreakingChange] | None = None,
    citations: list[Citation] | None = None,
    api_diff: dict[str, object] | None = None,
    gaps: list[str] | None = None,
    warnings: list[WarningLabel] | None = None,
    from_version: str = "1.0.0",
    to_version: str = "2.0.0",
) -> ReleaseResearchOutput:
    return ReleaseResearchOutput(
        dep="dep",
        from_version=from_version,
        to_version=to_version,
        direction=Direction.UPGRADE,
        breaking_changes=[_breaking_change()]
        if breaking_changes is None
        else breaking_changes,
        citations=[] if citations is None else citations,
        api_diff=_mechanical_api_diff(removed=["Foo"])
        if api_diff is None
        else api_diff,
        gaps=[] if gaps is None else gaps,
        warnings=[] if warnings is None else warnings,
    )


def _usage(
    *,
    file: str = "app.py",
    line: int = 3,
    symbol: str = "dep.Foo",
    kind: UsageKind = UsageKind.CALL,
    confidence: Confidence = Confidence.HIGH,
    unresolved: bool = False,
    snippet: str = "dep.Foo()",
) -> Usage:
    return Usage(
        file=file,
        line=line,
        symbol=symbol,
        kind=kind,
        confidence=confidence,
        unresolved=unresolved,
        snippet=snippet,
    )


def _dynamic(
    *,
    file: str = "app.py",
    line: int = 9,
    expression: str = "getattr(dep, name)",
    reason: str = "dynamic attribute resolution via getattr",
    confidence: Confidence = Confidence.MEDIUM,
    unresolved: bool = True,
    snippet: str = "getattr(dep, name)",
) -> DynamicUsage:
    return DynamicUsage(
        file=file,
        line=line,
        expression=expression,
        reason=reason,
        confidence=confidence,
        unresolved=unresolved,
        snippet=snippet,
    )


def _repo(
    *,
    usages: list[Usage] | None = None,
    reexports: list[Usage] | None = None,
    dynamic_usages: list[DynamicUsage] | None = None,
    checks_present: list[CheckKind] | None = None,
    warnings: list[WarningLabel] | None = None,
) -> RepoAnalystOutput:
    return RepoAnalystOutput(
        usages=[_usage()] if usages is None else usages,
        reexports=[] if reexports is None else reexports,
        dynamic_usages=[] if dynamic_usages is None else dynamic_usages,
        project_layout={},
        checks_present=[CheckKind.PYTEST] if checks_present is None else checks_present,
        warnings=[] if warnings is None else warnings,
    )


def _perfect() -> tuple[ReleaseResearchOutput, RepoAnalystOutput]:
    """A fully-evidenced scenario that must yield sufficient=true."""
    bc = _breaking_change(citation=_citation())
    research = _research(breaking_changes=[bc], citations=[bc.citation])
    repo = _repo()
    return research, repo


# --------------------------------------------------------------------------
# mapped impact
# --------------------------------------------------------------------------


def test_mapped_impact_maps_breaking_change_to_usages_and_proposed_fix() -> None:
    research = _research(
        breaking_changes=[_breaking_change()],
        api_diff=_mechanical_api_diff(removed=["Foo"]),
    )
    repo = _repo(
        usages=[
            _usage(symbol="dep.Foo", kind=UsageKind.CALL, snippet="dep.Foo()"),
            _usage(
                file="other.py",
                line=7,
                symbol="dep.Foo",
                kind=UsageKind.ATTRIBUTE,
                snippet="dep.Foo",
            ),
            _usage(symbol="dep.Unrelated", snippet="dep.Unrelated()"),
        ]
    )
    out = analyze_impact(research, repo)

    assert len(out.impact_map) == 1  # one entry per breaking change, nothing dropped
    entry = out.impact_map[0]
    assert entry.breaking_change == "dep-removed-Foo"
    matched_files = {u.file for u in entry.usages}
    assert matched_files == {"app.py", "other.py"}  # only usages of the affected symbol
    assert all(u.symbol.split(".")[-1] == "Foo" for u in entry.usages)
    assert entry.proposed_fix.strip()  # suggested fix present
    assert "Foo" in entry.proposed_fix


def test_one_impact_entry_per_breaking_change() -> None:
    changes = [
        _breaking_change(id="c1", summary="`Foo` removed"),
        _breaking_change(id="c2", summary="`Unrelated` removed"),
    ]
    out = analyze_impact(_research(breaking_changes=changes), _repo())
    assert [e.breaking_change for e in out.impact_map] == ["c1", "c2"]


# --------------------------------------------------------------------------
# sufficient=true (Q12.1)
# --------------------------------------------------------------------------


def test_sufficient_true_case_requires_full_evidence() -> None:
    research, repo = _perfect()
    out = analyze_impact(research, repo)

    assert out.sufficient is True
    assert out.gaps == []
    assert out.severity == Severity.HIGH  # applied removal of a used symbol
    assert out.confidence == Confidence.HIGH
    # no gap warnings when nothing is hidden
    assert not any(w.kind == "gap" for w in out.warnings)


def test_sufficient_false_when_repo_has_verification_checks_missing() -> None:
    research, repo = _perfect()
    out = analyze_impact(research, repo.model_copy(update={"checks_present": []}))
    assert out.sufficient is False
    assert any("verification" in g.lower() for g in out.gaps)


def test_no_usage_breaking_change_is_sufficient_without_mapped_usage() -> None:
    bc = _breaking_change(
        id="dep-removed-Baz",
        summary="`Baz` removed",
        citation=_citation(snippet="`Baz` removed"),
    )
    research = _research(
        breaking_changes=[bc],
        citations=[bc.citation],
        api_diff=_mechanical_api_diff(removed=["Baz"]),
    )
    repo = _repo(usages=[])  # clean repo, nothing uses Baz
    out = analyze_impact(research, repo)

    assert out.sufficient is True  # no-usage => no-change doesn't require mapped usage
    assert out.gaps == []
    assert out.severity == Severity.LOW  # no-usage breaking changes lower severity
    assert out.impact_map[0].usages == []


# --------------------------------------------------------------------------
# gap cases (Q12.1; never silently sufficient)
# --------------------------------------------------------------------------


def test_gap_no_citation() -> None:
    research, repo = _perfect()
    research = research.model_copy(
        update={"breaking_changes": [_breaking_change(citation=_citation(url=""))]}
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert any("no citation" in g.lower() for g in out.gaps)
    assert out.confidence != Confidence.HIGH  # citation presence matters


def test_gap_missing_version_range() -> None:
    research, repo = _perfect()
    research = research.model_copy(
        update={"breaking_changes": [_breaking_change(affected_versions=[])]}
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert any("version range" in g.lower() for g in out.gaps)


def test_gap_missing_version_range_when_from_to_unknown() -> None:
    research, repo = _perfect()
    out = analyze_impact(research.model_copy(update={"from_version": ""}), repo)
    assert out.sufficient is False
    assert any("version range" in g.lower() for g in out.gaps)


def test_gap_missing_mechanical_diff() -> None:
    research, repo = _perfect()
    out = analyze_impact(research.model_copy(update={"api_diff": {}}), repo)

    assert out.sufficient is False
    assert any("mechanical" in g.lower() for g in out.gaps)
    assert out.confidence != Confidence.HIGH


def test_gap_no_usage_mapping_when_no_usage_can_be_confirmed() -> None:
    """No resolved match AND unresolved/dynamic usage in repo => cannot prove no-usage."""
    research = _research(
        breaking_changes=[_breaking_change(id="c", summary="`Bar` removed")],
        api_diff=_mechanical_api_diff(removed=["Bar"]),
    )
    repo = _repo(
        usages=[_usage(symbol="dep.other", snippet="dep.other()")],
        dynamic_usages=[_dynamic()],
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert any("no usage mapping" in g.lower() for g in out.gaps)


def test_gap_unresolved_usage() -> None:
    research, repo = _perfect()
    repo = _repo(
        usages=[
            _usage(),  # resolved match
            _usage(
                file="dyn.py",
                line=4,
                symbol="dep.Foo",
                unresolved=True,
                snippet="dep.Foo()",
            ),
        ]
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert any("unresolved" in g.lower() for g in out.gaps)
    assert out.confidence != Confidence.HIGH  # unresolved lowers confidence
    assert out.severity in (
        Severity.CRITICAL,
        Severity.HIGH,
    )  # unresolved raises severity


def test_string_kind_usage_counts_as_gap_even_when_unresolved_false() -> None:
    """kind=STRING + unresolved=false matching a symbol: surfaced, not applied, not sufficient."""
    research, repo = _perfect()
    repo = repo.model_copy(
        update={
            "usages": [
                _usage(
                    symbol="dep.Foo",
                    kind=UsageKind.STRING,
                    unresolved=False,
                    snippet='x = "dep.Foo"',
                )
            ]
        }
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert out.gaps  # string-kind usage counts as a gap
    assert any("string" in g.lower() for g in out.gaps)
    # no silent no-usage => no-change; surfaced; not counted as applied
    assert "no change needed in this repo" not in out.impact_map[0].proposed_fix.lower()
    assert out.impact_map[0].usages  # not silently dropped
    assert any(w.kind == "gap" for w in out.warnings)


def test_dynamic_kind_usage_counts_as_gap_even_when_unresolved_false() -> None:
    """kind=DYNAMIC + unresolved=false matching a symbol: surfaced, not applied, not sufficient."""
    research, repo = _perfect()
    repo = repo.model_copy(
        update={
            "usages": [
                _usage(
                    symbol="dep.Foo",
                    kind=UsageKind.DYNAMIC,
                    unresolved=False,
                    snippet="getattr(dep, 'Foo')",
                )
            ]
        }
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert out.gaps
    assert any("dynamic" in g.lower() for g in out.gaps)
    assert "no change needed in this repo" not in out.impact_map[0].proposed_fix.lower()
    assert out.impact_map[0].usages


def test_gap_repo_dynamic_usages_surfaced() -> None:
    research, repo = _perfect()
    out = analyze_impact(
        research, repo.model_copy(update={"dynamic_usages": [_dynamic()]})
    )

    assert out.sufficient is False
    assert any("dynamic" in g.lower() for g in out.gaps)


def test_gap_missing_proposed_fix() -> None:
    """Applied change with no concrete mechanism => no concrete fix => gap."""
    research, repo = _perfect()
    research = research.model_copy(
        update={
            "breaking_changes": [
                _breaking_change(kind="other", summary="`Foo` changed in some way")
            ]
        }
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert any("proposed fix" in g.lower() for g in out.gaps)
    # still not silently dropped: entry present with some proposed_fix text
    assert out.impact_map[0].usages
    assert out.impact_map[0].proposed_fix.strip()


def test_gap_research_gaps_propagated() -> None:
    research, repo = _perfect()
    research = research.model_copy(
        update={"gaps": ["offline mode: no network; results flagged"]}
    )
    out = analyze_impact(research, repo)

    assert out.sufficient is False
    assert "offline mode: no network; results flagged" in out.gaps


def test_every_gap_is_also_a_warning_label() -> None:
    research, repo = _perfect()
    research = research.model_copy(update={"gaps": ["research-level gap"]})
    repo = repo.model_copy(update={"checks_present": []})
    out = analyze_impact(research, repo)

    assert out.gaps
    gap_warnings = [w for w in out.warnings if w.kind == "gap"]
    for gap in out.gaps:
        assert any(w.message == gap for w in gap_warnings), (
            f"gap not surfaced as warning: {gap}"
        )


def test_conflict_between_mechanical_diff_and_prose_is_surfaced() -> None:
    """kind=removed prose about `Foo`, mechanical diff does not flag `Foo` => conflict."""
    research, repo = _perfect()
    research = research.model_copy(
        update={"api_diff": _mechanical_api_diff(removed=[])}
    )
    out = analyze_impact(research, repo)

    assert any(w.kind == "conflict" for w in out.warnings)
    assert any("conflict" in g.lower() or "mechanical" in g.lower() for g in out.gaps)
    assert out.sufficient is False


def test_research_and_repo_warnings_are_propagated() -> None:
    research, repo = _perfect()
    research = research.model_copy(
        update={
            "warnings": [
                WarningLabel(kind="offline", message="research warning", details={})
            ]
        }
    )
    repo = repo.model_copy(
        update={
            "warnings": [WarningLabel(kind="note", message="repo warning", details={})]
        }
    )
    out = analyze_impact(research, repo)
    messages = {w.message for w in out.warnings}
    assert "research warning" in messages
    assert "repo warning" in messages


# --------------------------------------------------------------------------
# no-usage => no-change
# --------------------------------------------------------------------------


def test_no_usage_breaking_change_is_not_applied_change_and_not_dropped() -> None:
    research = _research(breaking_changes=[_breaking_change(summary="`Nope` removed")])
    repo = _repo(usages=[_usage(symbol="dep.Foo")])  # no usage of `Nope`
    out = analyze_impact(research, repo)

    assert len(out.impact_map) == 1  # not silently dropped
    entry = out.impact_map[0]
    assert entry.usages == []
    assert "no change needed in this repo" in entry.proposed_fix.lower()
    assert not any(
        "no usage mapping" in g.lower() for g in out.gaps
    )  # no gap on that basis alone
    assert not any("unresolved" in g.lower() for g in out.gaps)


# --------------------------------------------------------------------------
# severity
# --------------------------------------------------------------------------


def test_severity_assigned() -> None:
    out = analyze_impact(*_perfect())
    assert out.severity == Severity.HIGH


def test_severity_no_usage_lower() -> None:
    research = _research(breaking_changes=[_breaking_change(summary="`Nope` removed")])
    out = analyze_impact(research, _repo(usages=[]))
    assert out.severity == Severity.LOW


def test_severity_unresolved_raises() -> None:
    research, repo = _perfect()
    repo = repo.model_copy(update={"dynamic_usages": [_dynamic()]})
    out = analyze_impact(research, repo)
    assert out.severity == Severity.CRITICAL


def test_severity_deprecated_lower_than_removed() -> None:
    research = _research(
        breaking_changes=[
            _breaking_change(kind="deprecated", summary="`Foo` deprecated")
        ],
        api_diff=_mechanical_api_diff(deprecated={"Foo": "use Bar"}),
    )
    out = analyze_impact(research, _repo())
    assert out.severity == Severity.LOW


def test_severity_nothing_applied_is_low() -> None:
    research = _research(breaking_changes=[])
    out = analyze_impact(research, _repo(usages=[]))
    assert out.severity == Severity.LOW


# --------------------------------------------------------------------------
# confidence
# --------------------------------------------------------------------------


def test_confidence_unverified_lowers_confidence() -> None:
    research, repo = _perfect()
    repo = repo.model_copy(
        update={
            "usages": [_usage(confidence=Confidence.UNVERIFIED), _usage(file="b.py")]
        }
    )
    out = analyze_impact(research, repo)
    assert out.confidence in (Confidence.LOW, Confidence.UNVERIFIED)


def test_no_llm_memory_as_evidence_requires_citation() -> None:
    """A breaking change without a real citation cannot be 'sufficient'."""
    research, repo = _perfect()
    research = research.model_copy(
        update={"breaking_changes": [_breaking_change(citation=_citation(url=""))]}
    )
    out = analyze_impact(research, repo)
    assert out.sufficient is False
