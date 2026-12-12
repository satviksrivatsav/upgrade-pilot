"""TDD tests for `/runs` sub-repo path propagation (Task 3).

Covers: run record `repo_path` = discovered sub-repo (not git root) when
`mono_repo=true`; `current_version`/`check_already_at_target` run against the
sub-repo; git worktree stays at the root. No new request field: `mono_repo` is
bound to `repo_id` at inspect time.

No network; tmp_path fixtures + fake graph factory (no real uv).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.api import create_api_app
from app.db import RunStore


def _git(
    repo: Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        text=True,
        capture_output=True,
    )


def _make_uv_subrepo(
    base: Path, name: str, dep: str = "pydantic", ver: str = "1.10.0"
) -> Path:
    """A uv-managed python project (pyproject + uv.lock + installed dep in .venv)."""
    sub = base / name
    sub.mkdir()
    (sub / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "0.0.0"\n'
        f'dependencies=["{dep}=={ver}"]\n',
        encoding="utf-8",
    )
    (sub / "uv.lock").write_text(
        'version = 1\nrequires-python = ">=3.15"\n'
        f'[[package]]\nname = "{dep}"\nversion = "{ver}"\n',
        encoding="utf-8",
    )
    (sub / "app.py").write_text("x = 1\n", encoding="utf-8")
    sp = sub / ".venv" / "lib" / "python3.15" / "site-packages"
    dist = sp / f"{dep}-{ver}.dist-info"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {dep}\nVersion: {ver}\n", encoding="utf-8"
    )
    (dist / "RECORD").write_text("", encoding="utf-8")
    return sub


def make_monorepo(tmp_path: Path) -> Path:
    """Git root (NOT uv-managed) with a uv-managed `backend/` sub-repo."""
    root = tmp_path / "mono"
    root.mkdir()
    (root / "README.md").write_text("# mono\n", encoding="utf-8")
    _make_uv_subrepo(root, "backend")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "init")
    return root


class _FakeGraph:
    """Minimal fake graph: `ainvoke` returns a success result (no real uv)."""

    async def ainvoke(self, arg, config=None):
        return {"status": "success", "events": [], "current_node": "report"}


def fake_graph_factory(**kwargs):
    return _FakeGraph()


async def make_client(tmp_path: Path):
    store = RunStore(":memory:")
    await store.init()
    artifacts_root = tmp_path / "artifacts"
    app = create_api_app(
        store=store,
        artifacts_root=artifacts_root,
        graph_factory=fake_graph_factory,
    )
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    return client, app, store


@pytest.mark.asyncio
async def test_run_store_records_subrepo_path(tmp_path):
    root = make_monorepo(tmp_path)
    sub_repo = root / "backend"
    client, _app, store = await make_client(tmp_path)
    async with client:
        r = await client.post(
            "/repos/inspect", json={"path": str(root), "mono_repo": True}
        )
        assert r.status_code == 200, r.text
        repo_id = r.json()["id"]

        captured = {"current_version_path": None, "already_at_target_path": None}
        import app.versions as versions_mod

        def cur(path, dep):
            captured["current_version_path"] = str(path)
            return "1.10.0"

        def aaat(path, dep, target):
            captured["already_at_target_path"] = str(path)
            return False

        with (
            patch.object(versions_mod, "current_version", cur),
            patch.object(versions_mod, "check_already_at_target", aaat),
        ):
            rr = await client.post(
                "/runs",
                json={
                    "repo_id": repo_id,
                    "dep": "pydantic",
                    "to_version": "1.11.0",
                    "confirm_direction": True,
                    "confirmation": {
                        "dep": "pydantic",
                        "from_version": "1.10.0",
                        "to_version": "1.11.0",
                        "direction": "upgrade",
                    },
                },
            )
        assert rr.status_code == 200, rr.text
        # current_version + check_already_at_target ran against the sub-repo
        assert captured["current_version_path"] == str(sub_repo.resolve())
        assert captured["already_at_target_path"] == str(sub_repo.resolve())

    # stored run record targets the sub-repo, not the git root
    rec = await store.get(rr.json()["run_id"])
    assert rec.repo_path == str(sub_repo.resolve())
    assert rec.repo_path != str(root.resolve())


@pytest.mark.asyncio
async def test_run_defaults_to_root_when_mono_false(tmp_path):
    """No regression: a plain uv repo at root (mono_repo=false) targets the root."""
    root = _make_uv_subrepo(tmp_path, "repo")  # root itself is uv-managed
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "init")
    client, _app, store = await make_client(tmp_path)
    async with client:
        r = await client.post("/repos/inspect", json={"path": str(root)})
        assert r.status_code == 200, r.text
        repo_id = r.json()["id"]
        assert r.json()["mono_repo"] is False
        assert r.json()["sub_repo_path"] == ""

        def cur(path, dep):
            return "1.10.0"

        def aaat(path, dep, target):
            return False

        import app.versions as versions_mod

        with (
            patch.object(versions_mod, "current_version", cur),
            patch.object(versions_mod, "check_already_at_target", aaat),
        ):
            rr = await client.post(
                "/runs",
                json={
                    "repo_id": repo_id,
                    "dep": "pydantic",
                    "to_version": "1.11.0",
                    "confirm_direction": True,
                    "confirmation": {
                        "dep": "pydantic",
                        "from_version": "1.10.0",
                        "to_version": "1.11.0",
                        "direction": "upgrade",
                    },
                },
            )
        assert rr.status_code == 200, rr.text
    rec = await store.get(rr.json()["run_id"])
    assert rec.repo_path == str(root.resolve())


@pytest.mark.asyncio
async def test_git_root_preserved_for_worktree_uv_ops_at_subrepo(tmp_path):
    """The git root remains identifiable (branches/head at root) while uv path is sub-repo."""
    root = make_monorepo(tmp_path)
    sub_repo = root / "backend"
    client, _app, store = await make_client(tmp_path)
    async with client:
        r = await client.post(
            "/repos/inspect", json={"path": str(root), "mono_repo": True}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        repo_id = body["id"]
        # inspect returns sub-repo as `path` (uv target) but branches/head come
        # from the git repo (root).
        assert body["path"] == str(sub_repo.resolve())
        assert body["branches"] == ["main"]

        def cur(path, dep):
            return "1.10.0"

        def aaat(path, dep, target):
            return False

        import app.versions as versions_mod

        with (
            patch.object(versions_mod, "current_version", cur),
            patch.object(versions_mod, "check_already_at_target", aaat),
        ):
            rr = await client.post(
                "/runs",
                json={
                    "repo_id": repo_id,
                    "dep": "pydantic",
                    "to_version": "1.11.0",
                    "confirm_direction": True,
                    "confirmation": {
                        "dep": "pydantic",
                        "from_version": "1.10.0",
                        "to_version": "1.11.0",
                        "direction": "upgrade",
                    },
                },
            )
        assert rr.status_code == 200, rr.text

    rec = await store.get(rr.json()["run_id"])
    assert rec.repo_path == str(sub_repo.resolve())
    # repo_id binding: the same repo_id still resolves to the sub-repo path.
    repo_rec = _app.state.repos[repo_id]
    assert repo_rec["path"] == str(sub_repo.resolve())
    assert repo_rec["mono_repo"] is True
