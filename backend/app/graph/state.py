"""Graph-internal typed state.

The locked contract :class:`app.contracts.RunState` is **not modified**. We
subclass it as :class:`GraphState` (still a ``RunState``) adding *graph-only*
channels for worktree handles, retry bookkeeping, evidence-loop bookkeeping,
pre-existing-failure tracking, artifact outputs and interrupt payloads.

Everything stored is JSON-serializable (str/int/bool/list/dict) so LangGraph
checkpointers can snapshot/restore it; non-serializable objects (``Worktree``,
``Baseline``, ``MigrationPlan``, ``RetryResult``) are reconstructed on use.
No model, no API key, no secret ever lives in state (Task 16 invariant): the
per-request LLM is injected at ``config["configurable"]["llm"]``, never here.
"""

from __future__ import annotations

import operator
from typing import Annotated

from pydantic import Field

from app.contracts import RunState

WORKTREE_BASE = ""  # selected local base branch; empty means "resolve from repo"


class GraphState(RunState):
    """``RunState`` + graph-internal channels (locked contract untouched)."""

    # --- worktree (serialized; reconstruct app.gitwork.Worktree on use) -------
    worktree_path: str = ""
    worktree_branch: str = ""
    worktree_base: str = WORKTREE_BASE
    worktree_commit: str = ""
    worktree_repo_head: str = ""

    # --- baseline (serialized app.checks.Baseline) ---------------------------
    checks_present: list[str] = Field(default_factory=list)

    # --- Sufficient Evidence? bounded loop (spec §3, N=2) --------------------
    sufficient: bool = False
    evidence_loop: int = 0
    evidence_attested: bool = False  # user can attest flagged gaps
    request_more: dict | None = None  # last Request-More-Evidence request
    gaps_flagged: list[str] = Field(default_factory=list)
    evidence_bound_reached: bool = False
    evidence_outcome: str = ""

    # --- migration plan (serialized app.migration.MigrationPlan) -------------
    migration_plan: dict | None = None
    migration_outputs: list[dict] = Field(default_factory=list)

    # --- retry loop (Task 14 semantics; N=2 per stage, migration-caused only) -
    retry_budget: int = 2
    retry_feedback: str | None = None
    retry_attempts_used: int = 0
    retry_attempts_log: list[dict] = Field(default_factory=list)
    best_attempt: dict | None = None
    retry_status: str | None = None
    recommended_manual_fixes: list[str] = Field(default_factory=list)
    needs_manual_review: bool = False

    # --- pre-existing-failures modal (spec Q11; separate from gates) ---------
    pre_existing: list[dict] = Field(default_factory=list)
    pre_existing_modal_shown: bool = False
    proceed_with_pre_existing: bool = False
    pre_existing_aborted: bool = False

    # --- approvals / gates (two human-approval gates only; Task 18 persists) --
    gate1_decision: str | None = None
    gate2_decision: str | None = None
    pre_existing_decision: str | None = None

    # --- outputs -------------------------------------------------------------
    retry_result: dict | None = None
    report_path: str | None = None
    evidence_path: str | None = None
    artifacts: dict = Field(default_factory=dict)
    unresolved: list[str] = Field(default_factory=list)
    events: Annotated[list[dict], operator.add] = Field(
        default_factory=list
    )  # supervisor routing trail


__all__ = ["WORKTREE_BASE", "GraphState"]
