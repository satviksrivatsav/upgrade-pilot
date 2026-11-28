"""RunStore: durable runs, events, checkpoints, approvals and per-repo locks."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.config import Settings
from app.contracts import Direction, RunStatus
from app.db import Approval, RunNotFoundError, RunRecord, RunStore


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[RunStore]:
    (tmp_path / "state").mkdir()
    async with RunStore(database_url=tmp_path / "state" / "runs.db") as run_store:
        yield run_store


async def _new_run(
    store: RunStore,
    *,
    repo_path: str = "/tmp/repo",
    dep: str = "alice",
) -> RunRecord:
    return await store.create_run(
        repo_path=repo_path,
        dep=dep,
        from_version="1.0.0",
        to_version="2.0.0",
        direction=Direction.UPGRADE,
    )


async def test_create_update_and_reload_run(
    store: RunStore, tmp_path: Path
) -> None:
    created = await store.create_run(
        repo_path=str(tmp_path / "repo"),
        dep="alice",
        from_version="1.0.0",
        to_version="2.0.0",
        direction=Direction.UPGRADE,
        original_tests_hash="sha256:abc",
        note="manual start",
    )
    assert created.run_id
    assert created.repo_path == str((tmp_path / "repo").resolve())
    assert created.status is None
    assert created.direction == Direction.UPGRADE
    assert created.original_tests_hash == "sha256:abc"
    assert created.meta["note"] == "manual start"
    assert created.created_at

    updated = await store.update_status(
        created.run_id, RunStatus.SUCCESS_WITH_WARNINGS
    )
    assert updated.run_id == created.run_id
    assert updated.status is RunStatus.SUCCESS_WITH_WARNINGS
    assert updated.updated_at >= created.updated_at

    async with RunStore(database_url=store.database_url) as reopened:
        reloaded = await reopened.get(created.run_id)
    assert reloaded.status == RunStatus.SUCCESS_WITH_WARNINGS
    assert reloaded.original_tests_hash == "sha256:abc"
    assert reloaded.dep == "alice"
    assert reloaded.meta == {"note": "manual start"}


async def test_checkpoint_round_trip(store: RunStore) -> None:
    run = await _new_run(store)
    value = {
        "node": "gate1",
        "attempts": 2,
        "ok": True,
        "missing": None,
        "items": [1, "two", {"deep": 3}],
    }
    await store.save_checkpoint(run.run_id, "graph", value)
    assert await store.load_checkpoint(run.run_id, "graph") == value

    await store.save_checkpoint(run.run_id, "graph", {"node": "gate2"})
    assert await store.load_checkpoint(run.run_id, "graph") == {"node": "gate2"}
    assert await store.list_checkpoints(run.run_id) == {"graph": {"node": "gate2"}}

    with pytest.raises(KeyError):
        await store.load_checkpoint(run.run_id, "absent")


async def test_events_are_ordered_and_cursor_filtered(store: RunStore) -> None:
    run = await _new_run(store)
    first = await store.append_event(run.run_id, "run.started", {"step": 1})
    second = await store.append_event(
        run.run_id, "gate.requested", {"gate": "pre_migration"}
    )
    third = await store.append_event(
        run.run_id, "run.finished", {"status": "success"}
    )
    assert first.id < second.id < third.id
    assert first.payload == {"step": 1}
    assert [e.kind for e in await store.list_events(run.run_id)] == [
        "run.started",
        "gate.requested",
        "run.finished",
    ]
    assert [
        e.id for e in await store.list_events(run.run_id, since=first.id)
    ] == [second.id, third.id]
    assert await store.list_events(run.run_id, since=third.id) == []

    async with RunStore(database_url=store.database_url) as reopened:
        persisted = await reopened.list_events(run.run_id)
    assert [e.kind for e in persisted] == [
        "run.started",
        "gate.requested",
        "run.finished",
    ]


async def test_approval_is_recorded_and_persisted_without_timeout(
    store: RunStore,
) -> None:
    run = await _new_run(store)
    approval = await store.record_approval(
        run.run_id,
        {
            "gate": "pre_migration",
            "decision": "approved",
            "user": "local",
            "timestamp": "2026-11-27T00:00:00Z",
            "notes": "looks good",
        },
    )
    assert approval.gate == "pre_migration"
    assert approval.decision == "approved"
    assert approval.user == "local"
    assert approval.timestamp == "2026-11-27T00:00:00Z"
    assert approval.notes == "looks good"
    assert not hasattr(approval, "timeout")
    assert not hasattr(approval, "expires_at")
    assert isinstance(approval, Approval)

    async with RunStore(database_url=store.database_url) as reopened:
        approvals = await reopened.list_approvals(run.run_id)
    assert len(approvals) == 1
    assert approvals[0].decision == "approved"
    assert approvals[0].notes == "looks good"


async def test_repo_lock_is_atomic_canonical_and_releasable(
    store: RunStore, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    canonical = str(repo.resolve())
    weird_spelling = str(tmp_path / "other" / ".." / "repo")
    run1 = await _new_run(store, repo_path=str(repo))
    run2 = await _new_run(store, repo_path=str(repo))

    assert await store.try_acquire_repo_lock(weird_spelling, run1.run_id) is True
    assert await store.try_acquire_repo_lock(canonical, run2.run_id) is False
    active = await store.get_active_run(weird_spelling)
    assert active is not None
    assert active.run_id == run1.run_id

    assert await store.release_repo_lock(canonical, run2.run_id) is False
    assert await store.release_repo_lock(weird_spelling, run1.run_id) is True
    assert await store.get_active_run(canonical) is None

    assert await store.set_active_repo(canonical, run2.run_id) is True
    assert await store.try_acquire_repo_lock(canonical, run2.run_id) is True
    assert await store.try_acquire_repo_lock(canonical, run2.run_id) is True


async def test_terminal_status_releases_repo_lock(
    store: RunStore, tmp_path: Path
) -> None:
    repo = str(tmp_path / "repo")
    run = await _new_run(store, repo_path=repo)
    await store.try_acquire_repo_lock(repo, run.run_id)
    assert await store.get_active_run(repo) is not None
    await store.update_status(run.run_id, RunStatus.SUCCESS)
    assert await store.get_active_run(repo) is None


async def test_list_runs_filters_and_error_is_recorded(
    store: RunStore, tmp_path: Path
) -> None:
    a = await _new_run(store, repo_path=str(tmp_path / "a"), dep="alpha")
    b = await _new_run(store, repo_path=str(tmp_path / "b"), dep="beta")
    await store.update_status(b.run_id, RunStatus.ERROR, error="boom")

    assert {r.run_id for r in await store.list_runs()} == {a.run_id, b.run_id}
    assert [r.run_id for r in await store.list_runs(dep="beta")] == [b.run_id]
    assert [r.run_id for r in await store.list_runs(status=RunStatus.ERROR)] == [
        b.run_id
    ]
    assert [r.run_id for r in await store.list_runs(repo_path=str(tmp_path / "a"))] == [
        a.run_id
    ]
    assert len(await store.list_runs(limit=1)) == 1
    assert (await store.get(b.run_id)).error == "boom"


async def test_invalid_status_and_missing_run_raise(store: RunStore) -> None:
    run = await _new_run(store)
    with pytest.raises(ValueError):
        await store.update_status(run.run_id, "running")  # type: ignore[arg-type]
    with pytest.raises(RunNotFoundError):
        await store.get("does-not-exist")


def test_store_uses_settings_database_url(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'from-settings.db'}"
    settings = Settings(database_url=url)
    store = RunStore(settings=settings)
    assert store.database_url == settings.database_url
    assert RunStore(tmp_path / "bare.db").database_url.startswith(
        "sqlite+aiosqlite:///"
    )
