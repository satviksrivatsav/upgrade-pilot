"""Task 20 support: conditional check discovery for frontend toggles."""

from __future__ import annotations

import httpx
import pytest
from test_api import make_repo

from app.api import create_api_app
from app.db import RunStore


@pytest.mark.asyncio
async def test_repo_checks_endpoint_returns_discovered_kinds(tmp_path) -> None:
    repo = make_repo(tmp_path)
    # detected pytest + ruff/format (committed; inspect requires clean main)
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (repo / "ruff.toml").write_text("line-length = 100\n", encoding="utf-8")
    from test_api import _git

    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "cfg")
    app = create_api_app(store=RunStore("sqlite+aiosqlite:///:memory:"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        r = await c.post("/repos/inspect", json={"path": str(repo)})
        assert r.status_code == 200, r.text
        repo_id = r.json()["id"]
        resp = await c.get(f"/repos/{repo_id}/checks")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        kinds = body["available_checks"]
        assert "pytest" in kinds
        assert kinds == sorted(set(kinds))
        assert body["repo_id"] == repo_id


@pytest.mark.asyncio
async def test_repo_checks_unknown_repo_404(tmp_path) -> None:
    app = create_api_app(store=RunStore("sqlite+aiosqlite:///:memory:"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        resp = await c.get("/repos/nope/checks")
        assert resp.status_code == 404
