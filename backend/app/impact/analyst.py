"""Impact Analyst (Task 11): mapping + sufficiency + gaps.

Pure function consuming Task 10 ReleaseResearchOutput + Task 8
RepoAnalystOutput -> Task 2 ImpactAnalystOutput.

- map breaking_change -> usages -> proposed_fix (suggested fixes; judges)
- severity; confidence
- sufficient (Q12.1); separate from post-apply verification
- unresolved -> gap; dynamic/unresolved flagged, surfaced, never silently
  skipped; user decides
- no-usage => no-change: breaking change with no mapped usage in this repo
  is not an applied change; not silently dropped; contributes no gap on
  that basis alone; still cited
- no silent skipping: everything is surfaced; every gap is also a
  WarningLabel (kind="gap"); research gaps[] propagated; research +
  repo warnings propagated; conflicts surfaced; no LLM-memory-as-evidence
"""

from __future__ import annotations

from app.contracts import (
    BreakingChange,
    Confidence,
    ImpactAnalystOutput,
    ImpactEntry,
    ReleaseResearchOutput,
    RepoAnalystOutput,
    Usage,
    WarningLabel,
)
from app.impact.fixes import proposed_fix
from app.impact.mapping import (
    NON_RESOLVED_KINDS,
    breaking_symbols,
    dynamic_to_usage,
    map_usages,
    repo_has_unresolved,
    usage_pool,
)
from app.impact.scoring import confidence as score_confidence
from app.impact.scoring import severity as score_severity
from app.impact.sufficiency import (
    Requirements,
    citation_ok,
    detect_conflicts,
    mechanical_changed,
    mechanical_present,
    version_known,
    version_range_known,
)


def _gap_usage(u: Usage) -> str:
    why = (
        "unresolved"
        if u.unresolved
        else f"kind={u.kind.value} not statically resolvable"
    )
    return (
        f"unresolved usage at {u.file}:{u.line} symbol={u.symbol!r} kind={u.kind.value}; "
        f"{why}; cannot be pinned statically; surfaced with confidence; user decides"
    )


def analyze_impact(
    research: ReleaseResearchOutput, repo: RepoAnalystOutput
) -> ImpactAnalystOutput:
    """Map breaking changes to repo usages + proposed fixes; judge sufficiency + gaps."""
    gaps: list[str] = []
    warnings: list[WarningLabel] = []

    def add_gap(
        message: str, *, kind: str = "gap", details: dict[str, object] | None = None
    ) -> None:
        gaps.append(message)
        warnings.append(WarningLabel(kind=kind, message=message, details=details or {}))

    # ---- propagate research + repo signals (no silent skipping) -------------
    for g in research.gaps:
        add_gap(g, details={"source": "research"})
    warnings.extend(research.warnings)
    warnings.extend(repo.warnings)

    # ---- repo-level unresolved + dynamic usages are gaps --------------------
    pool = usage_pool(repo)
    for u in pool:
        if u.unresolved or u.kind in NON_RESOLVED_KINDS:
            add_gap(
                _gap_usage(u),
                details={
                    "file": u.file,
                    "line": u.line,
                    "symbol": u.symbol,
                    "kind": u.kind.value,
                },
            )
    for d in repo.dynamic_usages:
        add_gap(
            f"dynamic usage at {d.file}:{d.line} expression={d.expression!r} "
            f"reason={d.reason}; unresolved; surfaced with confidence; user decides",
            details={"file": d.file, "line": d.line, "expression": d.expression},
        )

    repo_unresolved = repo_has_unresolved(repo)
    has_dynamic = bool(repo.dynamic_usages)
    has_unresolved = repo_unresolved or has_dynamic

    # ---- per-breaking-change mapping + proposed fix -------------------------
    breaking = research.breaking_changes
    mech_changed = mechanical_changed(research)

    impact_map: list[ImpactEntry] = []
    applied_changes: list[BreakingChange] = []
    matched_usages: list[Usage] = []
    fixes_ok = True

    for bc in breaking:
        mapping = map_usages(bc, repo)
        applied = mapping.applied

        # no-usage => no-change vs cannot-confirm-no-usage
        if not applied and not mapping.any_usage and repo_unresolved:
            syms = breaking_symbols(bc) or [bc.id]
            add_gap(
                f"no usage mapping for breaking change '{bc.id}' (symbol(s) {syms}); "
                "no resolved usage mapped, but unresolved/dynamic usages in this repo "
                "cannot rule out an affected usage; user decides",
                details={"breaking_change": bc.id, "symbols": syms},
            )

        matching = (
            list(mapping.resolved)
            + list(mapping.unresolved)
            + [dynamic_to_usage(d) for d in mapping.dynamic]
        )
        fix = proposed_fix(
            bc,
            matching,
            applied=applied,
            mechanical_changed=mech_changed,
        )
        if not fix.text.strip():
            add_gap(
                f"missing proposed fix for breaking change '{bc.id}'",
                details={"breaking_change": bc.id},
            )
            fixes_ok = False
        if applied:
            if not fix.concrete:
                add_gap(
                    f"missing proposed fix for breaking change '{bc.id}': no concrete "
                    "mechanical fix could be determined from cited evidence",
                    details={"breaking_change": bc.id},
                )
                fixes_ok = False
            applied_changes.append(bc)
            matched_usages.extend(mapping.resolved)
            matched_usages.extend(mapping.unresolved)

        impact_map.append(
            ImpactEntry(
                breaking_change=bc.id,
                usages=matching,
                proposed_fix=fix.text,
            )
        )

    # ---- Q12.1 requirements -------------------------------------------------
    cited = [citation_ok(bc) for bc in breaking]
    any_cited = any(cited) if breaking else False
    any_uncited = any(not c for c in cited)
    for bc, ok in zip(breaking, cited, strict=True):
        if not ok:
            add_gap(
                f"no citation for breaking change '{bc.id}': no traceable cited source; "
                "no LLM-memory-as-evidence",
                details={"breaking_change": bc.id},
            )

    version_range_ok = bool(breaking) and version_range_known(research)
    for bc in breaking:
        if not version_range_known(research, bc):
            version_range_ok = False
            add_gap(
                f"missing version range for breaking change '{bc.id}': exact from/to "
                "unknown or affected_versions empty",
                details={
                    "breaking_change": bc.id,
                    "from_version": research.from_version,
                    "to_version": research.to_version,
                    "affected_versions": list(bc.affected_versions),
                },
            )
    if not (
        version_known(research.from_version) and version_known(research.to_version)
    ):
        version_range_ok = False
        add_gap(
            "missing version range: from_version/to_version not known",
            details={
                "from_version": research.from_version,
                "to_version": research.to_version,
            },
        )

    mechanical_ok = mechanical_present(research)
    if not mechanical_ok:
        add_gap(
            "missing mechanical diff: research api_diff is empty / no mechanical API diff; "
            "mechanical + verification outrank prose",
            details={"dep": research.dep},
        )

    verification_ok = bool(repo.checks_present)
    if not verification_ok:
        add_gap(
            "no verification checks available: checks_present is empty; no verification "
            "plan; sufficiency separate from post-apply verification but requires a plan",
            details={"checks_present": []},
        )

    if not breaking:
        add_gap(
            "no breaking changes extracted; cannot confirm nothing to migrate; verify manually",
            details={"dep": research.dep},
        )

    # ---- conflicts (mechanical + verification outrank prose) ----------------
    conflicts = detect_conflicts(research)
    for w in conflicts:
        add_gap(w.message, details=w.details)  # kind="gap"
        warnings.append(w)  # kind="conflict"

    # ---- assemble -----------------------------------------------------------
    requirements = Requirements(
        cited_source=bool(breaking) and all(cited),
        version_range=version_range_ok,
        mechanical_diff=mechanical_ok,
        usage_mapped_or_no_usage=True,  # applied => resolved match; no-usage => no-change
        proposed_fix=fixes_ok,
        verification_plan=verification_ok,
    )

    sev = score_severity(applied_changes, has_unresolved=has_unresolved)
    conf = score_confidence(
        breaking_changes=len(breaking),
        any_cited=any_cited,
        any_uncited=any_uncited,
        mechanical_present=mechanical_ok,
        has_unresolved=has_unresolved,
        has_gaps=bool(gaps),
        has_conflicts=bool(conflicts),
        weak_usage_confidence=_weak_usage_confidence(matched_usages),
        verification_available=verification_ok,
    )

    unique_gaps = _dedupe(gaps)
    unique_warnings = _dedupe_warnings(warnings)

    sufficient = requirements.all_met() and not unique_gaps

    return ImpactAnalystOutput(
        impact_map=impact_map,
        severity=sev,
        confidence=conf,
        sufficient=sufficient,
        gaps=unique_gaps,
        warnings=unique_warnings,
    )


def _weak_usage_confidence(matched: list[Usage]) -> bool:
    """Any applied breaking change relies on a low/unverified usage match."""
    weak = {Confidence.LOW, Confidence.UNVERIFIED}
    return any(u.confidence in weak for u in matched)


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _dedupe_warnings(items: list[WarningLabel]) -> list[WarningLabel]:
    seen: set[tuple[str, str]] = set()
    out: list[WarningLabel] = []
    for w in items:
        key = (w.kind, w.message)
        if key not in seen:
            seen.add(key)
            out.append(w)
    return out
