"""LangGraph node implementations (spec §3 order; vendor-free).

Nodes are async closures built by :func:`make_nodes`. Every node returns a
*partial* state update. No vendor package is imported; the per-request LLM is
injected at ``config["configurable"]["llm"]`` (Task 16) and never touches
``RunState``/checkpoints. No silent anything: every routing decision appends
to ``events``; pre-existing/unresolved/gaps stay flagged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langgraph.types import interrupt

from app.checks import Baseline
from app.contracts import (
    AppliedChange,
    CheckKind,
    CheckToggles,
    Direction,
    FailureAnalysis,
    FailureClass,
    MigrationEngineerOutput,
    RunStatus,
    VerificationOutput,
    WarningLabel,
)
from app.gates import (
    GATE1 as _GATE1,
)
from app.gates import (
    GATE2 as _GATE2,
)
from app.gates import (
    PRE_EXISTING_GATE as _PRE_EXISTING_GATE,
)
from app.gates import (
    Approval,
    normalize_decision,
    normalize_pre_existing,
    pre_existing_payload,
    record_approval,
    request_gate,
)
from app.graph._util import get, worktree_from_state
from app.migration import MigrationPlan
from app.retry import (
    RetryAttempt,
    RetryResult,
    build_feedback,
    migration_caused_count,
    score,
)

# Supervisor "Request More Evidence" request types (spec §3).
REQUEST_TYPES = ("research", "rescan", "re-analyze", "clarify")

GATE1 = _GATE1
GATE2 = _GATE2
PRE_EXISTING_GATE = _PRE_EXISTING_GATE


# --- serialization helpers ---------------------------------------------------
def _dump(model: Any) -> Any:
    if model is None:
        return None
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="json")
    return model


def _warnings_of(state: Any) -> list[WarningLabel]:
    return [WarningLabel.model_validate(w) for w in get(state, "warnings", []) or []]


def _evidence_of(state: Any) -> list[dict]:
    return list(get(state, "evidence", []) or [])


def _applied_of(state: Any) -> list[AppliedChange]:
    return [
        AppliedChange.model_validate(a) for a in get(state, "applied_changes", []) or []
    ]


def _baseline_of(state: Any) -> Baseline:
    raw = get(state, "baseline", {}) or {}
    return Baseline(
        results=[_check_result(r) for r in raw.get("results", [])],
        pre_existing=[
            FailureAnalysis.model_validate(f) for f in raw.get("pre_existing", [])
        ],
        original_tests_hash=raw.get("original_tests_hash", ""),
    )


def _check_result(raw: Any) -> Any:
    from app.contracts import CheckResult

    return CheckResult.model_validate(raw)


def _checks_present(state: Any) -> list[CheckKind]:
    out: list[CheckKind] = []
    for k in get(state, "checks_present", []) or []:
        out.append(CheckKind(k))
    return out


def _toggles_of(state: Any) -> CheckToggles:
    t = get(state, "toggles", None)
    base = CheckToggles.model_validate(
        t.model_dump() if hasattr(t, "model_dump") else (t or {})
    )
    return base


def _direction_of(state: Any) -> Direction:
    d = get(state, "direction", Direction.SAME)
    return Direction(d.value if isinstance(d, Direction) else d)


def _norm_decision(resume: Any, *, kind: str) -> str:
    """Normalize a gate resume value. **Safe default = reject** (Task 18 `app.gates`).

    Requires explicit approval; unknown/empty/missing/garbage -> reject;
    ``approve: false`` -> reject. For pre-existing use `_norm_pre_existing`.
    """
    return normalize_decision(resume, kind=kind)


def _resume_field(resume: Any, key: str, default: str) -> str:
    if isinstance(resume, dict):
        v = resume.get(key)
        return str(v) if v is not None else default
    return default


def _norm_pre_existing(resume: Any) -> tuple[str, bool]:
    """Pre-existing modal (Task 18 `app.gates`). **Safe default = abort**."""
    return normalize_pre_existing(resume)


@dataclass
class GraphDeps:
    """Injected collaborators; real Task implementations are the defaults."""

    research_fn: Any
    analyze_fn: Any
    impact_fn: Any
    plan_fn: Any
    apply_fn: Any
    verify_fn: Any
    baseline_fn: Any
    validate_fn: Any
    create_worktree_fn: Any
    emit_fn: Any
    upgrade_fn: Any | None
    checks: list[CheckKind] | None
    retry_budget: int = 2
    c_strict: bool = False
    add_tests: bool = False
    settings: Any = None
    store: Any | None = None
    evidence_at_bound: str = "proceed-with-flagged-gaps"


def make_nodes(deps: GraphDeps) -> dict[str, Any]:
    """Build the node functions (async; vendor-free)."""

    async def _persist(state: Any, key: str, value: Any, run_id: str) -> None:
        if deps.store is not None and run_id:
            await deps.store.save_checkpoint(run_id, key, value)

    def _event(state: Any, name: str, detail: dict | None = None) -> list[dict]:
        # returns ONLY the new event; a list-append reducer merges concurrent branches
        return [{"node": name, **(detail or {})}]

    # --- validate ------------------------------------------------------------
    async def validate(state: Any) -> dict:
        repo_path = get(state, "repo_path", "")
        run_id = get(state, "run_id", "") or "run"
        dep = get(state, "dep", "")
        info = deps.validate_fn(repo_path)
        base = get(state, "worktree_base", "") or info.main_branch or "main"
        wt = deps.create_worktree_fn(
            info,
            run_id,
            dep,
            get(state, "from_version", ""),
            get(state, "to_version", ""),
            base=base,
            settings=deps.settings,
        )
        update = {
            "current_node": "validate",
            "worktree_path": str(wt.path),
            "worktree_branch": wt.branch,
            "worktree_base": wt.base or base,
            "worktree_commit": wt.commit or "",
            "worktree_repo_head": wt.repo.head or info.head or "",
            "events": _event(
                state,
                "validate",
                {"worktree": str(wt.path), "branch": wt.branch, "base": wt.base or base},
            ),
        }
        await _persist(state, "validate", update, run_id)
        return update

    # --- baseline ------------------------------------------------------------
    async def baseline(state: Any) -> dict:
        wt_path = get(state, "worktree_path", "")
        base = deps.baseline_fn(wt_path)
        serial = {
            "results": [_dump(r) for r in base.results],
            "pre_existing": [_dump(f) for f in base.pre_existing],
            "original_tests_hash": base.original_tests_hash,
        }
        pre = [_dump(f) for f in base.pre_existing]
        # checks discovery: never silently swallowed; not silently green
        discovery_failed = False
        if deps.checks is not None:
            checks = list(deps.checks)
        else:
            try:
                checks = list(_discover(wt_path))
            except Exception as exc:  # noqa: BLE001 - surfaced, not silently green
                checks = []
                discovery_failed = True
                discovery_error = str(exc)
        # propagate discovered available checks into toggles (never silently off)
        toggles = _toggles_of(state)
        toggles.available_checks = [CheckKind(c) for c in checks]
        toggles.c_strict = bool(toggles.c_strict) or bool(deps.c_strict)
        toggles.add_tests = bool(toggles.add_tests) or bool(deps.add_tests)
        base_warnings = _warnings_of(state)
        if discovery_failed:
            base_warnings = base_warnings + [
                WarningLabel(
                    kind="check-discovery-failed",
                    message=locals().get("discovery_error") or "check discovery failed",
                    details={},
                )
            ]
        update = {
            "current_node": "baseline",
            "baseline": serial,
            "pre_existing": pre,
            "checks_present": [c.value for c in checks],
            "original_tests_hash": base.original_tests_hash,
            "toggles": toggles.model_dump(mode="json"),
            "warnings": [_dump(w) for w in base_warnings],
            "events": _event(
                state,
                "baseline",
                {
                    "pre_existing": len(pre),
                    "checks": [c.value for c in checks],
                    "discovery_failed": discovery_failed,
                },
            ),
        }
        run_id = get(state, "run_id", "")
        await _persist(state, "baseline", update, run_id)
        return update

    # --- supervisor: plan investigation + routing + re-entry -----------------
    async def supervisor(state: Any) -> dict:
        loop = get(state, "evidence_loop", 0)
        req = get(state, "request_more", None)
        update = {
            "current_node": "supervisor",
            "events": _event(
                state,
                "supervisor",
                {"evidence_loop": loop, "reentered": bool(req), "request_more": req},
            ),
        }
        run_id = get(state, "run_id", "")
        await _persist(state, "supervisor", update, run_id)
        return update

    # --- parallel researchers ------------------------------------------------
    async def research(state: Any) -> dict:
        out = deps.research_fn(
            get(state, "dep", ""),
            get(state, "from_version", ""),
            get(state, "to_version", ""),
            _direction_of(state),
        )
        update = {"research": _dump(out), "events": _event(state, "research")}
        await _persist(state, "research", update, get(state, "run_id", ""))
        return update

    async def repo_analysis(state: Any) -> dict:
        out = deps.analyze_fn(get(state, "worktree_path", ""), get(state, "dep", ""))
        update = {"repo_analysis": _dump(out), "events": _event(state, "repo_analysis")}
        await _persist(state, "repo_analysis", update, get(state, "run_id", ""))
        return update

    # --- impact --------------------------------------------------------------
    async def impact(state: Any) -> dict:
        from app.contracts import ReleaseResearchOutput, RepoAnalystOutput

        research = (
            ReleaseResearchOutput.model_validate(get(state, "research"))
            if get(state, "research")
            else None
        )
        repo = (
            RepoAnalystOutput.model_validate(get(state, "repo_analysis"))
            if get(state, "repo_analysis")
            else None
        )
        out = deps.impact_fn(research, repo)
        update = {
            "current_node": "impact",
            "impact": _dump(out),
            "events": _event(state, "impact"),
        }
        await _persist(state, "impact", update, get(state, "run_id", ""))
        return update

    # --- Sufficient Evidence? bounded N=2 ------------------------------------
    async def sufficient_evidence(state: Any) -> dict:
        from app.contracts import ImpactAnalystOutput

        impact_out = (
            ImpactAnalystOutput.model_validate(get(state, "impact"))
            if get(state, "impact")
            else None
        )
        sufficient = (
            bool(getattr(impact_out, "sufficient", False)) if impact_out else False
        )
        gaps = (
            list(getattr(impact_out, "gaps", []) or [])
            if impact_out
            else ["no impact analysis"]
        )
        # unresolved usages always count as gaps (never silently skipped)
        unresolved = _unresolved(state)
        for u in unresolved:
            if u not in gaps:
                gaps.append(u)
        _unresolved_list = list(unresolved)
        _unresolved_list = list(unresolved)
        if sufficient and not gaps:
            update = {
                "current_node": "sufficient_evidence",
                "sufficient": True,
                "gaps": [],
                "evidence_outcome": "sufficient",
                "events": _event(state, "sufficient_evidence", {"sufficient": True}),
            }
        else:
            update = {
                "current_node": "sufficient_evidence",
                "sufficient": False,
                "gaps": gaps,
                "gaps_flagged": gaps,
                "events": _event(
                    state, "sufficient_evidence", {"sufficient": False, "gaps": gaps}
                ),
            }
        await _persist(state, "sufficient_evidence", update, get(state, "run_id", ""))
        return update

    async def request_more_evidence(state: Any) -> dict:
        loop = get(state, "evidence_loop", 0) + 1
        gaps = list(get(state, "gaps", []) or [])
        req_type = REQUEST_TYPES[(loop - 1) % len(REQUEST_TYPES)]
        req = {
            "request_type": req_type,
            "gaps": gaps,
            "loop": loop,
            "request_more": True,
        }
        update = {
            "current_node": "request_more_evidence",
            "evidence_loop": loop,
            "request_more": req,
            "events": _event(state, "request_more_evidence", req),
        }
        await _persist(state, "request_more_evidence", update, get(state, "run_id", ""))
        return update

    # --- generate migration plan --------------------------------------------
    async def generate_migration_plan_node(state: Any) -> dict:
        from app.contracts import (
            ImpactAnalystOutput,
            ReleaseResearchOutput,
            RepoAnalystOutput,
        )

        impact_out = (
            ImpactAnalystOutput.model_validate(get(state, "impact"))
            if get(state, "impact")
            else None
        )
        repo = (
            RepoAnalystOutput.model_validate(get(state, "repo_analysis"))
            if get(state, "repo_analysis")
            else None
        )
        research = (
            ReleaseResearchOutput.model_validate(get(state, "research"))
            if get(state, "research")
            else None
        )
        toggles = _toggles_of(state)
        plan = deps.plan_fn(impact_out, repo, research, bool(toggles.add_tests))
        update = {
            "current_node": "generate_migration_plan",
            "migration_plan": _dump(plan),
            "events": _event(
                state,
                "generate_migration_plan",
                {"changes": len(getattr(plan, "changes", []) or [])},
            ),
        }
        await _persist(
            state, "generate_migration_plan", update, get(state, "run_id", "")
        )
        return update

    # --- pre-existing-failures modal (separate from gates; Q11) --------------
    async def pre_existing(state: Any) -> dict:
        pre = list(get(state, "pre_existing", []) or [])
        req = request_gate(
            get(state, "run_id", ""), PRE_EXISTING_GATE, pre_existing_payload(pre)
        )
        resume = interrupt(req.payload)
        decision, attest = _norm_pre_existing(resume)
        proceed = decision == "proceed"
        run_id = get(state, "run_id", "")
        await record_approval(
            deps.store,
            run_id,
            Approval(
                gate=PRE_EXISTING_GATE,
                decision=decision,
                user=_resume_field(resume, "user", "local"),
                notes=_resume_field(resume, "notes", ""),
            ),
        )
        update = {
            "current_node": "pre_existing",
            "pre_existing_modal_shown": True,
            "pre_existing_decision": decision,
            "proceed_with_pre_existing": proceed,
            "pre_existing_aborted": not proceed,
            "evidence_attested": bool(get(state, "evidence_attested", False)) or attest,
            "events": _event(
                state, "pre_existing", {"decision": decision, "count": len(pre)}
            ),
        }
        await _persist(state, "pre_existing", update, run_id)
        return update

    # --- GATE 1 --------------------------------------------------------------
    async def gate1(state: Any) -> dict:
        payload = {
            "gate": GATE1,
            "kind": "pre-migration-report",
            "migration_plan": get(state, "migration_plan"),
            "impact": get(state, "impact"),
            "gaps": get(state, "gaps", []),
            "gaps_flagged": get(state, "gaps_flagged", []),
            "sufficient": get(state, "sufficient", False),
            "evidence_outcome": get(state, "evidence_outcome", ""),
            "pre_existing": get(state, "pre_existing", []),
            "proceed_with_pre_existing": get(state, "proceed_with_pre_existing", False),
            "original_tests_hash": get(state, "original_tests_hash", ""),
            "persistent_warning": True,
            "message": "review pre-migration report; approve->migrate / reject->cancelled",
            "options": ["approve", "reject"],
        }
        req = request_gate(get(state, "run_id", ""), GATE1, payload)
        resume = interrupt(req.payload)
        decision = _norm_decision(resume, kind=GATE1)
        run_id = get(state, "run_id", "")
        await record_approval(
            deps.store,
            run_id,
            Approval(
                gate=GATE1,
                decision=decision,
                user=_resume_field(resume, "user", "local"),
                notes=_resume_field(resume, "notes", ""),
            ),
        )
        update = {
            "current_node": "gate1",
            "gate1_decision": decision,
            "decision": decision,
            "events": _event(state, "gate1", {"decision": decision}),
        }
        await _persist(state, "gate1", update, run_id)
        return update

    # --- Migration Engineer --------------------------------------------------
    async def migration(state: Any) -> dict:
        wt = worktree_from_state(state)
        raw_plan = get(state, "migration_plan") or {}
        plan = MigrationPlan.model_validate(raw_plan)
        feedback = get(state, "retry_feedback", None)
        applied_before = _applied_of(state)
        # Bump the named dep + regenerate uv.lock (only named dep; Task 5) when
        # using the real applier; injected apply_fn owners control their own bump.
        if deps.upgrade_fn is not None:
            try:
                deps.upgrade_fn(wt, get(state, "dep", ""), get(state, "to_version", ""))
            except Exception as exc:  # noqa: BLE001 - surfaced, never silent
                # uv bump failure is migration-caused; record, do not swallow
                out = MigrationEngineerOutput(
                    applied_changes=[],
                    commits=[],
                    tests_added=[],
                    notes=f"uv upgrade_package failed: {exc}",
                    warnings=[
                        WarningLabel(
                            kind="uv-upgrade-failed", message=str(exc), details={}
                        )
                    ],
                )
                attempt_n = get(state, "attempts", 0) + 1
                update = {
                    "current_node": "migration",
                    "applied_changes": [_dump(a) for a in applied_before],
                    "attempts": attempt_n,
                    "migration_outputs": list(get(state, "migration_outputs", []) or [])
                    + [_dump(out)],
                    "events": _event(state, "migration", {"uv_upgrade_failed": True}),
                }
                await _persist(state, "migration", update, get(state, "run_id", ""))
                return update
        try:
            out = deps.apply_fn(plan, wt, feedback)
        except Exception as exc:  # noqa: BLE001 - C3: surfaced as migration-caused, not propagated silently
            out = MigrationEngineerOutput(
                applied_changes=[],
                commits=[],
                tests_added=[],
                notes=f"apply_fn failed: {exc}",
                warnings=[
                    WarningLabel(kind="apply-failed", message=str(exc), details={})
                ],
            )
            new_applied = applied_before
            apply_failed = True
        else:
            new_applied = applied_before + list(out.applied_changes)
            apply_failed = False
        attempt_n = get(state, "attempts", 0) + 1
        warnings = _warnings_of(state) + list(out.warnings)  # I4: never dropped
        update = {
            "current_node": "migration",
            "applied_changes": [_dump(a) for a in new_applied],
            "attempts": attempt_n,
            "migration_outputs": list(get(state, "migration_outputs", []) or [])
            + [_dump(out)],
            "warnings": [_dump(w) for w in warnings],
            "retry_budget": deps.retry_budget,
            "events": _event(
                state,
                "migration",
                {
                    "attempt": attempt_n,
                    "commits": out.commits,
                    "retry_feedback": bool(feedback),
                    "apply_failed": apply_failed,
                },
            ),
        }
        await _persist(state, "migration", update, get(state, "run_id", ""))
        return update

    # --- Verification Engineer ----------------------------------------------
    async def verification(state: Any) -> dict:
        wt = worktree_from_state(state)
        baseline = _baseline_of(state)
        checks = _checks_present(state)
        toggles = _toggles_of(state)
        attempts_prior = len(get(state, "retry_attempts_log", []) or [])
        # If Migration Engineer reported a uv-upgrade failure, synthesize a
        # migration-caused verification (never silently green).
        mig_outputs = list(get(state, "migration_outputs", []) or [])
        uv_failed = bool(
            mig_outputs
            and isinstance(mig_outputs[-1], dict)
            and "uv upgrade_package failed" in (mig_outputs[-1].get("notes") or "")
        )
        apply_failed = bool(
            mig_outputs
            and isinstance(mig_outputs[-1], dict)
            and (
                "apply_fn failed" in (mig_outputs[-1].get("notes") or "")
                or any(
                    w.get("kind") == "apply-failed"
                    for w in (mig_outputs[-1].get("warnings") or [])
                    if isinstance(w, dict)
                )
            )
        )
        if uv_failed or apply_failed:
            out = VerificationOutput(
                per_check_results=[],
                passed=False,
                failure_analysis=[
                    FailureAnalysis(
                        check=CheckKind.PYTEST,
                        location=str(wt.path),
                        root_cause="uv upgrade_package failed; dependency not bumped",
                        classification=FailureClass.MIGRATION_CAUSED,
                        suggested_fix="resolve uv.lock / pin / network; re-run migration",
                    )
                ],
                regressions_vs_baseline=["uv"],
                pre_existing=[],
                attempts=attempts_prior + 1,
                original_tests_hash=get(state, "original_tests_hash", ""),
                warnings=[],
            )
        else:
            out = deps.verify_fn(wt, baseline, checks, toggles, attempts_prior)
        # applied changes produced in this attempt (last migration output)
        last_applied: list[AppliedChange] = []
        if mig_outputs and isinstance(mig_outputs[-1], dict):
            last_applied = [
                AppliedChange.model_validate(a)
                for a in mig_outputs[-1].get("applied_changes", []) or []
            ]
        commits: list[str] = []
        if mig_outputs and isinstance(mig_outputs[-1], dict):
            commits = list(mig_outputs[-1].get("commits", []) or [])
        attempt = RetryAttempt(
            attempt=attempts_prior + 1,
            verification=out,
            applied_changes=last_applied,
            commits=commits,
            feedback=get(state, "retry_feedback", None),
            snapshot=None,
        )
        log = list(get(state, "retry_attempts_log", []) or []) + [
            _attempt_dump(attempt)
        ]
        # keep best-verified attempt (Task 14 score)
        best = get(state, "best_attempt", None)
        best_obj = _attempt_from_dump(best) if best else None
        if best_obj is None or score(attempt) > score(best_obj):
            best = _attempt_dump(attempt)
        # propagate verification warnings (pre-existing/flaky/originals) — never hidden
        warnings = _warnings_of(state) + list(out.warnings)
        update = {
            "current_node": "verification",
            "verification": _dump(out),
            "original_tests_hash": out.original_tests_hash
            or get(state, "original_tests_hash", ""),
            "retry_attempts_log": log,
            "best_attempt": best,
            "warnings": [_dump(w) for w in warnings],
            "events": _event(
                state,
                "verification",
                {
                    "passed": out.passed,
                    "migration_caused": migration_caused_count(out),
                    "attempt": attempt.attempt,
                },
            ),
        }
        await _persist(state, "verification", update, get(state, "run_id", ""))
        return update

    # --- analyze failures (= Verification Engineer) -> feedback --------------
    async def analyze_failures(state: Any) -> dict:
        from app.contracts import VerificationOutput

        v = (
            VerificationOutput.model_validate(get(state, "verification"))
            if get(state, "verification")
            else None
        )
        feedback = build_feedback(v) if v else "no verification output"
        used = get(state, "retry_attempts_used", 0) + 1
        update = {
            "current_node": "analyze_failures",
            "retry_feedback": feedback,
            "retry_attempts_used": used,
            "events": _event(
                state,
                "analyze_failures",
                {
                    "migration_caused": migration_caused_count(v) if v else 0,
                    "retry_attempts_used": used,
                },
            ),
        }
        await _persist(state, "analyze_failures", update, get(state, "run_id", ""))
        return update

    # --- needs-manual-review -------------------------------------------------
    async def needs_manual_review(state: Any) -> dict:
        from app.contracts import VerificationOutput

        v = (
            VerificationOutput.model_validate(get(state, "verification"))
            if get(state, "verification")
            else None
        )
        fixes = _recommended(state)
        update = {
            "current_node": "needs_manual_review",
            "needs_manual_review": True,
            "retry_status": RunStatus.NEEDS_MANUAL_REVIEW.value,
            "status": RunStatus.NEEDS_MANUAL_REVIEW,
            "recommended_manual_fixes": fixes,
            "events": _event(
                state,
                "needs_manual_review",
                {"migration_caused": migration_caused_count(v) if v else 0},
            ),
        }
        await _persist(state, "needs_manual_review", update, get(state, "run_id", ""))
        return update

    # --- GATE 2 --------------------------------------------------------------
    async def gate2(state: Any) -> dict:
        payload = {
            "gate": GATE2,
            "kind": "post-patch",
            "verification": get(state, "verification"),
            "applied_changes": get(state, "applied_changes", []),
            "pre_existing": get(state, "pre_existing", []),
            "proceed_with_pre_existing": get(state, "proceed_with_pre_existing", False),
            "needs_manual_review": get(state, "needs_manual_review", False),
            "retry_attempts_used": get(state, "retry_attempts_used", 0),
            "retry_budget": get(state, "retry_budget", 2),
            "best_attempt": get(state, "best_attempt"),
            "persistent_warning": True,
            "message": "verification passed; approve->final report / reject->cancelled",
            "options": ["approve", "reject"],
        }
        req = request_gate(get(state, "run_id", ""), GATE2, payload)
        resume = interrupt(req.payload)
        decision = _norm_decision(resume, kind=GATE2)
        run_id = get(state, "run_id", "")
        await record_approval(
            deps.store,
            run_id,
            Approval(
                gate=GATE2,
                decision=decision,
                user=_resume_field(resume, "user", "local"),
                notes=_resume_field(resume, "notes", ""),
            ),
        )
        update = {
            "current_node": "gate2",
            "gate2_decision": decision,
            "decision": decision,
            "events": _event(state, "gate2", {"decision": decision}),
        }
        await _persist(state, "gate2", update, run_id)
        return update

    # --- report + reviewable patch ------------------------------------------
    async def report(state: Any) -> dict:
        from app.contracts import VerificationOutput

        wt = worktree_from_state(state)
        v = (
            VerificationOutput.model_validate(get(state, "verification"))
            if get(state, "verification")
            else None
        )
        retry = _build_retry_result(state, v, retry_budget=deps.retry_budget)
        nmr = (
            bool(get(state, "needs_manual_review", False))
            or retry.status == RunStatus.NEEDS_MANUAL_REVIEW
        )
        proceed = bool(get(state, "proceed_with_pre_existing", False))
        toggles = _toggles_of(state)
        result = deps.emit_fn(
            wt,
            applied_changes=_applied_of(state),
            verification=v,
            retry=retry,
            retry_status=retry.status,
            commits=_commits(state),
            tests_added=_tests_added(state),
            warnings=_warnings_of(state),
            unresolved=list(get(state, "unresolved", []) or []),
            pre_existing=[
                FailureAnalysis.model_validate(f)
                for f in (get(state, "pre_existing", []) or [])
            ],
            recommended_manual_fixes=list(
                get(state, "recommended_manual_fixes", [])
                or retry.recommended_manual_fixes
                or []
            ),
            needs_manual_review=nmr,
            c_strict=bool(toggles.c_strict),
            toggles=toggles,
            proceed_with_pre_existing=proceed,
            base=get(state, "worktree_commit", "") or wt.commit or wt.base or "main",
            run_id=get(state, "run_id", ""),
            settings=deps.settings,
        )
        status = _result_field(
            result,
            "status",
            RunStatus.NEEDS_MANUAL_REVIEW if nmr else RunStatus.SUCCESS,
        )
        status = RunStatus(status.value if isinstance(status, RunStatus) else status)
        # C1: needs-manual-review can NEVER be downgraded to success/success-with-warnings
        if nmr and status in (RunStatus.SUCCESS, RunStatus.SUCCESS_WITH_WARNINGS):
            status = RunStatus.NEEDS_MANUAL_REVIEW
        update = {
            "current_node": "report",
            "status": status,
            "retry_result": _dump_retry(retry),
            "report_path": _result_field(result, "report_path", None),
            "evidence_path": _result_field(result, "evidence_json_path", None),
            "patch_path": _result_field(result, "patch_path", None),
            "patch_path_value": _result_field(result, "patch_path", None),
            "artifacts": _result_field(result, "output_layout", {}) or {},
            "events": _event(state, "report", {"status": status.value}),
        }
        await _persist(state, "report", update, get(state, "run_id", ""))
        return update

    # --- Sufficient Evidence? bound reached (N=2) ----------------------------
    async def evidence_bound(state: Any) -> dict:
        gaps = list(get(state, "gaps", []) or [])
        outcome = deps.evidence_at_bound
        nmr = outcome == "needs-manual-review"
        warn = WarningLabel(
            kind="evidence-bound-reached",
            message=(
                "Sufficient Evidence? bound N reached; "
                + ("needs-manual-review" if nmr else "proceed-with-flagged-gaps")
                + "; never silently sufficient"
            ),
            details={"gaps": gaps, "outcome": outcome},
        )
        warnings = _warnings_of(state) + [warn]
        update = {
            "current_node": "evidence_bound",
            "evidence_bound_reached": True,
            "evidence_outcome": "needs-manual-review"
            if nmr
            else "proceed-with-flagged-gaps",
            "sufficient": False,
            "gaps_flagged": gaps,
            "warnings": [_dump(w) for w in warnings],
            "needs_manual_review": nmr,
            "events": _event(
                state, "evidence_bound", {"outcome": outcome, "gaps": gaps}
            ),
        }
        await _persist(state, "evidence_bound", update, get(state, "run_id", ""))
        return update

    # --- cancelled -----------------------------------------------------------
    async def cancelled(state: Any) -> dict:
        update = {
            "current_node": "cancelled",
            "status": RunStatus.CANCELLED,
            "needs_manual_review": False,
            "events": _event(state, "cancelled", {}),
        }
        await _persist(state, "cancelled", update, get(state, "run_id", ""))
        return update

    return {
        "validate": validate,
        "baseline": baseline,
        "supervisor": supervisor,
        "research": research,
        "repo_analysis": repo_analysis,
        "impact": impact,
        "sufficient_evidence": sufficient_evidence,
        "request_more_evidence": request_more_evidence,
        "generate_migration_plan": generate_migration_plan_node,
        "pre_existing": pre_existing,
        "gate1": gate1,
        "migration": migration,
        "verification": verification,
        "analyze_failures": analyze_failures,
        "needs_manual_review": needs_manual_review,
        "gate2": gate2,
        "report": report,
        "cancelled": cancelled,
        "evidence_bound": evidence_bound,
    }


# --- helpers -----------------------------------------------------------------
def _discover(wt_path: str) -> list[CheckKind]:
    from app.checks import discover_checks

    return list(discover_checks(wt_path))


def _unresolved(state: Any) -> list[str]:
    repo = get(state, "repo_analysis", None)
    out: list[str] = []
    if repo is None:
        return out

    def _g(obj: Any, key: str, default: Any = None) -> Any:
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    for u in _g(repo, "dynamic_usages", []) or []:
        sym = _g(u, "symbol", None) or _g(u, "expression", "?")
        out.append(
            f"unresolved dynamic usage: {sym} @ {_g(u, 'file', '?')}:{_g(u, 'line', '?')}"
        )
    for u in _g(repo, "usages", []) or []:
        if _g(u, "unresolved", False):
            out.append(
                f"unresolved usage: {_g(u, 'symbol', '?')} @ {_g(u, 'file', '?')}:{_g(u, 'line', '?')}"
            )
    return out


def _attempt_dump(a: RetryAttempt) -> dict:
    return {
        "attempt": a.attempt,
        "verification": _dump(a.verification),
        "applied_changes": [_dump(x) for x in a.applied_changes],
        "commits": list(a.commits),
        "feedback": a.feedback,
    }


def _attempt_from_dump(raw: dict | None) -> RetryAttempt | None:
    if not raw:
        return None
    return RetryAttempt(
        attempt=raw.get("attempt", 1),
        verification=VerificationOutput.model_validate(raw.get("verification", {})),
        applied_changes=[
            AppliedChange.model_validate(a)
            for a in raw.get("applied_changes", []) or []
        ],
        commits=list(raw.get("commits", []) or []),
        feedback=raw.get("feedback"),
        snapshot=None,
    )


def _recommended(state: Any) -> list[str]:
    fixes: list[str] = []
    seen: set[str] = set()
    for entry in get(state, "retry_attempts_log", []) or []:
        v = VerificationOutput.model_validate(entry.get("verification", {}))
        for f in v.failure_analysis:
            if f.classification == FailureClass.MIGRATION_CAUSED and f.suggested_fix:
                tip = f.suggested_fix.strip()
                if tip and tip not in seen:
                    seen.add(tip)
                    fixes.append(tip)
    return fixes


def _commits(state: Any) -> list[str]:
    commits: list[str] = []
    for m in get(state, "migration_outputs", []) or []:
        if isinstance(m, dict):
            commits.extend(m.get("commits", []) or [])
    return commits


def _tests_added(state: Any) -> list[str]:
    added: list[str] = []
    for m in get(state, "migration_outputs", []) or []:
        if isinstance(m, dict):
            added.extend(m.get("tests_added", []) or [])
    return added


def _result_field(result: Any, key: str, default: Any) -> Any:
    if isinstance(result, dict):
        return result.get(key, default)
    return getattr(result, key, default)


def _build_retry_result(
    state: Any, v: VerificationOutput | None, retry_budget: int = 2
) -> RetryResult:
    log = [_attempt_from_dump(e) for e in (get(state, "retry_attempts_log", []) or [])]
    log = [a for a in log if a is not None]
    best = _attempt_from_dump(get(state, "best_attempt", None))
    nmr = bool(get(state, "needs_manual_review", False))
    passed = bool(v.passed) if v else False
    status = (
        RunStatus.SUCCESS if (passed and not nmr) else RunStatus.NEEDS_MANUAL_REVIEW
    )
    fixes = list(get(state, "recommended_manual_fixes", []) or []) or _recommended(
        state
    )
    return RetryResult(
        status=status,
        best=best,
        attempts_log=log,
        attempts_used=get(state, "retry_attempts_used", 0),
        recommended_manual_fixes=fixes,
        retry_budget=retry_budget
        if retry_budget is not None
        else get(state, "retry_budget", 2),
    )


def _dump_retry(r: RetryResult) -> dict:
    return {
        "status": r.status.value,
        "attempts_used": r.attempts_used,
        "retry_budget": r.retry_budget,
        "recommended_manual_fixes": list(r.recommended_manual_fixes),
        "attempts_log_len": len(r.attempts_log),
        "best_attempt": _attempt_dump(r.best) if r.best else None,
    }
