"""TDD tests for `POST /repos/inspect` mono_repo flag (Task 2).

Covers: sub-repo discovery via inspect when `mono_repo=true`, default `false`
root validation, root-not-uv-but-subrepo-is, no-sub-repo 400, and the stored
per-`repo_id` record carrying `mono_repo`/`sub_repo_path`.
No network; tmp_path fixtures.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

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


def make_uv_repo(
    tmp_path: Path, name: str, dep: str = "somepkg", ver: str = "1.0.0"
) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        f'[project]\nname = "fixture"\nversion = "0.0.0"\ndependencies=["{dep}=={ver}"]\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text(
        'version = 1\nrequires-python = ">=3.15"\n'
        f'[[package]]\nname = "{dep}"\nversion = "{ver}"\n',
        encoding="utf-8",
    )
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def make_monorepo(tmp_path: Path) -> Path:
    """Git root (NOT uv-managed) with a uv-managed `backend/` sub-repo."""
    root = tmp_path / "mono"
    root.mkdir()
    (root / "README.md").write_text("# mono\n", encoding="utf-8")
    backend = root / "backend"
    backend.mkdir()
    (backend / "pyproject.toml").write_text(
        '[project]\nname = "backend"\nversion = "0.0.0"\ndependencies=["pydantic==1.10.0"]\n',
        encoding="utf-8",
    )
    (backend / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (backend / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "init")
    return root


async def make_client(tmp_path: Path):
    store = RunStore(":memory:")
    await store.init()
    artifacts_root = tmp_path / "artifacts"
    app = create_api_app(store=store, artifacts_root=artifacts_root)
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    return client, app, store


@pytest.mark.asyncio
async def test_inspect_mono_repo_true_finds_subrepo(tmp_path):
    root = make_monorepo(tmp_path)
    client, app, _store = await make_client(tmp_path)
    async with client:
        r = await client.post(
            "/repos/inspect", json={"path": str(root), "mono_repo": True}
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mono_repo"] is True
    assert body["sub_repo_path"] == str((root / "backend").resolve())
    assert body["path"] == str((root / "backend").resolve())
    assert "main" in body["branches"]
    # stored record carries the flag + resolved sub-repo path
    rec = app.state.repos[body["id"]]
    assert rec["mono_repo"] is True
    assert rec["sub_repo_path"] == str((root / "backend").resolve())
    assert rec["path"] == str((root / "backend").resolve())


@pytest.mark.asyncio
async def test_inspect_mono_repo_false_root_validates(tmp_path):
    repo = make_uv_repo(tmp_path, "uvroot")
    client, _app, _store = await make_client(tmp_path)
    async with client:
        r = await client.post("/repos/inspect", json={"path": str(repo)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mono_repo"] is False
    assert body["sub_repo_path"] == ""
    assert body["path"] == str(repo.resolve())


@pytest.mark.asyncio
async def test_inspect_mono_repo_root_not_uv_but_subrepo_is(tmp_path):
    root = make_monorepo(tmp_path)
    client, _app, _store = await make_client(tmp_path)
    async with client:
        r = await client.post(
            "/repos/inspect", json={"path": str(root), "mono_repo": True}
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mono_repo"] is True
    assert body["sub_repo_path"] != ""
    assert body["path"] == str((root / "backend").resolve())


@pytest.mark.asyncio
async def test_inspect_mono_repo_no_subrepo(tmp_path):
    root = make_monorepo(tmp_path)
    # remove backend so root has no uv-managed sub-repo
    shutil.rmtree(root / "backend")
    _git(root, "rm", "-r", "backend", check=False)
    _git(root, "commit", "-m", "drop backend", check=False)
    client, _app, _store = await make_client(tmp_path)
    async with client:
        r = await client.post(
            "/repos/inspect", json={"path": str(root), "mono_repo": True}
        )
    assert r.status_code == 400, r.text
    assert "no uv-managed python sub-repo" in r.json()["detail"]


@pytest.mark.asyncio
async def test_stored_rec_has_mono_repo_and_sub_repo_path(tmp_path):
    root = make_monorepo(tmp_path)
    client, app, _store = await make_client(tmp_path)
    async with client:
        r = await client.post(
            "/repos/inspect", json={"path": str(root), "mono_repo": True}
        )
    assert r.status_code == 200
    repo_id = r.json()["id"]
    rec = app.state.repos[repo_id]
    assert rec["mono_repo"] is True
    assert rec["sub_repo_path"] == str((root / "backend").resolve())
    assert rec["path"] == str((root / "backend").resolve())
