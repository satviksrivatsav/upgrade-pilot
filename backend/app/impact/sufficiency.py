"""Sufficiency evaluation (Q12.1) + mechanical-vs-prose conflicts (Task 11).

sufficient=true only with: cited source + exact version range + mechanical
diff + mapped usages for changes affecting this repo + proposed fix +
verification plan; Impact Analyst judges; separate from post-apply
verification; at insufficient -> gaps flagged; never silently sufficient.
no-usage => no-change breaking changes don't require mapped usage but are
still cited.

Mechanical + verification outrank prose; conflicts surfaced (research
api_diff vs BreakingChange prose). No LLM-memory-as-evidence.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.contracts import BreakingChange, ReleaseResearchOutput, WarningLabel
from app.impact.mapping import breaking_symbols

_UNKNOWN_VERSIONS = {"", "unknown", "n/a", "na", "none", "null", "?", "-", "tbd"}

_CONFLICT_KINDS = {
    "removed",
    "changed-signature",
    "changed",
    "changed-default",
    "renamed",
    "deprecated",
}

_MISSING = object()


def version_known(v: object) -> bool:
    """A non-empty, non-placeholder version string."""
    return isinstance(v, str) and v.strip().lower() not in _UNKNOWN_VERSIONS


def version_range_known(
    research: ReleaseResearchOutput, bc: BreakingChange | None = None
) -> bool:
    """Exact version range known: from/to known + affected_versions known."""
    if not version_known(research.from_version) or not version_known(
        research.to_version
    ):
        return False
    if bc is not None:
        return any(version_known(v) for v in bc.affected_versions)
    return True


def citation_ok(bc: BreakingChange) -> bool:
    """A real traceable citation; no LLM-memory-as-evidence."""
    return bool(bc.citation.url_or_path.strip())


def _mechanical(api_diff: object) -> dict[str, object] | None:
    """Extract the mechanical APIDiff dict from api_diff; None if unavailable."""
    if not isinstance(api_diff, dict) or not api_diff:
        return None
    mech = api_diff.get("mechanical", _MISSING)
    if mech is _MISSING:
        # caller provided a flat mechanical diff
        return api_diff
    if mech is None:
        return None
    if isinstance(mech, dict):
        return mech
    return {"value": mech}


def mechanical_present(research: ReleaseResearchOutput) -> bool:
    """Mechanical diff present (api_diff non-empty; mechanical not None)."""
    return _mechanical(research.api_diff) is not None


def mechanical_changed(research: ReleaseResearchOutput) -> dict[str, tuple[str, str]]:
    """Symbol -> (before, after) for changed-signature entries in the mechanical diff."""
    mech = _mechanical(research.api_diff) or {}
    raw = mech.get("changed", {})
    out: dict[str, tuple[str, str]] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, (list, tuple)) and len(value) == 2:
                out[str(key)] = (str(value[0]), str(value[1]))
    return out


@dataclass
class Requirements:
    """The six Q12.1 sufficiency requirements; Impact Analyst judges."""

    cited_source: bool
    version_range: bool
    mechanical_diff: bool
    usage_mapped_or_no_usage: bool
    proposed_fix: bool
    verification_plan: bool

    def all_met(self) -> bool:
        return (
            self.cited_source
            and self.version_range
            and self.mechanical_diff
            and self.usage_mapped_or_no_usage
            and self.proposed_fix
            and self.verification_plan
        )


def _mech_names(mech: dict[str, object]) -> set[str]:
    names: set[str] = set()
    removed = mech.get("removed", [])
    if isinstance(removed, list):
        names.update(str(x).lower() for x in removed)
    for key in ("changed", "changed_defaults", "deprecated"):
        value = mech.get(key, {})
        if isinstance(value, dict):
            names.update(str(k).lower() for k in value)
    return names | {n.split(".")[-1] for n in names if n}


def detect_conflicts(research: ReleaseResearchOutput) -> list[WarningLabel]:
    """Surface disagreement between documented breaking changes and mechanical diff."""
    mech = _mechanical(research.api_diff)
    if mech is None:
        return []
    conflicts: list[WarningLabel] = []
    mech_all = _mech_names(mech)
    doc_symbols: set[str] = set()
    for bc in research.breaking_changes:
        if bc.source == "mechanical":
            continue
        syms = breaking_symbols(bc)
        doc_symbols.update(s.lower() for s in syms)
        kind = bc.kind.strip().lower()
        if kind in _CONFLICT_KINDS:
            for sym in syms:
                s = sym.lower()
                if not (
                    s in mech_all
                    or s.split(".")[-1] in mech_all
                    or any(s == m or m.endswith("." + s) or s in m for m in mech_all)
                ):
                    conflicts.append(
                        WarningLabel(
                            kind="conflict",
                            message=(
                                f"documented breaking change mentions `{sym}` but "
                                "mechanical diff does not flag it"
                            ),
                            details={
                                "symbol": sym,
                                "documented_kind": bc.kind,
                                "source": bc.source,
                            },
                        )
                    )
    for name in sorted(mech_all):
        if (
            name
            and name not in doc_symbols
            and not any(name.endswith("." + s) for s in doc_symbols)
            and not any(name in w.message.lower() for w in conflicts)
        ):
            conflicts.append(
                WarningLabel(
                    kind="conflict",
                    message=(
                        f"mechanical diff flags `{name}` but no documented breaking "
                        "change mentions it"
                    ),
                    details={"symbol": name},
                )
            )
    return conflicts
