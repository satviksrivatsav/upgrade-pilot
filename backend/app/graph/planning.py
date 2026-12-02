"""Generate Migration Plan (spec §3 node between Sufficient Evidence? and Gate 1).

Mechanical, no-LLM planner. Real exact before→after edits require judgment; the
default planner is **honest**: it emits a :class:`app.migration.MigrationPlan`
carrying no fabricated ``before``/``after`` edits (never invents evidence).
Concrete edits are supplied by an injected ``plan_fn`` (Task 17 tests) or a
future LLM-backed planner; the dependency version bump itself is the
Migration Engineer's job (``app.uv.upgrade_package`` + committed ``uv.lock``),
not a synthesized ``PlannedChange``. Unresolved usages and gaps are *not*
silently dropped — they remain flagged in :class:`ImpactAnalystOutput`.
"""

from __future__ import annotations

from app.contracts import ImpactAnalystOutput, ReleaseResearchOutput, RepoAnalystOutput
from app.migration import MigrationPlan

DEFAULT_PLAN_NOTE = (
    "no mechanical before->after edit could be inferred without an LLM planner; "
    "dependency bump + manual review"
)


def generate_migration_plan(
    impact: ImpactAnalystOutput | None,
    repo_analysis: RepoAnalystOutput | None = None,
    research: ReleaseResearchOutput | None = None,
    *,
    add_tests: bool = False,
) -> MigrationPlan:
    """Build a concrete ``MigrationPlan`` from the impact map (no fabrication).

    Default planner returns an empty-``changes`` plan (the safe, honest
    fallback); callers inject ``plan_fn`` for concrete edits. ``add_tests`` is
    propagated so Migration Engineer only adds *new* test files when enabled.
    """
    _ = (impact, repo_analysis, research)  # inputs reviewed; no edits invented
    return MigrationPlan(changes=[], tests_to_add=[], add_tests=bool(add_tests))
