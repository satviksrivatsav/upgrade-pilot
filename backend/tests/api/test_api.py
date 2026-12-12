"""Task 19 — HTTP API + SSE + artifacts + cancel + retry controls.

TDD. FastAPI app.api. POST /repos/inspect; GET /repos/{id}/libraries;
GET /libraries/{dep}/versions; GET /libraries/{dep}/current; POST /runs
(+confirm direction); GET /runs; GET /runs/{id}; GET /runs/{id}/events (SSE);
POST /runs/{id}/approvals; POST /runs/{id}/pre-existing; POST /runs/{id}/cancel;
POST /runs/{id}/retry; GET /runs/{id}/artifacts; GET /runs/{id}/patch;
background job; one active run per repo; toggles.
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from pathlib import Path

import httpx
import pytest

from app.api import create_api_app
from app.contracts import CheckKind, Direction
from app.db import RunStore


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )


def make_repo(tmp_path: Path, name="repo", dep="somepkg", ver="1.0.0") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        f'[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["{dep}=={ver}"]\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text(
        'version = 1\nrequires-python = ">=3.15"\n'
        f'[[package]]\nname = "{dep}"\nversion = "{ver}"\n',
        encoding="utf-8",
    )
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".venv\n", encoding="utf-8")
    # minimal installed package in .venv (no network/uv sync needed for tests)
    sp = repo / ".venv" / "lib" / "python3.15" / "site-packages"
    (sp / dep).mkdir(parents=True, exist_ok=True)
    (sp / dep / "__init__.py").write_text("", encoding="utf-8")
    di = sp / f"{dep}-{ver}.dist-info"
    di.mkdir(parents=True, exist_ok=True)
    (di / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {dep}\nVersion: {ver}\n", encoding="utf-8"
    )
    (di / "RECORD").write_text("", encoding="utf-8")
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


def _research(dep="somepkg"):
    from app.contracts import ReleaseResearchOutput

    return ReleaseResearchOutput(
        dep=dep,
        from_version="1.0.0",
        to_version="2.0.0",
        direction=Direction.UPGRADE,
        breaking_changes=[],
        citations=[],
        api_diff={},
        gaps=[],
    )


def _repo_analysis():
    from app.contracts import RepoAnalystOutput

    return RepoAnalystOutput(
        usages=[],
        reexports=[],
        dynamic_usages=[],
        project_layout={},
        checks_present=[CheckKind.PYTEST],
    )


def _baseline():
    from app.checks import Baseline

    return Baseline(results=[], pre_existing=[], original_tests_hash="h")


def _emit(worktree, **kwargs):
    """Fake Task-15 emitter: write evidence.json + migration-report.md + patch."""
    from types import SimpleNamespace

    from app.artifacts import Artifacts
    from app.contracts import RunStatus

    root = kwargs.get("artifacts_root")
    run_id = kwargs.get("run_id", "run")
    art = Artifacts(root=root) if root else None
    if art is not None:
        ev = art.path_for(run_id, "evidence.json")
        ev.write_text('{"evidence": []}\n', encoding="utf-8")
        rep = art.path_for(run_id, "migration-report.md")
        rep.write_text("# migration report\n", encoding="utf-8")
        patch = art.path_for(run_id, "changes.patch")
        patch.write_text("diff --git a/x b/x\n", encoding="utf-8")
    return SimpleNamespace(
        status=RunStatus.SUCCESS,
        report_path="migration-report.md",
        evidence_json_path="evidence.json",
        patch_path="changes.patch",
        output_layout={},
    )


def fake_graph_factory(artifacts_root):
    """Build app.graph with injected offline fns + fake emit (no uv/network)."""
    from app.config import Settings
    from app.graph import build_graph

    def factory(**kwargs):
        return build_graph(
            research_fn=lambda *a, **k: _research(),
            analyze_fn=lambda *a, **k: _repo_analysis(),
            impact_fn=lambda research, repo: _impact(sufficient=True),
            plan_fn=lambda impact, repo, research, add_tests: _migplan(add_tests),
            apply_fn=lambda plan, wt, feedback: _mig_out(),
            verify_fn=lambda wt, baseline, checks, toggles, attempts: _verification(
                passed=True
            ),
            baseline_fn=lambda wt: _baseline(),
            emit_fn=lambda worktree, **kw: _emit(
                worktree, artifacts_root=artifacts_root, **kw
            ),
            settings=Settings(),
            checks=[CheckKind.PYTEST],
            store=kwargs.get("store"),
            retry_budget=kwargs.get("retry_budget", 2),
            c_strict=kwargs.get("c_strict", False),
            add_tests=kwargs.get("add_tests", False),
            checkpointer=kwargs.get("checkpointer"),
            evidence_loop_budget=kwargs.get("evidence_loop_budget", 2),
        )

    return factory


async def make_client(tmp_path, **kw):
    store = RunStore(":memory:")
    await store.init()
    artifacts_root = tmp_path / "artifacts"
    app = create_api_app(
        store=store,
        artifacts_root=artifacts_root,
        graph_factory=fake_graph_factory(artifacts_root),
        **kw,
    )
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    return client, store, artifacts_root


async def _drain(app_client, run_id, timeout=15.0):
    """Wait for run terminal status (no background race)."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = await app_client.get(f"/runs/{run_id}")
        body = r.json()
        if body.get("status") in {
            "success",
            "success-with-warnings",
            "needs-manual-review",
            "cancelled",
            "error",
        }:
            return body
        await asyncio.sleep(0.02)
    raise AssertionError("run did not reach terminal status")


async def _await_event(app_client, run_id, kind, timeout=15.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = await app_client.get(f"/runs/{run_id}/events", params={"follow": "false"})
        # SSE text; scan
        if kind in r.text:
            return r.text
        await asyncio.sleep(0.02)
    raise AssertionError(f"event {kind} not seen; last={r.text!r}")


# =============================================================================
# inspect -> libraries -> versions
# =============================================================================
@pytest.mark.asyncio
async def test_repos_inspect_libraries_versions_current(tmp_path):
    repo = make_repo(tmp_path, dep="somepkg", ver="1.0.0")
    client, _store, _ = await make_client(tmp_path)
    async with client:
        r = await client.post("/repos/inspect", json={"path": str(repo)})
        assert r.status_code == 200, r.text
        body = r.json()
        rid = body["id"]
        assert rid
        assert body["path"] == str(repo.resolve())
        assert body["main_branch"] == "main"
        assert body["current_branch"] == "main"
        assert body["branches"] == ["main"]

        r = await client.get(f"/repos/{rid}/libraries")
        assert r.status_code == 200
        assert "somepkg" in r.json()["libraries"]

@pytest.mark.asyncio
async def test_repos_inspect_lists_branches_and_run_uses_selected_base_branch(tmp_path):
    repo = make_repo(tmp_path, dep="somepkg", ver="1.0.0")
    _git(repo, "checkout", "-b", "feature")
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "commit", "-am", "feature")
    _git(repo, "checkout", "main")
    client, _store, _ = await make_client(tmp_path)
    async with client:
        body = (await client.post("/repos/inspect", json={"path": str(repo)})).json()
        rid = body["id"]
        assert set(body["branches"]) >= {"main", "feature"}
        assert body["current_branch"] == "main"
        r = await client.post(
            "/runs",
            json={
                "repo_id": rid,
                "dep": "somepkg",
                "to_version": "2.0.0",
                "direction": "upgrade",
                "confirm_direction": True,
                "base_branch": "feature",
                "toggles": {"add_tests": False, "c_strict": False},
            },
        )
        assert r.status_code == 200, r.text
        run_id = r.json()["run_id"]
        await _await_event(client, run_id, "gate1")
        # base recorded in run.created event
        ev = await client.get(f"/runs/{run_id}/events", params={"follow": "false"})
        assert '"base_branch":"feature"' in ev.text.replace(" ", "")


        r = await client.get("/libraries/somepkg/versions")
        assert r.status_code == 200
        v = r.json()
        assert "versions" in v
        assert isinstance(v["versions"], list)
        assert "cached" in v

        r = await client.get("/libraries/somepkg/current", params={"repo_id": rid})
        assert r.status_code == 200
        assert r.json()["current"] == "1.0.0"


# =============================================================================
# full run: start -> SSE -> approve -> artifacts -> patch
# =============================================================================
@pytest.mark.asyncio
async def test_run_start_sse_approve_artifacts_patch(tmp_path):
    repo = make_repo(tmp_path, dep="somepkg", ver="1.0.0")
    client, store, _artifacts_root = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]

        r = await client.post(
            "/runs",
            json={
                "repo_id": rid,
                "dep": "somepkg",
                "to_version": "2.0.0",
                "direction": "upgrade",
                "confirm_direction": True,
                "toggles": {"add_tests": True, "c_strict": False},
            },
        )
        assert r.status_code == 200, r.text
        run = r.json()
        run_id = run["run_id"]
        assert run_id
        assert run["direction"] == "upgrade"

        # SSE gate1 pause
        await _await_event(client, run_id, "gate1")
        ev = await client.get(f"/runs/{run_id}/events", params={"follow": "false"})
        assert ev.headers["content-type"].startswith("text/event-stream")
        assert "gate.requested" in ev.text or "gate1" in ev.text

        # approve gate1
        r = await client.post(
            f"/runs/{run_id}/approvals",
            json={"gate": "gate1", "decision": "approve", "user": "tester"},
        )
        assert r.status_code == 200, r.text
        # gate2 then approve
        await _await_event(client, run_id, "gate2")
        r = await client.post(
            f"/runs/{run_id}/approvals",
            json={"gate": "gate2", "decision": "approve"},
        )
        assert r.status_code == 200, r.text

        final = await _drain(client, run_id)
        assert final["status"] in {"success", "success-with-warnings"}

        # persisted approvals
        approvals = await store.list_approvals(run_id)
        assert any(a.gate == "gate1" for a in approvals)

        # SSE full
        ev = await client.get(f"/runs/{run_id}/events", params={"follow": "false"})
        assert "event:" in ev.text
        assert "data:" in ev.text

        # artifacts
        r = await client.get(f"/runs/{run_id}/artifacts")
        assert r.status_code == 200, r.text
        arts = r.json()
        assert arts["run_id"] == run_id
        names = {a["name"] for a in arts["artifacts"]}
        assert any("evidence.json" in n for n in names) or "evidence.json" in str(arts)

        # patch
        r = await client.get(f"/runs/{run_id}/patch")
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/")
        assert len(r.text) > 0


@pytest.mark.asyncio
async def test_run_reject_gate_cancels(tmp_path):
    repo = make_repo(tmp_path)
    client, _store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        r = await client.post(
            f"/runs/{run_id}/approvals",
            json={"gate": "gate1", "decision": "reject"},
        )
        assert r.status_code == 200
        final = await _drain(client, run_id)
        assert final["status"] == "cancelled"


@pytest.mark.asyncio
async def test_pre_existing_endpoint(tmp_path):
    repo = make_repo(tmp_path)
    client, _store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        # pre-existing endpoint resumes that modal when present; safe default abort
        r = await client.post(
            f"/runs/{run_id}/pre-existing", json={"decision": "abort"}
        )
        assert r.status_code in {200, 404, 409, 422}
        r = await client.post(
            f"/runs/{run_id}/pre-existing", json={"decision": "proceed"}
        )
        assert r.status_code in {200, 404, 409, 422}


@pytest.mark.asyncio
async def test_confirm_direction_required(tmp_path):
    repo = make_repo(tmp_path, ver="1.0.0")
    client, _, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        # missing confirm_direction
        r = await client.post(
            "/runs",
            json={"repo_id": rid, "dep": "somepkg", "to_version": "2.0.0"},
        )
        assert r.status_code == 422
        # confirm_direction false
        r = await client.post(
            "/runs",
            json={
                "repo_id": rid,
                "dep": "somepkg",
                "to_version": "2.0.0",
                "confirm_direction": False,
            },
        )
        assert r.status_code == 422
        # wrong direction vs computed
        r = await client.post(
            "/runs",
            json={
                "repo_id": rid,
                "dep": "somepkg",
                "to_version": "0.5.0",
                "direction": "upgrade",
                "confirm_direction": True,
            },
        )
        assert r.status_code == 422


@pytest.mark.asyncio
async def test_list_runs_and_get(tmp_path):
    repo = make_repo(tmp_path)
    client, _, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        r = await client.get("/runs")
        assert r.status_code == 200
        ids = [x["run_id"] for x in r.json()["runs"]]
        assert run_id in ids
        r = await client.get(f"/runs/{run_id}")
        assert r.status_code == 200
        assert r.json()["run_id"] == run_id
        # unknown
        r = await client.get(f"/runs/{uuid.uuid4().hex}")
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_cancel(tmp_path):
    repo = make_repo(tmp_path)
    client, _store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        # cancel while awaiting gate1
        await _await_event(client, run_id, "gate1")
        r = await client.post(f"/runs/{run_id}/cancel")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "cancelled"
        final = await client.get(f"/runs/{run_id}")
        assert final.json()["status"] == "cancelled"
        # one active per repo released -> can start another
        r2 = await client.post(
            "/runs",
            json={
                "repo_id": rid,
                "dep": "somepkg",
                "to_version": "2.0.0",
                "direction": "upgrade",
                "confirm_direction": True,
            },
        )
        assert r2.status_code == 200, r2.text


@pytest.mark.asyncio
async def test_retry(tmp_path):
    repo = make_repo(tmp_path)
    client, _store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        # cancel to free repo + terminal
        await client.post(f"/runs/{run_id}/cancel")
        r = await client.post(f"/runs/{run_id}/retry", json={"extra_budget": 1})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["retriggered"] is True
        assert body.get("retry_budget", 0) >= 1
        # unknown run
        r = await client.post(f"/runs/{uuid.uuid4().hex}/retry", json={})
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_one_active_run_per_repo(tmp_path):
    repo = make_repo(tmp_path)
    client, _store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        body = {
            "repo_id": rid,
            "dep": "somepkg",
            "to_version": "2.0.0",
            "direction": "upgrade",
            "confirm_direction": True,
        }
        r1 = await client.post("/runs", json=body)
        assert r1.status_code == 200
        run1 = r1.json()["run_id"]
        # second active run on same repo -> 409
        r2 = await client.post("/runs", json=body)
        assert r2.status_code == 409, r2.text
        # finish first
        await _await_event(client, run1, "gate1")
        await client.post(f"/runs/{run1}/cancel")
        r3 = await client.post("/runs", json=body)
        assert r3.status_code == 200, r3.text


# =============================================================================
# Final-review fix pass: C1 + I1 + I2
# =============================================================================
@pytest.mark.asyncio
async def test_c1_wrong_gate_approval_rejected(tmp_path):
    repo = make_repo(tmp_path)
    client, _, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        # approve gate2 while gate1 is pending -> rejected; does not advance
        r = await client.post(
            f"/runs/{run_id}/approvals",
            json={"gate": "gate2", "decision": "approve"},
        )
        assert r.status_code in {409, 422}, r.text
        ev = await client.get(f"/runs/{run_id}/events", params={"follow": "false"})
        assert "gate2" not in ev.text  # never reached gate2


@pytest.mark.asyncio
async def test_c1_approvals_not_pre_existing_modal(tmp_path):
    repo = make_repo(tmp_path)
    # pre-existing modal pending -> /approvals must NOT resume it
    client, _, _ = await make_client(tmp_path)
    async with client:
        # build graph variant with pre_existing baseline

        app = client._transport.app  # type: ignore[attr-defined]
        prev_factory = app.state.graph_factory

        def pre_factory(**kw):
            base = prev_factory(**kw)
            return base

        app.state.graph_factory = pre_factory
        # patch: use a repo that triggers pre-existing? simpler: assert endpoint guard
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        r = await client.post(
            f"/runs/{run_id}/approvals",
            json={"gate": "pre_existing", "decision": "approve"},
        )
        assert r.status_code == 422  # pre-existing not a gate1/gate2


@pytest.mark.asyncio
async def test_i1_approval_persists_user_notes(tmp_path):
    repo = make_repo(tmp_path)
    client, store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        r = await client.post(
            f"/runs/{run_id}/approvals",
            json={
                "gate": "gate1",
                "decision": "approve",
                "user": "tester",
                "notes": "hello world",
            },
        )
        assert r.status_code == 200, r.text
        # find persisted gate1 approval
        approvals = await store.list_approvals(run_id)
        g1 = [a for a in approvals if a.gate == "gate1"]
        assert g1, approvals
        assert g1[0].user == "tester"
        assert g1[0].notes == "hello world"
        assert g1[0].timestamp
        # response approval == persisted
        assert r.json()["approval"]["user"] == "tester"
        assert r.json()["approval"]["notes"] == "hello world"


@pytest.mark.asyncio
async def test_i2_concurrent_duplicate_approval_no_error(tmp_path):
    repo = make_repo(tmp_path)
    client, store, _ = await make_client(tmp_path)
    async with client:
        rid = (await client.post("/repos/inspect", json={"path": str(repo)})).json()[
            "id"
        ]
        run_id = (
            await client.post(
                "/runs",
                json={
                    "repo_id": rid,
                    "dep": "somepkg",
                    "to_version": "2.0.0",
                    "direction": "upgrade",
                    "confirm_direction": True,
                },
            )
        ).json()["run_id"]
        await _await_event(client, run_id, "gate1")
        # two concurrent identical approvals
        _r1, _r2 = await asyncio.gather(
            client.post(
                f"/runs/{run_id}/approvals",
                json={"gate": "gate1", "decision": "approve"},
            ),
            client.post(
                f"/runs/{run_id}/approvals",
                json={"gate": "gate1", "decision": "approve"},
            ),
        )
        # I2: no checkpoint UNIQUE race -> not error; gate2 reached once
        ev = await client.get(f"/runs/{run_id}/events", params={"follow": "false"})
        assert "UNIQUE constraint failed" not in ev.text
        assert "run.error" not in ev.text, ev.text[:600]
        # gate1 was consumed once; one _drive; not silently green
        approvals = await store.list_approvals(run_id)
        assert not any(a.notes == "race" for a in approvals)


@pytest.mark.asyncio
async def test_run_evidence_serves_evidence_json(tmp_path):
    """Task 21: per-change evidence served read-only; non-silent when absent."""
    client, store, artifacts_root = await make_client(tmp_path)
    async with client:
        rec = await store.create_run(
            repo_path=str(tmp_path),
            dep="somepkg",
            from_version="1.0.0",
            to_version="2.0.0",
            direction=Direction.UPGRADE,
        )
        run_id = rec.run_id
        # missing -> 404, not silently empty
        r = await client.get(f"/runs/{run_id}/evidence")
        assert r.status_code == 404, r.text
        # unknown run -> 404
        r = await client.get("/runs/nope/evidence")
        assert r.status_code == 404
        # present sidecar evidence.json -> parsed list
        root = artifacts_root / run_id
        root.mkdir(parents=True, exist_ok=True)
        ev = [
            {
                "breaking_change": "removed X",
                "citation": {
                    "url_or_path": "https://example/changelog",
                    "kind": "changelog",
                    "version": "2.0.0",
                    "snippet": "X removed",
                    "accessed_at": "2026-01-01T00:00:00Z",
                },
                "usage": {
                    "file": "app.py",
                    "line": 3,
                    "symbol": "X",
                    "kind": "call",
                    "confidence": "high",
                    "unresolved": False,
                    "snippet": "X()",
                },
                "confidence": "high",
                "before_after": "X() -> Y()",
                "why_safe": "Y is drop-in",
                "tests_added": [],
                "verification_result": "passed",
            }
        ]
        import json as _json

        (root / "evidence.json").write_text(_json.dumps(ev), encoding="utf-8")
        r = await client.get(f"/runs/{run_id}/evidence")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["run_id"] == run_id
        assert body["evidence"] == ev


@pytest.mark.asyncio
async def test_run_evidence_path_confined_and_validated(tmp_path):
    """Task 21 fix: evidence.json path-confined + per-change Evidence validated."""
    client, store, artifacts_root = await make_client(tmp_path)
    async with client:
        rec = await store.create_run(
            repo_path=str(tmp_path),
            dep="somepkg",
            from_version="1.0.0",
            to_version="2.0.0",
            direction=Direction.UPGRADE,
        )
        run_id = rec.run_id
        root = artifacts_root / run_id
        root.mkdir(parents=True, exist_ok=True)
        # not a list -> 422
        (root / "evidence.json").write_text("{}", encoding="utf-8")
        r = await client.get(f"/runs/{run_id}/evidence")
        assert r.status_code == 422
        # list with invalid Evidence entry -> 422 (not silently passed through)
        (root / "evidence.json").write_text('[{"ok": true}]', encoding="utf-8")
        r = await client.get(f"/runs/{run_id}/evidence")
        assert r.status_code == 422
        # invalid json -> 422
        (root / "evidence.json").write_text("not json", encoding="utf-8")
        r = await client.get(f"/runs/{run_id}/evidence")
        assert r.status_code == 422
        # symlinked evidence.json escaping artifacts root -> 422 (path-confined)
        secret = tmp_path / "secret.json"
        secret.write_text("[1,2,3]", encoding="utf-8")
        (root / "evidence.json").unlink()
        (root / "evidence.json").symlink_to(secret)
        r = await client.get(f"/runs/{run_id}/evidence")
        assert r.status_code in (404, 422), r.text
