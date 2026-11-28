"""Proposed-fix construction for applied breaking changes (Task 11).

Suggested fixes only; the Impact Analyst judges. Concrete mechanical
information (rename target, before->after signature, replacement) is used
when present; otherwise a gap is reported (never silently 'fixed').
"""

from __future__ import annotations

from dataclasses import dataclass

from app.contracts import BreakingChange, Usage
from app.impact.mapping import breaking_symbols, rename_target


@dataclass
class ProposedFix:
    """A suggested fix string plus whether it is mechanically concrete."""

    text: str
    concrete: bool


def _locations(usages: list[Usage]) -> str:
    return ", ".join(f"{u.file}:{u.line}" for u in usages)


def _symbol(bc: BreakingChange) -> str:
    syms = breaking_symbols(bc)
    return syms[0] if syms else bc.id


def proposed_fix(
    bc: BreakingChange,
    usages: list[Usage],
    *,
    applied: bool,
    mechanical_changed: dict[str, tuple[str, str]] | None = None,
) -> ProposedFix:
    """Suggested fix for one breaking change; no-usage => no change needed."""
    sym = _symbol(bc)
    kind = bc.kind.strip().lower()

    if not applied:
        if not usages:
            return ProposedFix(
                text=(
                    f"No change needed in this repo: no usage of `{sym}` was mapped "
                    f"for breaking change '{bc.id}' ({bc.summary.strip()}); "
                    "it is not an applied change."
                ),
                concrete=True,
            )
        # matching usage(s) exist but are not statically resolved to a concrete
        # applied change (kind=string/dynamic or unresolved): NOT no-usage =>
        # no-change; surfaced as a gap; manual review.
        return ProposedFix(
            text=(
                f"Usage(s) of `{sym}` at {_locations(usages)} are not statically "
                "resolvable (kind=string/dynamic or unresolved); not counted as an "
                "applied change and NOT no-usage => no-change; surfaced as gap; "
                "manual review needed."
            ),
            concrete=False,
        )

    locs = _locations(usages)
    target_note = f"at {locs}" if locs else ""

    if kind == "removed":
        return ProposedFix(
            text=(
                f"Remove usage of `{sym}` {target_note}; `{sym}` was removed. "
                "No replacement symbol is asserted by cited evidence; "
                "choose a supported alternative per the citation."
            ),
            concrete=True,
        )

    if kind == "renamed":
        target = rename_target(bc)
        if target:
            return ProposedFix(
                text=f"Rename `{sym}` -> `{target}` at usages {target_note}.",
                concrete=True,
            )
        return ProposedFix(
            text=(
                f"Rename usage of `{sym}` at {locs}; concrete rename target not "
                "determined from cited evidence - manual review needed."
            ),
            concrete=False,
        )

    if kind in ("changed-signature", "changed"):
        before_after = (mechanical_changed or {}).get(sym) or (
            mechanical_changed or {}
        ).get(sym.split(".")[-1])
        detail = f" ({before_after[0]} -> {before_after[1]})" if before_after else ""
        return ProposedFix(
            text=f"Update usage(s) of `{sym}` at {locs} for changed signature/behavior{detail}.",
            concrete=True,
        )

    if kind == "changed-default":
        return ProposedFix(
            text=(
                f"Review default change for `{sym}` at {locs}; set the value "
                "explicitly to preserve prior behavior or adopt the new default."
            ),
            concrete=True,
        )

    if kind == "deprecated":
        return ProposedFix(
            text=(
                f"Migrate usage(s) of deprecated `{sym}` at {locs} to the "
                "supported replacement per the citation before removal."
            ),
            concrete=True,
        )

    # kind 'other' or unknown applied change: no concrete mechanism known
    return ProposedFix(
        text=(
            f"Update usage(s) of `{sym}` at {locs} per cited breaking change; "
            "no concrete mechanical fix could be determined - manual review needed."
        ),
        concrete=False,
    )
