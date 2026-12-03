"""Async SQLite run store: runs, events, checkpoints, approvals, repo locks."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.contracts import Direction, RunStatus
from app.db.models import (
    ApprovalRow,
    Base,
    CheckpointRow,
    EventRow,
    RepoLockRow,
    RunRow,
)
from app.db.records import Approval, RunEvent, RunRecord

TERMINAL_STATUSES = frozenset(RunStatus)


class RunNotFoundError(KeyError):
    """Raised by read/update methods when a run id does not exist."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical(repo_path: str | Path) -> str:
    return str(Path(repo_path).expanduser().resolve())


def _normalize_url(database_url: str | Path | None, settings: Settings) -> str:
    raw = settings.database_url if database_url is None else str(database_url)
    if raw in {"", ":memory:"}:
        return "sqlite+aiosqlite:///:memory:"
    if "://" not in raw:
        return f"sqlite+aiosqlite:///{Path(raw).resolve()}"
    if raw.startswith("sqlite:///") and not raw.startswith("sqlite+aiosqlite:///"):
        return raw.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    if not raw.startswith("sqlite+aiosqlite:///"):
        raise ValueError(f"RunStore supports SQLite/aiosqlite only, got {raw!r}")
    return raw


def _make_engine(url: str) -> AsyncEngine:
    if ":memory:" in url:
        # One shared in-memory database across sessions for test runs.
        return create_async_engine(
            url,
            poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
    return create_async_engine(url)


def _direction_value(direction: Direction | str) -> str:
    return Direction(direction).value


def _run_record(row: RunRow) -> RunRecord:
    return RunRecord.model_validate(
        {
            "run_id": row.run_id,
            "repo_path": row.repo_path,
            "dep": row.dep,
            "from_version": row.from_version,
            "to_version": row.to_version,
            "direction": row.direction,
            "status": row.status,
            "error": row.error,
            "original_tests_hash": row.original_tests_hash,
            "meta": json.loads(row.meta_json or "{}"),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
    )


async def _require_run(session: AsyncSession, run_id: str) -> RunRow:
    row = await session.scalar(select(RunRow).where(RunRow.run_id == run_id))
    if row is None:
        raise RunNotFoundError(run_id)
    return row


class RunStore:
    """Durable local state for one service instance.

    All methods are async. Construction is cheap; call :meth:`init` (or use the
    async context manager) before use. Individual methods also initialise
    lazily, so downstream tasks cannot forget and silently lose state.
    """

    def __init__(
        self,
        database_url: str | Path | None = None,
        *,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings if settings is not None else Settings()
        self.database_url = _normalize_url(database_url, self._settings)
        self._engine = _make_engine(self.database_url)
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)
        self._init_lock = asyncio.Lock()
        self._op_lock = asyncio.Lock()  # serialize writes on shared in-memory conn
        self._initialized = False

    async def __aenter__(self) -> Self:
        await self.init()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.dispose()

    async def init(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            async with self._engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            self._initialized = True

    async def dispose(self) -> None:
        await self._engine.dispose()
        self._initialized = False

    async def create_run(
        self,
        repo_path: str | Path,
        dep: str,
        from_version: str,
        to_version: str,
        direction: Direction | str,
        **meta: Any,
    ) -> RunRecord:
        await self.init()
        extra = dict(meta)
        run_id = str(extra.pop("run_id", uuid.uuid4().hex))
        original_tests_hash = str(extra.pop("original_tests_hash", ""))
        now = _now()
        row = RunRow(
            run_id=run_id,
            repo_path=_canonical(repo_path),
            dep=str(dep),
            from_version=str(from_version),
            to_version=str(to_version),
            direction=_direction_value(direction),
            status=None,
            error=None,
            original_tests_hash=original_tests_hash,
            meta_json=json.dumps(extra, sort_keys=True),
            created_at=now,
            updated_at=now,
        )
        async with self._sessions() as session:
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError(f"run_id {run_id!r} already exists") from exc
            return _run_record(row)

    async def get(self, run_id: str) -> RunRecord:
        await self.init()
        async with self._sessions() as session:
            return _run_record(await _require_run(session, run_id))

    async def update_status(
        self,
        run_id: str,
        status: RunStatus | None,
        error: str | None = None,
        *,
        release_lock: bool = True,
    ) -> RunRecord:
        """Set a terminal status (or ``None`` for in-flight); record ``error``.

        Terminal statuses release the per-repo lock by default so a completed
        run never blocks the next one. Pass ``release_lock=False`` to keep it.
        """
        await self.init()
        status_value = None if status is None else RunStatus(status).value
        async with self._sessions() as session:
            row = await _require_run(session, run_id)
            row.status = status_value
            row.error = error
            row.updated_at = _now()
            await session.commit()
            record = _run_record(row)
        if release_lock and status_value in TERMINAL_STATUSES:
            await self.release_repo_lock(record.repo_path, run_id)
        return record

    async def append_event(self, run_id: str, kind: str, payload: Any) -> RunEvent:
        await self.init()
        # Task 22: no secrets persisted; scrub event payloads
        from app.llm.scrub import scrub as _scrub

        payload_json = json.dumps(_scrub(payload))
        async with self._op_lock, self._sessions() as session:
            await _require_run(session, run_id)
            row = EventRow(
                run_id=run_id,
                kind=str(kind),
                payload_json=payload_json,
                created_at=_now(),
            )
            session.add(row)
            await session.commit()
            return self._event(row)

    async def list_events(
        self, run_id: str, since: int | None = None
    ) -> list[RunEvent]:
        """Events in insertion order; ``since`` is an exclusive event-id cursor."""
        await self.init()
        statement = select(EventRow).where(EventRow.run_id == run_id)
        if since is not None:
            statement = statement.where(EventRow.id > since)
        statement = statement.order_by(EventRow.id.asc())
        async with self._op_lock, self._sessions() as session:
            rows = (await session.scalars(statement)).all()
            return [self._event(row) for row in rows]

    @staticmethod
    def _event(row: EventRow) -> RunEvent:
        return RunEvent.model_validate(
            {
                "id": row.id,
                "run_id": row.run_id,
                "kind": row.kind,
                "payload": json.loads(row.payload_json),
                "created_at": row.created_at,
            }
        )

    async def save_checkpoint(self, run_id: str, key: str, value: Any) -> None:
        """Upsert a JSON-serialisable checkpoint (LangGraph state, resume)."""
        await self.init()
        value_json = json.dumps(value)
        async with self._op_lock, self._sessions() as session:
            await _require_run(session, run_id)
            row = await session.scalar(
                select(CheckpointRow).where(
                    CheckpointRow.run_id == run_id, CheckpointRow.key == key
                )
            )
            if row is None:
                session.add(
                    CheckpointRow(run_id=run_id, key=key, value_json=value_json)
                )
            else:
                row.value_json = value_json
            await session.commit()

    async def load_checkpoint(self, run_id: str, key: str) -> Any:
        """Return a checkpoint value; raise ``KeyError`` when absent."""
        await self.init()
        async with self._sessions() as session:
            value_json = await session.scalar(
                select(CheckpointRow.value_json).where(
                    CheckpointRow.run_id == run_id, CheckpointRow.key == key
                )
            )
        if value_json is None:
            raise KeyError(f"checkpoint {key!r} for run {run_id!r}")
        return json.loads(value_json)

    async def list_checkpoints(self, run_id: str) -> dict[str, Any]:
        await self.init()
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    select(CheckpointRow.key, CheckpointRow.value_json).where(
                        CheckpointRow.run_id == run_id
                    )
                )
            ).all()
        return {key: json.loads(value_json) for key, value_json in rows}

    async def record_approval(
        self, run_id: str, approval: dict[str, Any] | Approval | BaseModel
    ) -> Approval:
        """Persist a gate decision verbatim; no timeout is ever applied."""
        await self.init()
        if isinstance(approval, BaseModel):
            data: dict[str, Any] = approval.model_dump(mode="json")
        else:
            data = dict(approval)
        data["run_id"] = run_id
        data.pop("id", None)
        if not data.get("timestamp"):
            data["timestamp"] = _now()
        validated = Approval.model_validate(data)
        async with self._op_lock, self._sessions() as session:
            await _require_run(session, run_id)
            row = ApprovalRow(
                run_id=run_id,
                gate=validated.gate,
                decision=validated.decision,
                user=validated.user,
                timestamp=validated.timestamp,
                notes=validated.notes,
                data_json=validated.model_dump_json(),
            )
            session.add(row)
            await session.flush()
            validated.id = row.id
            row.data_json = validated.model_dump_json()
            await session.commit()
        return validated

    async def list_approvals(self, run_id: str) -> list[Approval]:
        await self.init()
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(ApprovalRow)
                    .where(ApprovalRow.run_id == run_id)
                    .order_by(ApprovalRow.id.asc())
                )
            ).all()
            return [Approval.model_validate(json.loads(row.data_json)) for row in rows]

    async def list_runs(
        self,
        *,
        repo_path: str | Path | None = None,
        status: RunStatus | None = None,
        dep: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[RunRecord]:
        """Runs newest first, optionally filtered by repo, status and dep."""
        await self.init()
        statement = select(RunRow)
        if repo_path is not None:
            statement = statement.where(RunRow.repo_path == _canonical(repo_path))
        if status is not None:
            statement = statement.where(RunRow.status == RunStatus(status).value)
        if dep is not None:
            statement = statement.where(RunRow.dep == dep)
        statement = statement.order_by(RunRow.id.desc())
        if limit is not None:
            statement = statement.limit(limit).offset(offset)
        elif offset:
            statement = statement.offset(offset)
        async with self._sessions() as session:
            rows = (await session.scalars(statement)).all()
            return [_run_record(row) for row in rows]

    async def set_active_repo(self, repo_path: str | Path, run_id: str) -> bool:
        """Alias for :meth:`try_acquire_repo_lock` (one active run per repo)."""
        return await self.try_acquire_repo_lock(repo_path, run_id)

    async def try_acquire_repo_lock(self, repo_path: str | Path, run_id: str) -> bool:
        """Atomically claim the canonical repo for ``run_id``.

        Re-claiming by the same run is idempotent; a different run loses.
        """
        await self.init()
        canonical = _canonical(repo_path)
        async with self._sessions() as session:
            try:
                session.add(
                    RepoLockRow(repo_path=canonical, run_id=run_id, acquired_at=_now())
                )
                await session.commit()
                return True
            except IntegrityError:
                await session.rollback()
                existing = await session.get(RepoLockRow, canonical)
                return existing is not None and existing.run_id == run_id

    async def release_repo_lock(self, repo_path: str | Path, run_id: str) -> bool:
        """Release only if this run holds the lock; return whether it did."""
        await self.init()
        canonical = _canonical(repo_path)
        async with self._sessions() as session:
            lock = await session.get(RepoLockRow, canonical)
            if lock is None or lock.run_id != run_id:
                return False
            await session.delete(lock)
            await session.commit()
            return True

    async def get_active_run(self, repo_path: str | Path) -> RunRecord | None:
        """The active run for a repo, or ``None`` when no lock is held."""
        await self.init()
        canonical = _canonical(repo_path)
        async with self._sessions() as session:
            lock = await session.get(RepoLockRow, canonical)
            if lock is None:
                return None
            row = await session.scalar(
                select(RunRow).where(RunRow.run_id == lock.run_id)
            )
            return None if row is None else _run_record(row)
