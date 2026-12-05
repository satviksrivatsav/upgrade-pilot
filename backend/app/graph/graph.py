"""build_graph: LangGraph supervisor pipeline (spec §3 exact order).

Vendor-free: never imports a vendor package. Compiled once; per-request LLM is
injected at ``config["configurable"]["llm"]`` (Task 16), never in ``RunState``,
never persisted. Checkpointed (LangGraph checkpointer; default in-memory;
Task-3 ``RunStore.save_checkpoint`` persistence is invoked per node when a
``store`` is supplied). Two human-approval gates + a separate pre-existing
modal via ``langgraph.types.interrupt``; resume with ``Command(resume=...)``.
"""

from __future__ import annotations

import asyncio
import functools
import time
from collections.abc import Callable
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.checks import Baseline, capture_baseline
from app.contracts import CheckKind, Direction, RunStatus
from app.gitwork import create_worktree, validate_repo
from app.graph.nodes import GraphDeps, make_nodes
from app.graph.state import WORKTREE_BASE, GraphState
from app.migration import MigrationPlan, apply
from app.retry import migration_caused_count

DEFAULT_RETRY_BUDGET = 2
DEFAULT_EVIDENCE_LOOP_BUDGET = 2

# proceed-with-flagged-gaps (default) OR needs-manual-review; never silently sufficient
EVIDENCE_AT_BOUND_DEFAULT = "proceed-with-flagged-gaps"
_UNSET = object()

CompiledGraph = Any


def build_graph(
    *,
    research_fn: Callable[..., Any] | None = None,
    analyze_fn: Callable[..., Any] | None = None,
    impact_fn: Callable[..., Any] | None = None,
    plan_fn: Callable[..., Any] | None = None,
    apply_fn: Callable[..., Any] | None = None,
    verify_fn: Callable[..., Any] | None = None,
    baseline_fn: Callable[..., Baseline] | None = None,
    validate_fn: Callable[..., Any] | None = None,
    create_worktree_fn: Callable[..., Any] | None = None,
    emit_fn: Callable[..., Any] | None = None,
    upgrade_fn: Any = _UNSET,
    checks: list[CheckKind] | None = None,
    retry_budget: int = DEFAULT_RETRY_BUDGET,
    evidence_loop_budget: int = DEFAULT_EVIDENCE_LOOP_BUDGET,
    evidence_at_bound: str = EVIDENCE_AT_BOUND_DEFAULT,
    c_strict: bool = False,
    add_tests: bool = False,
    checkpointer: Any | None = None,
    store: Any | None = None,
    settings: Any | None = None,
) -> CompiledGraph:
    """Compile the UpgradePilot supervisor graph (state = ``RunState``).

    All collaborators are injectable for tests; defaults are the real
    Task 4/5/7/8/9/10/11/12/13/15 implementations. ``retry_budget`` (Task 14,
    N=2 per verification stage, only migration-caused consumes budget) and
    ``evidence_loop_budget`` (Sufficient Evidence? N=2) are bounded.
    """
    if retry_budget < 0:
        raise ValueError("retry_budget must be >= 0")
    if evidence_loop_budget < 0:
        raise ValueError("evidence_loop_budget must be >= 0")
    deps = GraphDeps(
        research_fn=research_fn or _default_research,
        analyze_fn=analyze_fn or _default_analyze,
        impact_fn=impact_fn or _default_impact,
        plan_fn=plan_fn or _default_plan,
        apply_fn=apply_fn or apply,
        verify_fn=verify_fn or _default_verify,
        baseline_fn=baseline_fn or _default_baseline,
        validate_fn=validate_fn or validate_repo,
        create_worktree_fn=create_worktree_fn or create_worktree,
        emit_fn=emit_fn or _default_emit,
        upgrade_fn=(
            _default_upgrade
            if upgrade_fn is _UNSET and apply_fn is None
            else (None if upgrade_fn is _UNSET else upgrade_fn)
        ),
        checks=checks,
        retry_budget=retry_budget,
        c_strict=c_strict,
        add_tests=add_tests,
        settings=settings,
        store=store,
        evidence_at_bound=evidence_at_bound,
    )

    nodes = make_nodes(deps)
    graph = StateGraph(GraphState)
    # Task 9 / spec §14: wrap each node once with `traced_node` (span +
    # run-id correlation); compose `_timed_node` (Task 6 metric); no routing
    # change. Instrumentation never breaks a node; `asyncio.CancelledError`
    # re-raised.
    from app.observability.tracing import traced_node

    for name, fn in nodes.items():
        graph.add_node(name, traced_node(name, _timed_node(name, fn)))

    graph.add_edge(START, "validate")
    graph.add_edge("validate", "baseline")
    graph.add_edge("baseline", "supervisor")

    # Supervisor: Plan Investigation -> PARALLEL Release Researcher ∥ Repo Analyst
    graph.add_conditional_edges(
        "supervisor",
        _fanout,
        ["research", "repo_analysis"],
    )
    graph.add_edge("research", "impact")
    graph.add_edge("repo_analysis", "impact")
    graph.add_edge("impact", "sufficient_evidence")

    # Sufficient Evidence? bounded N=2 -> Request More Evidence -> Supervisor
    graph.add_conditional_edges(
        "sufficient_evidence",
        _make_evidence_router(evidence_loop_budget),
        {
            "request_more_evidence": "request_more_evidence",
            "generate_migration_plan": "generate_migration_plan",
            "evidence_bound": "evidence_bound",
        },
    )
    graph.add_edge("request_more_evidence", "supervisor")

    # Sufficient Evidence? bound: proceed-with-flagged-gaps OR needs-manual-review
    graph.add_conditional_edges(
        "evidence_bound",
        _evidence_bound_router,
        {
            "generate_migration_plan": "generate_migration_plan",
            "needs_manual_review": "needs_manual_review",
        },
    )

    # Pre-existing-failures modal (separate from gates); skipped when none
    graph.add_conditional_edges(
        "generate_migration_plan",
        _pre_existing_router,
        {"pre_existing": "pre_existing", "gate1": "gate1"},
    )
    graph.add_conditional_edges(
        "pre_existing",
        _pre_existing_decision_router,
        {"cancelled": "cancelled", "gate1": "gate1"},
    )

    # GATE 1 (pre-migration report); reject -> cancelled
    graph.add_conditional_edges(
        "gate1",
        _gate_router("gate1_decision", "migration", "cancelled"),
        {"migration": "migration", "cancelled": "cancelled"},
    )

    # Migration Engineer -> Verification Engineer
    graph.add_edge("migration", "verification")

    # Tests & Checks Pass? -> Retry Budget Left? (N=2/stage; migration-caused only)
    graph.add_conditional_edges(
        "verification",
        _make_retry_router(retry_budget),
        {
            "gate2": "gate2",
            "analyze_failures": "analyze_failures",
            "needs_manual_review": "needs_manual_review",
        },
    )
    graph.add_edge(
        "analyze_failures", "migration"
    )  # Analyze Failures -> feedback -> Migration Engineer
    graph.add_edge("needs_manual_review", "report")

    # GATE 2 (post-patch, after verification passes); reject -> cancelled
    graph.add_conditional_edges(
        "gate2",
        _gate_router("gate2_decision", "report", "cancelled"),
        {"report": "report", "cancelled": "cancelled"},
    )

    # Generate Final Report -> Reviewable Git Patch
    graph.add_edge("report", END)
    graph.add_edge("cancelled", END)

    checkpointer = checkpointer if checkpointer is not None else MemorySaver()
    return graph.compile(checkpointer=checkpointer)


def _timed_node(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Guarded per-node timing metric (Task 6); no routing/behaviour change."""

    @functools.wraps(fn)
    async def _wrapper(*args: Any, **kwargs: Any) -> Any:
        start = time.perf_counter()
        status = "ok"
        try:
            return await fn(*args, **kwargs)
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception:
            status = "error"
            raise
        finally:
            from app.observability.metrics import record_graph_node

            record_graph_node(name, time.perf_counter() - start, status=status)

    return _wrapper


# --- routing -----------------------------------------------------------------
def _fanout(state: Any) -> list[str]:
    return ["research", "repo_analysis"]


def _make_evidence_router(budget: int) -> Callable[[Any], str]:
    def route(state: Any) -> str:
        if _get(state, "sufficient", False):
            return "generate_migration_plan"
        loop = _get(state, "evidence_loop", 0)
        if loop < budget:
            return "request_more_evidence"
        return "evidence_bound"

    return route


def _evidence_bound_router(state: Any) -> str:
    if _get(state, "needs_manual_review", False):
        return "needs_manual_review"
    return "generate_migration_plan"


def _pre_existing_router(state: Any) -> str:
    # generate_migration_plan always wires to pre_existing node; decide here.
    pre = _get(state, "pre_existing", []) or []
    return "pre_existing" if pre else "gate1"


def _pre_existing_decision_router(state: Any) -> str:
    if _get(state, "pre_existing_aborted", False):
        return "cancelled"
    return "gate1"


def _gate_router(
    field: str, approve_target: str, reject_target: str
) -> Callable[[Any], str]:
    def route(state: Any) -> str:
        return (
            approve_target if _get(state, field, None) == "approve" else reject_target
        )

    return route


def _make_retry_router(budget: int) -> Callable[[Any], str]:
    def route(state: Any) -> str:
        v = _verification_of(state)
        if v is None:
            return "needs_manual_review"  # no verification output; never silently green
        if v.passed:
            return "gate2"
        mc = migration_caused_count(v)
        if mc == 0:
            return "needs_manual_review"  # not migration-caused; not retryable; never success
        if _get(state, "retry_attempts_used", 0) < budget:
            return "analyze_failures"
        return "needs_manual_review"  # exhausted -> needs-manual-review, never success

    return route


def _verification_of(state: Any) -> Any:
    from app.contracts import VerificationOutput

    raw = _get(state, "verification", None)
    if raw is None:
        return None
    if isinstance(raw, VerificationOutput):
        return raw
    return VerificationOutput.model_validate(raw)


def _get(state: Any, key: str, default: Any = None) -> Any:
    if isinstance(state, dict):
        return state.get(key, default)
    return getattr(state, key, default)


# --- real Task implementations (defaults; vendor-free) -----------------------
def _default_upgrade(worktree: Any, dep: str, target: str) -> Any:
    """Run controlled uv refresh + sync, then commit the bump for MigrationEngineer."""
    from app.gitwork import commit_attempt
    from app.uv import lock_versions, upgrade_package
    from app.uv.names import normalize

    wt_path = worktree.path if hasattr(worktree, "path") else worktree
    if lock_versions(wt_path).get(normalize(dep)) == target:
        return None  # retry after an earlier uv attempt: no-op is not a new failure
    result = upgrade_package(wt_path, dep, target)
    commit_attempt(worktree, f"uv lock: {dep}=={target}")
    return result


def _default_research(
    dep: str, from_version: str, to_version: str, direction: Direction
) -> Any:
    from app.research import research

    return research(dep, from_version, to_version, direction)


def _default_analyze(worktree_path: str, dep: str) -> Any:
    from app.analysis import analyze_repo

    return analyze_repo(worktree_path, dep)


def _default_impact(research: Any, repo: Any) -> Any:
    from app.impact import analyze_impact

    return analyze_impact(research, repo)


def _default_plan(
    impact: Any, repo_analysis: Any, research: Any, add_tests: bool
) -> MigrationPlan:
    return generate_migration_plan(impact, repo_analysis, research, add_tests=add_tests)


def _default_verify(
    worktree: Any, baseline: Any, checks: Any, toggles: Any, attempts: int
) -> Any:
    from app.verification import verify

    return verify(worktree, baseline, checks, toggles, attempts)


def _default_baseline(worktree_path: str) -> Baseline:
    """Build a clean worktree venv before measuring the unmodified baseline."""
    from app.uv import sync

    sync(worktree_path)
    return capture_baseline(worktree_path)


def _default_emit(worktree: Any, **kwargs: Any) -> Any:
    from app.artifacts_out import emit_artifacts

    return emit_artifacts(worktree, **kwargs)


# late binding for planning (avoids circular import at module load)
def generate_migration_plan(
    impact: Any, repo_analysis: Any, research: Any, *, add_tests: bool = False
) -> MigrationPlan:
    from app.graph.planning import generate_migration_plan as _gmp

    return _gmp(impact, repo_analysis, research, add_tests=add_tests)


__all__ = [
    "DEFAULT_EVIDENCE_LOOP_BUDGET",
    "DEFAULT_RETRY_BUDGET",
    "WORKTREE_BASE",
    "CompiledGraph",
    "RunStatus",
    "build_graph",
]
