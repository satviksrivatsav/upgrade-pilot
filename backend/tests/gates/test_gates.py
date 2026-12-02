"""Task 18 — Gate mechanics + persisted approvals + pre-existing modal + cancel + resume.

TDD. `app.gates`: `Approval{gate,decision,user,timestamp,notes}`;
`request_gate(run, gate, payload)`; `approve`/`reject`; persisted (RunStore);
no timeout; reject->cancelled; pre-existing-failures modal payload (list;
abort->cancelled / proceed->continue); **two gates only** (gate1, gate2);
pre-existing modal is separate; no per-retry gate; checkpoint resume.
Review Focus #5.
"""

from __future__ import annotations

import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest
from langgraph.types import Command
from pydantic import ValidationError

from app.contracts import Direction
from app.db import RunStore
from app.gates import (
    GATE1,
    GATE2,
    GATES,
    PRE_EXISTING,
    PRE_EXISTING_GATE,
    Approval,
    approve,
    normalize_decision,
    normalize_pre_existing,
    pre_existing_payload,
    reject,
    request_gate,
)
from app.graph import build_graph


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


def _migplan(add_tests=False):
    from app.migration import MigrationPlan

    return MigrationPlan(changes=[], tests_to_add=[], add_tests=add_tests)


def _mig_out():
    from app.contracts import MigrationEngineerOutput

    return MigrationEngineerOutput(
        applied_changes=[], commits=["c1"], tests_added=[], notes="ok"
    )


def _verification(passed=True):
    from app.contracts import VerificationOutput

    return VerificationOutput(
        per_check_results=[],
        passed=passed,
        failure_analysis=[],
        regressions_vs_baseline=[],
        pre_existing=[],
        attempts=1,
    )


def _impact(sufficient=True):
    from app.contracts import Confidence, ImpactAnalystOutput, Severity

    return ImpactAnalystOutput(
        impact_map=[],
        severity=Severity.LOW,
        confidence=Confidence.HIGH,
        sufficient=sufficient,
        gaps=[],
    )


def _research():
    from app.contracts import ReleaseResearchOutput

    return ReleaseResearchOutput(
        dep="somepkg",
        from_version="1.0.0",
        to_version="2.0.0",
        direction=Direction.UPGRADE,
        breaking_changes=[],
        citations=[],
        api_diff={},
        gaps=[],
    )


def _repo_analysis():
    from app.contracts import CheckKind, RepoAnalystOutput

    return RepoAnalystOutput(
        usages=[],
        reexports=[],
        dynamic_usages=[],
        project_layout={},
        checks_present=[CheckKind.PYTEST],
    )


def _baseline(pre_existing=None):
    from app.checks import Baseline

    return Baseline(
        results=[], pre_existing=list(pre_existing or []), original_tests_hash="h"
    )


def _fake_emit(worktree, **kwargs):
    from types import SimpleNamespace

    from app.contracts import RunStatus

    return SimpleNamespace(
        status=RunStatus.SUCCESS,
        report_path="migration-report.md",
        evidence_json_path="evidence.json",
        patch_path="x.patch",
        output_layout={},
    )


class RecordingStore:
    """Captures checkpoints + approvals; no timeout/expiry."""

    def __init__(self) -> None:
        self.checkpoints: dict = {}
        self.approvals: list[dict] = []

    async def save_checkpoint(self, run_id, key, value):
        self.checkpoints[(run_id, key)] = value

    async def record_approval(self, run_id, approval):
        data = dict(approval)
        data["run_id"] = run_id
        self.approvals.append(data)
        return data


def _common_deps(store=None, **over):
    from app.config import Settings
    from app.contracts import CheckKind

    deps = {
        "research_fn": lambda *a, **k: _research(),
        "analyze_fn": lambda *a, **k: _repo_analysis(),
        "impact_fn": lambda research, repo: _impact(sufficient=True),
        "plan_fn": lambda impact, repo, research, add_tests: _migplan(add_tests),
        "apply_fn": lambda plan, wt, feedback: _mig_out(),
        "verify_fn": lambda wt, baseline, checks, toggles, attempts: _verification(
            passed=True
        ),
        "baseline_fn": lambda wt: _baseline(),
        "emit_fn": _fake_emit,
        "settings": Settings(
            tmp_root=(Path(tempfile.gettempdir()) / "upgrade-pilot-test-tmp")
        ),
        "checks": [CheckKind.PYTEST],
        "store": store,
    }
    deps.update(over)
    return deps


def _initial(repo: Path, **over):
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


def _cfg(thread="t1"):
    return {"configurable": {"thread_id": thread}}


# =============================================================================
# Approval model + two gates only
# =============================================================================
def test_approval_shape():
    a = Approval(gate=GATE1, decision="approve", user="alice", notes="ok")
    assert a.gate == "gate1"
    assert a.decision == "approve"
    assert a.user == "alice"
    assert a.notes == "ok"
    assert isinstance(a.timestamp, str)
    # required + optional fields
    a2 = Approval(gate=GATE1, decision="reject")
    assert a2.user == "local"
    assert a2.notes == ""


def test_approval_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        Approval(gate=GATE1, decision="approve", bogus="x")  # type: ignore[call-arg]


def test_two_gates_only():
    assert GATES == frozenset({"gate1", "gate2"})
    assert GATE1 in GATES and GATE2 in GATES
    assert PRE_EXISTING not in GATES  # separate modal, not a gate
    assert PRE_EXISTING_GATE == PRE_EXISTING


def test_request_gate_returns_request_for_known_gates():
    req = request_gate("run-1", GATE1, {"k": "v"})
    assert req.gate == GATE1
    assert req.run_id == "run-1"
    assert req.payload["k"] == "v"
    req2 = request_gate("run-1", GATE2, {})
    assert req2.gate == GATE2


def test_request_gate_accepts_run_record_or_id():
    class R:
        run_id = "rid"

    assert request_gate(R(), GATE1, {}).run_id == "rid"
    assert request_gate("rid", GATE1, {}).run_id == "rid"


def test_request_gate_rejects_unknown_gate():
    with pytest.raises(ValueError):
        request_gate("run-1", "per-retry", {})  # no per-retry gate
    with pytest.raises(ValueError):
        request_gate("run-1", "gate3", {})  # two gates only
    with pytest.raises(ValueError):
        request_gate("run-1", "", {})


def test_pre_existing_modal_is_not_a_third_gate_but_is_requestable():
    req = request_gate("run-1", PRE_EXISTING, {"pre_existing": [{"x": 1}]})
    assert req.gate == PRE_EXISTING
    assert req.payload["pre_existing"] == [{"x": 1}]


def test_pre_existing_payload_lists_failures():
    failures = [{"check": "pytest", "location": "x", "root_cause": "boom"}]
    payload = pre_existing_payload(failures)
    assert payload["gate"] == PRE_EXISTING
    assert payload["pre_existing"] == failures
    assert payload["count"] == 1
    assert payload["options"] == ["abort", "proceed"]
    assert payload["kind"] == "pre-existing-failures"
    # persistent warning
    assert payload["persistent_warning"] is True


def test_pre_existing_payload_accepts_any_iterable_and_counts():
    payload = pre_existing_payload([])
    assert payload["pre_existing"] == []
    assert payload["count"] == 0


# =============================================================================
# approve / reject persisted
# =============================================================================
@pytest.mark.asyncio
async def test_approve_persists_approval():
    store = RunStore(":memory:")
    async with store:
        await store.create_run("/repo", "pkg", "1", "2", Direction.UPGRADE, run_id="r1")
        a = await approve("r1", GATE1, store=store, user="alice", notes="ship it")
        assert isinstance(a, Approval)
        assert a.gate == GATE1
        assert a.decision == "approve"
        assert a.user == "alice"
        assert a.notes == "ship it"
        assert a.timestamp  # filled
        listed = await store.list_approvals("r1")
        assert len(listed) == 1
        assert listed[0].gate == "gate1"
        assert listed[0].decision == "approve"
        assert listed[0].user == "alice"


@pytest.mark.asyncio
async def test_reject_persists_approval():
    store = RunStore(":memory:")
    async with store:
        await store.create_run("/repo", "pkg", "1", "2", Direction.UPGRADE, run_id="r1")
        a = await reject("r1", GATE1, store=store, user="bob")
        assert a.decision == "reject"
        listed = await store.list_approvals("r1")
        assert listed[0].decision == "reject"


@pytest.mark.asyncio
async def test_no_timeout_pending_then_approve_later():
    store = RunStore(":memory:")
    async with store:
        await store.create_run("/repo", "pkg", "1", "2", Direction.UPGRADE, run_id="r1")
        # a gate may be requested; nothing expires; approve later still works
        request_gate("r1", GATE1, {})
        # no approvals yet
        assert await store.list_approvals("r1") == []
        a = await approve("r1", GATE1, store=store)
        assert a.decision == "approve"
        assert len(await store.list_approvals("r1")) == 1


@pytest.mark.asyncio
async def test_approve_works_without_store():
    a = await approve("r1", GATE1, user="x")
    assert a.decision == "approve"
    r = await reject("r1", GATE1)
    assert r.decision == "reject"


# =============================================================================
# decision normalization (safe defaults; reject->cancelled)
# =============================================================================
def test_normalize_decision_safe_default_reject():
    assert normalize_decision(None) == "reject"
    assert normalize_decision({}) == "reject"
    assert normalize_decision("garbage") == "reject"
    assert normalize_decision("") == "reject"
    assert normalize_decision({"decision": "approve", "approve": False}) == "reject"
    assert normalize_decision({"approve": False}) == "reject"
    assert normalize_decision({"decision": "approve"}) == "approve"
    assert normalize_decision("approve") == "approve"
    assert normalize_decision(True) == "approve"
    assert normalize_decision(False) == "reject"


def test_normalize_decision_reject_variants():
    for v in ("reject", "rejected", "cancel", "cancelled", "abort", "deny", "no"):
        assert normalize_decision(v) == "reject"


def test_normalize_pre_existing_safe_default_abort():
    assert normalize_pre_existing(None)[0] == "abort"
    assert normalize_pre_existing({})[0] == "abort"
    assert normalize_pre_existing("garbage")[0] == "abort"
    assert normalize_pre_existing("")[0] == "abort"
    assert normalize_pre_existing("proceed")[0] == "proceed"
    assert normalize_pre_existing("approve")[0] == "abort"  # C2: explicit proceed only
    assert normalize_pre_existing({"decision": "abort"})[0] == "abort"
    assert normalize_pre_existing({"decision": "proceed"})[0] == "proceed"
    assert normalize_pre_existing("reject")[0] == "abort"
    assert normalize_pre_existing(True)[0] == "proceed"
    assert normalize_pre_existing(False)[0] == "abort"
    # attest recorded
    assert normalize_pre_existing({"proceed": True, "attest": True}) == (
        "proceed",
        True,
    )


def test_reject_maps_to_cancelled():
    from app.gates import gate_outcome

    assert gate_outcome(normalize_decision("reject")) == "cancelled"
    assert gate_outcome(normalize_decision("approve")) != "cancelled"
    # pre-existing abort -> cancelled; proceed -> continue
    assert gate_outcome(normalize_pre_existing("abort")[0]) == "cancelled"
    assert gate_outcome(normalize_pre_existing("proceed")[0]) != "cancelled"


# =============================================================================
# Review Focus #5: real graph pause + resume checkpoint
# =============================================================================
@pytest.mark.asyncio
async def test_gate1_pause_and_approve_resume(tmp_path):
    repo = make_repo(tmp_path)
    store = RecordingStore()
    g = build_graph(**_common_deps(store=store))
    thread = "g18-approve"
    result = await g.ainvoke(_initial(repo), config=_cfg(thread))
    intr = result.get("__interrupt__")
    assert intr, "gate1 must pause"
    assert intr[0].value["gate"] == GATE1
    assert intr[0].value["options"] == ["approve", "reject"]
    result = await g.ainvoke(
        Command(resume={"decision": "approve"}), config=_cfg(thread)
    )
    # gate2 also pauses; auto-approve
    while result.get("__interrupt__"):
        result = await g.ainvoke(
            Command(resume={"decision": "approve"}), config=_cfg(thread)
        )
    assert result["status"].value == "success"
    # persisted approval recorded for gate1
    gates = [a["gate"] for a in store.approvals]
    assert GATE1 in gates


@pytest.mark.asyncio
async def test_gate1_reject_cancels(tmp_path):
    repo = make_repo(tmp_path)
    store = RecordingStore()
    g = build_graph(**_common_deps(store=store))
    thread = "g18-reject"
    result = await g.ainvoke(_initial(repo), config=_cfg(thread))
    assert result.get("__interrupt__")
    result = await g.ainvoke(
        Command(resume={"decision": "reject"}), config=_cfg(thread)
    )
    assert result["status"].value == "cancelled"
    assert not result.get("__interrupt__")
    assert any(
        a["gate"] == GATE1 and a["decision"] == "reject" for a in store.approvals
    )


@pytest.mark.asyncio
async def test_gate_safe_default_reject_on_garbage(tmp_path):
    repo = make_repo(tmp_path)
    g = build_graph(**_common_deps(store=RecordingStore()))
    thread = "g18-garbage"
    result = await g.ainvoke(_initial(repo), config=_cfg(thread))
    assert result.get("__interrupt__")
    result = await g.ainvoke(Command(resume="garbage"), config=_cfg(thread))
    assert result["status"].value == "cancelled"  # never silently approve


@pytest.mark.asyncio
async def test_pre_existing_modal_abort_cancels(tmp_path):
    repo = make_repo(tmp_path)
    pre = [
        {
            "check": "pytest",
            "location": "x",
            "root_cause": "baseline red",
            "classification": "pre_existing",
            "suggested_fix": "n/a",
        }
    ]
    store = RecordingStore()
    g = build_graph(
        **_common_deps(store=store, baseline_fn=lambda wt: _baseline(pre_existing=pre))
    )
    thread = "g18-pe-abort"
    result = await g.ainvoke(_initial(repo), config=_cfg(thread))
    intr = result.get("__interrupt__")
    assert intr and intr[0].value["gate"] == PRE_EXISTING
    assert intr[0].value["pre_existing"] == pre
    assert intr[0].value["count"] == 1
    result = await g.ainvoke(Command(resume={"decision": "abort"}), config=_cfg(thread))
    assert result["status"].value == "cancelled"


@pytest.mark.asyncio
async def test_pre_existing_modal_proceed_continues(tmp_path):
    repo = make_repo(tmp_path)
    pre = [
        {
            "check": "pytest",
            "location": "x",
            "root_cause": "baseline red",
            "classification": "pre_existing",
            "suggested_fix": "n/a",
        }
    ]
    store = RecordingStore()
    g = build_graph(
        **_common_deps(store=store, baseline_fn=lambda wt: _baseline(pre_existing=pre))
    )
    thread = "g18-pe-proceed"
    result = await g.ainvoke(_initial(repo), config=_cfg(thread))
    assert result.get("__interrupt__")
    result = await g.ainvoke(
        Command(resume={"decision": "proceed"}), config=_cfg(thread)
    )
    # proceed -> continue (now gate1); auto-approve gate1 + gate2
    while result.get("__interrupt__"):
        result = await g.ainvoke(
            Command(resume={"decision": "approve"}), config=_cfg(thread)
        )
    assert result["status"].value in ("success-with-warnings", "success")
    assert result.get("proceed_with_pre_existing") is True


# =============================================================================
# Final-review fix pass: C2 (approve not proceed for pre-existing)
# =============================================================================
def test_c2_pre_existing_requires_explicit_proceed_not_approve():
    assert normalize_pre_existing("approve")[0] == "abort"
    assert normalize_pre_existing({"decision": "approve"})[0] == "abort"
    assert normalize_pre_existing("approved")[0] == "abort"
    assert normalize_pre_existing({"approved": True})[0] == "abort"
    assert normalize_pre_existing("proceed")[0] == "proceed"
    assert normalize_pre_existing({"decision": "proceed"})[0] == "proceed"
    assert normalize_pre_existing({"proceed": True})[0] == "proceed"
    assert normalize_pre_existing("garbage")[0] == "abort"


def test_m1_gate_outcome_safe_default_cancelled():
    from app.gates import gate_outcome

    assert gate_outcome("") == "cancelled"
    assert gate_outcome("garbage") == "cancelled"


# =============================================================================
# Final-review fix pass: I1 (Approval.user/notes persisted)
# =============================================================================
@pytest.mark.asyncio
async def test_gate_approval_persists_user_and_notes(tmp_path):
    repo = make_repo(tmp_path)
    store = RecordingStore()
    g = build_graph(**_common_deps(store=store))
    thread = "g18-usernotes"
    result = await g.ainvoke(_initial(repo), config=_cfg(thread))
    assert result.get("__interrupt__")
    result = await g.ainvoke(
        Command(
            resume={
                "decision": "approve",
                "user": "tester",
                "notes": "hello world",
            }
        ),
        config=_cfg(thread),
    )
    # find persisted gate1 approval
    g1 = [a for a in store.approvals if a["gate"] == GATE1]
    assert g1, store.approvals
    assert g1[0]["decision"] == "approve"
    assert g1[0]["user"] == "tester"
    assert g1[0]["notes"] == "hello world"
