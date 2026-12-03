"""Task 23: offline end-to-end proof on real local uv repositories."""

from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path

import pytest
from langgraph.types import Command

from app.checks import original_tests_hash
from app.config import Settings
from app.contracts import (
    Confidence,
    Direction,
    ImpactAnalystOutput,
    MigrationEngineerOutput,
    ReleaseResearchOutput,
    RepoAnalystOutput,
    RunStatus,
    Severity,
)
from app.gitwork import commit_attempt, gitcmd
from app.graph import build_graph
from app.migration import MigrationPlan
from app.uv import read_current_version, sync, upgrade_package
from app.uv import run as uv_run

DEP = "demo-package"
ORIGINAL_TEST = b"from tiny_app import feature\n\n\ndef test_feature():\n    assert feature() == 'stable'\n"


def _wheel(root: Path, version: str) -> Path:
    """Create a real pure-Python wheel without network or a build backend."""
    distribution = DEP.replace("-", "_")
    wheel = root / f"{distribution}-{version}-py3-none-any.whl"
    dist_info = f"{distribution}-{version}.dist-info"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(f"{distribution}.py", "def feature():\n    return 'stable'\n")
        archive.writestr(
            f"{dist_info}/METADATA",
            f"Metadata-Version: 2.1\nName: {DEP}\nVersion: {version}\n",
        )
        archive.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: UpgradePilot-test\n"
            "Root-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(f"{dist_info}/RECORD", "")
    return wheel


def _repo(tmp_path: Path, from_version: str, wheelhouse: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / ".gitignore").write_text(".venv/\n__pycache__/\n", encoding="utf-8")
    (repo / "tiny_app.py").write_text(
        "from demo_package import feature\n\n__all__ = ['feature']\n", encoding="utf-8"
    )
    (repo / "tests" / "test_app.py").write_bytes(ORIGINAL_TEST)
    (repo / "pyproject.toml").write_text(
        f"""[project]
name = \"tiny-uv-app\"
version = \"0.1.0\"
requires-python = \">=3.15\"
dependencies = [\"{DEP}=={from_version}\"]

[tool.pytest.ini_options]
testpaths = [\"tests\"]

[tool.uv]
package = false
no-index = true
find-links = [\"{wheelhouse.resolve().as_uri()}\"]
""",
        encoding="utf-8",
    )
    subprocess.run(
        ["git", "init", "-b", "main", str(repo)], check=True, capture_output=True
    )
    uv_run(repo, "lock", "--offline")
    _git(repo, "config", "user.email", "e2e@example.com")
    _git(repo, "config", "user.name", "UpgradePilot E2E")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "baseline")
    return repo


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _offline_research(
    dep: str, from_version: str, to_version: str, direction: Direction
):
    return ReleaseResearchOutput(
        dep=dep,
        from_version=from_version,
        to_version=to_version,
        direction=direction,
        breaking_changes=[],
        citations=[],
        api_diff={"offline": True},
        gaps=[],
    )


def _offline_repo(repo_path: str, dep: str):
    return RepoAnalystOutput(
        usages=[], reexports=[], dynamic_usages=[], project_layout={}, checks_present=[]
    )


def _offline_impact(research, repo):
    return ImpactAnalystOutput(
        impact_map=[],
        severity=Severity.LOW,
        confidence=Confidence.HIGH,
        sufficient=True,
        gaps=[],
    )


def _empty_plan(impact, repo, research, add_tests):
    return MigrationPlan(changes=[], tests_to_add=[], add_tests=add_tests)


async def _run_offline(
    tmp_path: Path,
    *,
    from_version: str,
    to_version: str,
    direction: Direction,
    run_id: str,
    pre_existing_proceed: bool = False,
):
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    _wheel(wheelhouse, "1.0.0")
    _wheel(wheelhouse, "2.0.0")
    repo = _repo(tmp_path, from_version, wheelhouse)
    original_repo_bytes = _git(repo, "rev-parse", "main")
    original_test = (repo / "tests" / "test_app.py").read_bytes()
    baseline_test = subprocess.run(  # noqa: ASYNC221 - local git inspection in offline e2e
        ["git", "-C", str(repo), "show", "main:tests/test_app.py"],
        check=True,
        capture_output=True,
    ).stdout
    assert original_test == ORIGINAL_TEST == baseline_test
    original_hash = original_tests_hash(repo)
    settings = Settings(
        artifacts_root=tmp_path / "artifacts",
        tmp_root=tmp_path / "runs",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}",
    )
    graph = build_graph(
        research_fn=_offline_research,
        analyze_fn=_offline_repo,
        impact_fn=_offline_impact,
        plan_fn=_empty_plan,
        settings=settings,
        retry_budget=2,
        evidence_loop_budget=2,
    )
    config = {"configurable": {"thread_id": run_id}}
    initial = {
        "run_id": run_id,
        "repo_path": str(repo),
        "dep": DEP,
        "from_version": from_version,
        "to_version": to_version,
        "direction": direction,
    }
    paused = await graph.ainvoke(initial, config=config)
    while paused.get("__interrupt__"):
        kind = paused["__interrupt__"][0].value.get("gate", "gate1")
        if kind == "pre_existing":
            decision = "proceed" if pre_existing_proceed else "abort"
        else:
            decision = "approve"
        paused = await graph.ainvoke(
            Command(resume={"decision": decision}), config=config
        )
    result = paused
    assert result["status"] == RunStatus.SUCCESS_WITH_WARNINGS, json.dumps(
        {k: str(v) for k, v in result.items() if k != "events"}, indent=2, default=str
    )
    return result, repo, settings, original_repo_bytes, original_hash


@pytest.mark.parametrize(
    ("from_version", "to_version", "direction", "run_id"),
    [
        ("1.0.0", "2.0.0", Direction.UPGRADE, "offline-upgrade"),
        ("2.0.0", "1.0.0", Direction.DOWNGRADE, "offline-downgrade"),
    ],
)
async def test_offline_real_uv_upgrade_and_downgrade_patch_and_artifacts(
    tmp_path: Path,
    from_version: str,
    to_version: str,
    direction: Direction,
    run_id: str,
):
    result, repo, settings, original_head, original_hash = await _run_offline(
        tmp_path,
        from_version=from_version,
        to_version=to_version,
        direction=direction,
        run_id=run_id,
    )
    assert result["status"] == RunStatus.SUCCESS_WITH_WARNINGS
    assert result["worktree_path"]
    worktree = Path(result["worktree_path"])
    assert (worktree / "uv.lock").read_text(encoding="utf-8").find(
        f'version = "{to_version}"'
    ) >= 0
    assert (worktree / ".venv").is_dir()
    assert _git(repo, "rev-parse", "main") == original_head
    assert _git(repo, "status", "--porcelain") == ""
    assert original_tests_hash(repo) == original_hash
    original_at_base = subprocess.run(  # noqa: ASYNC221 - local git inspection in offline e2e
        ["git", "-C", str(repo), "show", "main:tests/test_app.py"],
        check=True,
        capture_output=True,
    ).stdout
    original_on_branch = subprocess.run(  # noqa: ASYNC221 - local git inspection in offline e2e
        [
            "git",
            "-C",
            str(worktree),
            "show",
            "HEAD:tests/test_app.py",
        ],
        check=True,
        capture_output=True,
    ).stdout
    assert original_on_branch == original_at_base == ORIGINAL_TEST
    assert (worktree / "tests" / "test_app.py").read_bytes() == ORIGINAL_TEST

    committed_evidence = json.loads(
        subprocess.run(  # noqa: ASYNC221 - local git inspection in offline e2e
            ["git", "-C", str(worktree), "show", "HEAD:evidence.json"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    assert isinstance(committed_evidence, list)
    sidecar = settings.artifacts_root / run_id
    assert (
        json.loads((sidecar / "evidence.json").read_text(encoding="utf-8"))
        == committed_evidence
    )
    assert (worktree / "migration-report.md").is_file()
    assert (sidecar / "migration-report.md").is_file()
    patch = Path(result["patch_path"]).read_text(encoding="utf-8")
    assert patch
    assert list((sidecar / "format-patch").glob("*.patch"))
    check = subprocess.run(  # noqa: ASYNC221 - local patch check in offline e2e
        ["git", "-C", str(repo), "apply", "--check", result["patch_path"]],
        check=False,
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
    # no silent checks: original suite ran and passed after migration
    verification = result["verification"]
    assert verification["passed"] is True
    assert any(
        r["kind"] == "pytest" and not r["skipped"]
        for r in verification["per_check_results"]
    )
    assert result["artifacts"]["per_attempt_commits_retained"] is True


async def test_offline_pre_existing_red_modal_proceed_is_success_with_warnings(
    tmp_path: Path,
):
    """A baseline-red original suite is warned, not hidden or counted as a regression."""
    # Build a repo whose unmodified test is red on main, then prove target verification
    # does not add a regression; this uses the real graph and real uv target sync.
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    _wheel(wheelhouse, "1.0.0")
    _wheel(wheelhouse, "2.0.0")
    repo = _repo(tmp_path, "1.0.0", wheelhouse)
    (repo / "tests" / "test_app.py").write_text(
        "def test_pre_existing_failure():\n    assert False, 'already red on main'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "tests/test_app.py")
    _git(repo, "commit", "-m", "pre-existing red")
    original_test = (repo / "tests" / "test_app.py").read_bytes()
    run_id = "offline-pre-existing"
    settings = Settings(
        artifacts_root=tmp_path / "artifacts", tmp_root=tmp_path / "runs"
    )
    graph = build_graph(
        research_fn=_offline_research,
        analyze_fn=_offline_repo,
        impact_fn=_offline_impact,
        plan_fn=_empty_plan,
        settings=settings,
    )
    config = {"configurable": {"thread_id": run_id}}
    paused = await graph.ainvoke(
        {
            "run_id": run_id,
            "repo_path": str(repo),
            "dep": DEP,
            "from_version": "1.0.0",
            "to_version": "2.0.0",
            "direction": Direction.UPGRADE,
        },
        config=config,
    )
    saw_pre_existing = False
    while paused.get("__interrupt__"):
        interrupt = paused["__interrupt__"][0].value
        kind = interrupt.get("gate", "gate1")
        if kind == "pre_existing":
            saw_pre_existing = True
            assert interrupt.get("pre_existing") or interrupt.get("count", 0) > 0
            resume = {"decision": "proceed"}
        else:
            resume = {"decision": "approve"}
        paused = await graph.ainvoke(Command(resume=resume), config=config)
    assert saw_pre_existing
    # Baseline-red original suite remains red on target; it is pre-existing, not a migration regression.
    assert paused["verification"]["passed"] is True
    assert paused["verification"]["regressions_vs_baseline"] == []
    assert paused["status"] == RunStatus.SUCCESS_WITH_WARNINGS
    assert paused["pre_existing"]
    worktree = Path(paused["worktree_path"])
    assert (worktree / "tests" / "test_app.py").read_bytes() == original_test


def _broken_apply(plan, wt, feedback):
    """Idempotent migration-caused break; committed once per attempt."""
    target = wt.path / "tiny_app.py"
    target.write_text("def feature():\n    return 'broken'\n", encoding="utf-8")
    if gitcmd.run_git(wt.path, "status", "--porcelain").stdout.strip():
        sha = commit_attempt(wt, "migration attempt: intentionally breaking feature")
    else:
        sha = gitcmd.git_output(wt.path, "rev-parse", "HEAD")
    return MigrationEngineerOutput(
        applied_changes=[],
        commits=[sha],
        tests_added=[],
        notes="intentional retry test",
    )


async def test_offline_migration_caused_retries_exhaust_to_needs_manual_review(
    tmp_path: Path,
):
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    _wheel(wheelhouse, "1.0.0")
    _wheel(wheelhouse, "2.0.0")
    repo = _repo(tmp_path, "1.0.0", wheelhouse)
    original_test = (repo / "tests" / "test_app.py").read_bytes()
    run_id = "offline-retry"
    graph = build_graph(
        research_fn=_offline_research,
        analyze_fn=_offline_repo,
        impact_fn=_offline_impact,
        plan_fn=_empty_plan,
        apply_fn=_broken_apply,
        upgrade_fn=lambda *args: None,
        settings=Settings(
            artifacts_root=tmp_path / "artifacts", tmp_root=tmp_path / "runs"
        ),
        retry_budget=2,
    )
    config = {"configurable": {"thread_id": run_id}}
    paused = await graph.ainvoke(
        {
            "run_id": run_id,
            "repo_path": str(repo),
            "dep": DEP,
            "from_version": "1.0.0",
            "to_version": "2.0.0",
            "direction": Direction.UPGRADE,
        },
        config=config,
    )
    saw_gate2 = False
    while paused.get("__interrupt__"):
        kind = paused["__interrupt__"][0].value.get("gate", "gate1")
        saw_gate2 = saw_gate2 or kind == "gate2"
        paused = await graph.ainvoke(
            Command(resume={"decision": "approve"}), config=config
        )
    assert not saw_gate2
    assert paused["status"] == RunStatus.NEEDS_MANUAL_REVIEW
    assert paused["retry_attempts_used"] == 2
    assert (
        len(paused["retry_attempts_log"]) == 3
    )  # initial + two migration-caused retries
    assert paused["retry_result"]["status"] == RunStatus.NEEDS_MANUAL_REVIEW.value
    assert paused["retry_result"]["attempts_used"] == 2
    assert paused["verification"]["regressions_vs_baseline"]
    assert (
        Path(paused["worktree_path"]) / "tests" / "test_app.py"
    ).read_bytes() == original_test


@pytest.mark.network
def test_pydantic_v1_to_v2_real_uv_network(tmp_path: Path):
    """Real Pydantic v1->v2 target-only resolution on the configured package index."""
    project = tmp_path / "pydantic-app"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        """[project]
name = \"pydantic-e2e\"
version = \"0.1.0\"
requires-python = \">=3.11\"
dependencies = [\"pydantic==1.10.24\"]

[tool.uv]
package = false
""",
        encoding="utf-8",
    )
    sync(project)
    assert read_current_version(project, "pydantic") == "1.10.24"
    result = upgrade_package(project, "pydantic", "2.14.4")
    assert result.installed_version == "2.14.4"
    assert read_current_version(project, "pydantic") == "2.14.4"
    assert "pydantic==2.14.4" in (project / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    # v1->v2 may add target-required transitive packages; existing unrelated pins stay put.
    assert result.lock_diff.changed_versions["pydantic"] == ("1.10.24", "2.14.4")
    assert result.python.requires_python == ">=3.11"
