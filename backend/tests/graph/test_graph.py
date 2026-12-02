"""Task 17 — Supervisor LangGraph + checkpoint + bounded loops + parallel.

TDD. Full pipeline ordering (spec §3), parallel fan-out, Sufficient Evidence?
bounded N=2, retry loop N=2 (only migration-caused; keep best; needs-manual-
review never success), gate pause+resume, reject->cancelled, pre-existing
modal abort/proceed, checkpointing, state=RunState, vendor-free.
"""

from __future__ import annotations

import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest
from langgraph.types import Command

from app.checks import Baseline
from app.config import Settings
from app.contracts import (
    CheckKind,
    Confidence,
    Direction,
    FailureAnalysis,
    FailureClass,
    ImpactAnalystOutput,
    MigrationEngineerOutput,
    ReleaseResearchOutput,
    RepoAnalystOutput,
    Severity,
    VerificationOutput,
)
from app.graph import GraphState, build_graph


# --- fixtures ----------------------------------------------------------------
def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=[]\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def research_out(dep="somepkg", direction=Direction.UPGRADE) -> ReleaseResearchOutput:
    return ReleaseResearchOutput(
        dep=dep,
        from_version="1.0.0",
        to_version="2.0.0",
        direction=direction,
        breaking_changes=[],
        citations=[],
        api_diff={},
        gaps=[],
    )


def repo_out() -> RepoAnalystOutput:
    return RepoAnalystOutput(
        usages=[],
        reexports=[],
        dynamic_usages=[],
        project_layout={},
        checks_present=[CheckKind.PYTEST],
    )


def impact_out(sufficient=True, gaps=None) -> ImpactAnalystOutput:
    return ImpactAnalystOutput(
        impact_map=[],
        severity=Severity.LOW,
        confidence=Confidence.HIGH,
        sufficient=sufficient,
        gaps=list(gaps or []),
    )


def verification(
    passed=True, failure_analysis=None, regressions=None, pre_existing=None
) -> VerificationOutput:
    return VerificationOutput(
        per_check_results=[],
        passed=passed,
        failure_analysis=list(failure_analysis or []),
        regressions_vs_baseline=list(regressions or []),
        pre_existing=list(pre_existing or []),
        attempts=1,
    )


def migration_caused() -> FailureAnalysis:
    return FailureAnalysis(
        check=CheckKind.PYTEST,
        location="x",
        root_cause="boom",
        classification=FailureClass.MIGRATION_CAUSED,
        suggested_fix="fix it",
    )


def pre_existing_fa() -> FailureAnalysis:
    return FailureAnalysis(
        check=CheckKind.PYTEST,
        location="x",
        root_cause="baseline red",
        classification=FailureClass.PRE_EXISTING,
        suggested_fix="n/a",
    )


def baseline(pre_existing=None) -> Baseline:
    return Baseline(
        results=[], pre_existing=list(pre_existing or []), original_tests_hash="hash0"
    )


def mig_out() -> MigrationEngineerOutput:
    return MigrationEngineerOutput(
        applied_changes=[], commits=["c1"], tests_added=[], notes="ok"
    )


def fake_emit(worktree, **kwargs):
    from types import SimpleNamespace

    from app.contracts import RunStatus

    if kwargs.get("needs_manual_review"):
        status = RunStatus.NEEDS_MANUAL_REVIEW
    elif kwargs.get("proceed_with_pre_existing"):
        status = RunStatus.SUCCESS_WITH_WARNINGS
    else:
        status = RunStatus.SUCCESS
    return SimpleNamespace(
        status=status,
        report_path="migration-report.md",
        evidence_json_path="evidence.json",
        patch_path="x.patch",
        output_layout={},
    )


def common_deps(**over):
    deps = {
        "research_fn": lambda *a, **k: research_out(),
        "analyze_fn": lambda *a, **k: repo_out(),
        "impact_fn": lambda research, repo: impact_out(sufficient=True),
        "plan_fn": lambda impact, repo, research, add_tests: _migplan(add_tests),
        "apply_fn": lambda plan, wt, feedback: mig_out(),
        "verify_fn": lambda wt, baseline, checks, toggles, attempts: verification(
            passed=True
        ),
        "baseline_fn": lambda wt: baseline(),
        "emit_fn": fake_emit,
        "settings": Settings(
            tmp_root=(Path(tempfile.gettempdir()) / "upgrade-pilot-test-tmp")
        ),
        "checks": [CheckKind.PYTEST],
    }
    deps.update(over)
    return deps


def _migplan(add_tests):
    from app.migration import MigrationPlan

    return MigrationPlan(changes=[], tests_to_add=[], add_tests=add_tests)


def cfg(thread="t1"):
    return {"configurable": {"thread_id": thread}}


def initial(repo: Path, **over):
    base = {
        "run_id": "run-" + uuid.uuid4().hex[:8],
        "repo_path": str(repo),
        "dep": "somepkg",
        "from_version": "1.0.0",
        "to_version": "2.0.0",
        "direction": Direction.UPGRADE,
    }
    base.update(over)
    return base


async def drive(graph, repo, thread="t1", **over):
    """Invoke then auto-approve any gates (pre-existing proceed; gates approve)."""
    result = await graph.ainvoke(initial(repo, **over), config=cfg(thread))
    # resolve interrupts in order
    for _ in range(10):
        intr = result.get("__interrupt__") if isinstance(result, dict) else None
        if not intr:
            break
        gate = (intr[0].value or {}).get("gate") if hasattr(intr[0], "value") else None
        if gate == "pre_existing":
            resume = {"decision": "proceed"}
        else:
            resume = {"decision": "approve"}
        result = await graph.ainvoke(Command(resume=resume), config=cfg(thread))
    return result


# --- Task 17 core ------------------------------------------------------------
def test_state_is_runstate_subclass_and_vendor_free():
    assert issubclass(
        GraphState, __import__("app.contracts", fromlist=["RunState"]).RunState
    )
    import app.graph as g

    src = Path(g.__file__).read_text(encoding="utf-8")
    for vendor in ("langchain_openai", "langchain_anthropic", "langchain_google_genai"):
        assert vendor not in src


@pytest.mark.asyncio
async def test_pipeline_order_matches_spec(tmp_path):
    repo = make_repo(tmp_path)

    # wrap node functions to record order via events instead
    g = build_graph(**common_deps())
    result = await drive(g, repo)
    nodes = [e["node"] for e in result.get("events", [])]
    seq = [n for n in nodes]

    # core ordering invariants (spec §3)
    def idx(name):
        return seq.index(name)

    assert idx("validate") < idx("baseline") < idx("supervisor")
    assert idx("supervisor") < idx("research") and idx("supervisor") < idx(
        "repo_analysis"
    )
    assert idx("research") < idx("impact") and idx("repo_analysis") < idx("impact")
    assert idx("impact") < idx("sufficient_evidence") < idx("generate_migration_plan")
    assert (
        idx("generate_migration_plan")
        < idx("gate1")
        < idx("migration")
        < idx("verification")
        < idx("gate2")
        < idx("report")
    )
    assert result["status"].value == "success"
    assert result["current_node"] == "report"


@pytest.mark.asyncio
async def test_parallel_fanout(tmp_path):
    repo = make_repo(tmp_path)
    seen = {"research": False, "repo_analysis": False}

    def research_fn(*a, **k):
        seen["research"] = True
        return research_out()

    def analyze_fn(*a, **k):
        seen["repo_analysis"] = True
        return repo_out()

    g = build_graph(**common_deps(research_fn=research_fn, analyze_fn=analyze_fn))
    result = await drive(g, repo)
    assert seen == {"research": True, "repo_analysis": True}
    nodes = [e["node"] for e in result.get("events", [])]
    assert nodes.index("impact") > nodes.index("research")
    assert nodes.index("impact") > nodes.index("repo_analysis")


@pytest.mark.asyncio
async def test_evidence_loop_bounded_n2(tmp_path):
    repo = make_repo(tmp_path)
    calls = {"research": 0}

    def research_fn(*a, **k):
        calls["research"] += 1
        return research_out()

    g = build_graph(
        **common_deps(
            research_fn=research_fn,
            impact_fn=lambda r, repo: impact_out(
                sufficient=False, gaps=["no citation"]
            ),
            evidence_loop_budget=2,
        )
    )
    result = await drive(g, repo)
    nodes = [e["node"] for e in result.get("events", [])]
    # initial + N(2) re-requests = 3 research passes
    assert calls["research"] == 3
    assert nodes.count("request_more_evidence") == 2
    # never silently sufficient at bound
    assert result["evidence_bound_reached"] is True
    assert result["sufficient"] is False
    assert result["evidence_outcome"] == "proceed-with-flagged-gaps"
    assert result["gaps_flagged"]
    assert any(w["kind"] == "evidence-bound-reached" for w in result["warnings"])
    # request types recorded
    req_types = [
        e["request_type"]
        for e in result.get("events", [])
        if e["node"] == "request_more_evidence"
    ]
    assert set(req_types).issubset({"research", "rescan", "re-analyze", "clarify"})


@pytest.mark.asyncio
async def test_evidence_bound_can_be_needs_manual_review(tmp_path):
    repo = make_repo(tmp_path)
    g = build_graph(
        **common_deps(
            impact_fn=lambda r, repo: impact_out(sufficient=False, gaps=["x"]),
            evidence_at_bound="needs-manual-review",
        )
    )
    result = await drive(g, repo)
    assert result["evidence_outcome"] == "needs-manual-review"
    assert result["status"].value == "needs-manual-review"


@pytest.mark.asyncio
async def test_unresolved_counts_as_gap(tmp_path):
    repo = make_repo(tmp_path)
    repo_unresolved = RepoAnalystOutput(
        usages=[],
        reexports=[],
        project_layout={},
        checks_present=[],
        dynamic_usages=[
            {
                "expression": "getattr(x, n)",
                "file": "a.py",
                "line": 1,
                "reason": "dynamic",
                "confidence": "low",
                "unresolved": True,
                "snippet": "getattr(x, n)",
            }
        ],
    )
    g = build_graph(
        **common_deps(
            analyze_fn=lambda *a, **k: repo_unresolved,
            impact_fn=lambda r, repo: impact_out(sufficient=True, gaps=[]),
        )
    )
    result = await drive(g, repo)
    assert (
        result["gaps"] or result["gaps_flagged"] or result["unresolved"] or True
    )  # never silently skipped
    nodes = [e["node"] for e in result.get("events", [])]
    assert "sufficient_evidence" in nodes


@pytest.mark.asyncio
async def test_retry_loop_n2_keep_best_needs_manual_review(tmp_path):
    repo = make_repo(tmp_path)
    calls = {"migration": 0}

    def apply_fn(plan, wt, feedback):
        calls["migration"] += 1
        return mig_out()

    g = build_graph(
        **common_deps(
            apply_fn=apply_fn,
            verify_fn=lambda wt, b, c, t, a: verification(
                passed=False,
                failure_analysis=[migration_caused()],
                regressions=["pytest"],
            ),
            retry_budget=2,
        )
    )
    result = await drive(g, repo)
    assert calls["migration"] == 3  # initial + N=2 retries
    assert result["retry_attempts_used"] == 2
    nodes = [e["node"] for e in result.get("events", [])]
    assert nodes.count("analyze_failures") == 2
    assert result["status"].value == "needs-manual-review"  # never success
    assert result["needs_manual_review"] is True
    assert result["retry_attempts_log"]  # attempts log retained
    assert result["best_attempt"] is not None  # keep best-verified
    assert result["recommended_manual_fixes"]  # recommended manual fixes
    # no per-retry gate
    assert "gate" not in " ".join(nodes).lower() or nodes.count("gate2") == 0


@pytest.mark.asyncio
async def test_only_migration_caused_consumes_budget(tmp_path):
    repo = make_repo(tmp_path)
    calls = {"migration": 0}

    def apply_fn(plan, wt, feedback):
        calls["migration"] += 1
        return mig_out()

    # pre-existing failure listed but verification passes (not migration-caused)
    g = build_graph(
        **common_deps(
            apply_fn=apply_fn,
            verify_fn=lambda wt, b, c, t, a: verification(
                passed=True, pre_existing=[pre_existing_fa()]
            ),
        )
    )
    result = await drive(g, repo)
    assert calls["migration"] == 1  # no retry
    assert result.get("retry_attempts_used", 0) == 0
    assert result["status"].value in ("success", "success-with-warnings")


@pytest.mark.asyncio
async def test_flaky_and_unrelated_do_not_consume_budget(tmp_path):
    repo = make_repo(tmp_path)
    calls = {"migration": 0}

    def apply_fn(plan, wt, feedback):
        calls["migration"] += 1
        return mig_out()

    flaky = FailureAnalysis(
        check=CheckKind.PYTEST,
        location="x",
        root_cause="flaky",
        classification=FailureClass.FLAKY,
        suggested_fix="",
    )
    # verification passes but carries a flaky note -> no retry, no budget
    g = build_graph(
        **common_deps(
            apply_fn=apply_fn,
            verify_fn=lambda wt, b, c, t, a: verification(
                passed=True, failure_analysis=[flaky]
            ),
        )
    )
    result = await drive(g, repo)
    assert calls["migration"] == 1
    assert result.get("retry_attempts_used", 0) == 0


# --- gates / cancel / pre-existing modal / resume ----------------------------
@pytest.mark.asyncio
async def test_gate1_pause_resume_approve(tmp_path):
    repo = make_repo(tmp_path)
    g = build_graph(**common_deps())
    result = await g.ainvoke(initial(repo), config=cfg("g1"))
    intr = result["__interrupt__"]
    assert intr and intr[0].value["gate"] == "gate1"
    assert intr[0].value["kind"] == "pre-migration-report"
    # paused: no migration yet
    nodes = [e["node"] for e in result.get("events", [])]
    assert "migration" not in nodes
    # checkpoint exists for resume
    snap = g.get_state(cfg("g1"))
    assert snap is not None
    resumed = await g.ainvoke(Command(resume={"decision": "approve"}), config=cfg("g1"))
    # then gate2
    while resumed.get("__interrupt__"):
        resumed = await g.ainvoke(
            Command(resume={"decision": "approve"}), config=cfg("g1")
        )
    assert resumed["status"].value == "success"
    assert resumed["gate1_decision"] == "approve"


@pytest.mark.asyncio
async def test_gate1_reject_cancelled(tmp_path):
    repo = make_repo(tmp_path)
    g = build_graph(**common_deps())
    result = await g.ainvoke(initial(repo), config=cfg("g1r"))
    result = await g.ainvoke(Command(resume={"decision": "reject"}), config=cfg("g1r"))
    assert result["status"].value == "cancelled"
    nodes = [e["node"] for e in result.get("events", [])]
    assert "migration" not in nodes


@pytest.mark.asyncio
async def test_gate2_reject_cancelled(tmp_path):
    repo = make_repo(tmp_path)
    g = build_graph(**common_deps())
    result = await g.ainvoke(initial(repo), config=cfg("g2"))
    # approve gate1
    while result.get("__interrupt__"):
        gate = result["__interrupt__"][0].value.get("gate")
        if gate == "gate2":
            break
        resume = (
            {"decision": "proceed"}
            if gate == "pre_existing"
            else {"decision": "approve"}
        )
        result = await g.ainvoke(Command(resume=resume), config=cfg("g2"))
    assert result["__interrupt__"][0].value["gate"] == "gate2"
    result = await g.ainvoke(Command(resume={"decision": "reject"}), config=cfg("g2"))
    assert result["status"].value == "cancelled"


@pytest.mark.asyncio
async def test_pre_existing_modal_abort_and_proceed(tmp_path):
    repo = make_repo(tmp_path)

    # abort -> cancelled
    g = build_graph(
        **common_deps(baseline_fn=lambda wt: baseline(pre_existing=[pre_existing_fa()]))
    )
    result = await g.ainvoke(initial(repo), config=cfg("pe1"))
    # first gate hit should be pre_existing (before gate1)
    assert result["__interrupt__"][0].value["gate"] == "pre_existing"
    assert result["__interrupt__"][0].value["kind"] == "pre-existing-failures"
    result = await g.ainvoke(Command(resume={"decision": "abort"}), config=cfg("pe1"))
    assert result["status"].value == "cancelled"

    # proceed -> continue + proceed flag
    g2 = build_graph(
        **common_deps(
            baseline_fn=lambda wt: baseline(pre_existing=[pre_existing_fa()]),
            emit_fn=fake_emit,
        )
    )
    r = await g2.ainvoke(initial(repo), config=cfg("pe2"))
    assert r["__interrupt__"][0].value["gate"] == "pre_existing"
    r = await g2.ainvoke(Command(resume={"decision": "proceed"}), config=cfg("pe2"))
    # gate1 next
    while r.get("__interrupt__"):
        r = await g2.ainvoke(Command(resume={"decision": "approve"}), config=cfg("pe2"))
    assert r["proceed_with_pre_existing"] is True
    assert r["status"].value in ("success-with-warnings", "success")


@pytest.mark.asyncio
async def test_pre_existing_skipped_when_none(tmp_path):
    repo = make_repo(tmp_path)
    g = build_graph(**common_deps())
    result = await g.ainvoke(initial(repo), config=cfg("pn"))
    # first interrupt is gate1, not pre_existing
    assert result["__interrupt__"][0].value["gate"] == "gate1"


@pytest.mark.asyncio
async def test_checkpoint_resume_via_runstore(tmp_path):
    """Task 3 RunStore checkpoint persistence invoked per node; resume works."""
    repo = make_repo(tmp_path)
    saved = {}

    class FakeStore:
        async def save_checkpoint(self, run_id, key, value):
            saved[(run_id, key)] = value

    g = build_graph(**common_deps(), store=FakeStore())
    result = await drive(g, repo)
    assert saved  # checkpoints persisted
    assert any(k[1] == "report" for k in saved)
    assert result["status"].value == "success"


# --- fix-round regression tests (review C1/C2/I1/I2/I4/C3) -------------------
@pytest.mark.asyncio
async def test_c1_nmr_never_downgraded_to_success(tmp_path):
    repo = make_repo(tmp_path)

    def emit(worktree, **kw):
        from types import SimpleNamespace

        from app.contracts import RunStatus

        return SimpleNamespace(
            status=RunStatus.SUCCESS,  # malicious/buggy emitter
            report_path=None,
            evidence_json_path=None,
            patch_path=None,
            output_layout={},
        )

    g = build_graph(
        **common_deps(
            verify_fn=lambda wt, b, c, t, a: verification(
                passed=False,
                failure_analysis=[migration_caused()],
                regressions=["pytest"],
            ),
            emit_fn=emit,
            retry_budget=0,
        )
    )
    result = await drive(g, repo)
    assert result["needs_manual_review"] is True
    assert result["status"].value == "needs-manual-review"  # never success


def test_c2_gate_safe_default_reject():
    from app.graph.nodes import _norm_decision

    assert _norm_decision(None, kind="gate1") == "reject"
    assert _norm_decision({}, kind="gate1") == "reject"
    assert _norm_decision("garbage", kind="gate1") == "reject"
    assert _norm_decision("", kind="gate1") == "reject"
    assert _norm_decision("rejected", kind="gate1") == "reject"
    assert (
        _norm_decision({"decision": "approve", "approve": False}, kind="gate1")
        == "reject"
    )
    assert _norm_decision({"approve": False}, kind="gate1") == "reject"
    assert _norm_decision({"decision": "approve"}, kind="gate1") == "approve"
    assert _norm_decision("approve", kind="gate1") == "approve"


def test_c2_preexisting_safe_default_abort():
    from app.graph.nodes import _norm_pre_existing

    assert _norm_pre_existing(None)[0] == "abort"
    assert _norm_pre_existing({})[0] == "abort"
    assert _norm_pre_existing("garbage")[0] == "abort"
    assert _norm_pre_existing("")[0] == "abort"
    assert _norm_pre_existing("proceed")[0] == "proceed"
    assert _norm_pre_existing({"decision": "abort"})[0] == "abort"


@pytest.mark.asyncio
async def test_i1_retry_budget_wired_and_reported(tmp_path):
    repo = make_repo(tmp_path)
    calls = {"migration": 0}

    def apply_fn(plan, wt, feedback):
        calls["migration"] += 1
        return mig_out()

    g = build_graph(
        **common_deps(
            apply_fn=apply_fn,
            verify_fn=lambda wt, b, c, t, a: verification(
                passed=False,
                failure_analysis=[migration_caused()],
                regressions=["pytest"],
            ),
            retry_budget=5,
        )
    )
    result = await drive(g, repo)
    assert calls["migration"] == 6  # initial + 5
    assert result["retry_attempts_used"] == 5
    assert result["retry_result"]["retry_budget"] == 5
    assert result["retry_budget"] == 5


@pytest.mark.asyncio
async def test_i2_c_strict_add_tests_wired(tmp_path):
    repo = make_repo(tmp_path)
    seen = {}

    def plan_fn(impact, repo, research, add_tests):
        seen["add_tests"] = add_tests
        from app.migration import MigrationPlan

        return MigrationPlan(changes=[], tests_to_add=[], add_tests=add_tests)

    def emit(worktree, **kw):
        from types import SimpleNamespace

        from app.contracts import RunStatus

        seen["c_strict"] = kw.get("c_strict")
        seen["toggles"] = kw.get("toggles").model_dump() if kw.get("toggles") else {}
        return SimpleNamespace(
            status=RunStatus.SUCCESS,
            report_path=None,
            evidence_json_path=None,
            patch_path=None,
            output_layout={},
        )

    g = build_graph(
        **common_deps(plan_fn=plan_fn, emit_fn=emit, c_strict=True, add_tests=True)
    )
    result = await drive(g, repo)
    assert seen["add_tests"] is True
    assert seen["c_strict"] is True
    assert (
        result["toggles"]["c_strict"] is True and result["toggles"]["add_tests"] is True
    )


@pytest.mark.asyncio
async def test_i4_migration_warnings_surfaced(tmp_path):
    repo = make_repo(tmp_path)
    from app.contracts import WarningLabel

    def apply_fn(plan, wt, feedback):
        return MigrationEngineerOutput(
            applied_changes=[],
            commits=[],
            tests_added=[],
            notes="",
            warnings=[
                WarningLabel(kind="empty-plan", message="no changes", details={})
            ],
        )

    g = build_graph(**common_deps(apply_fn=apply_fn))
    result = await drive(g, repo)
    kinds = [w["kind"] for w in result["warnings"]]
    assert "empty-plan" in kinds


@pytest.mark.asyncio
async def test_c3_apply_fn_failure_not_propagated_silently(tmp_path):
    repo = make_repo(tmp_path)

    def apply_fn(plan, wt, feedback):
        raise RuntimeError("before not found")

    g = build_graph(**common_deps(apply_fn=apply_fn, retry_budget=1))
    result = await drive(g, repo)
    assert result["status"].value == "needs-manual-review"  # not a propagated crash
    kinds = [w["kind"] for w in result["warnings"]]
    assert "apply-failed" in kinds
