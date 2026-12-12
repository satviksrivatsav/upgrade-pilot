"""create_api_app: FastAPI app.api (Task 19). Background graph driver + SSE."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import logfire
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.api.schemas import (
    ApprovalRequest,
    CancelRequest,
    CurrentVersionResponse,
    LibrariesResponse,
    PreExistingRequest,
    RepoInfoResponse,
    RepoInspectRequest,
    RetryRequest,
    RunCreateRequest,
    VersionsResponse,
)
from app.config import Settings
from app.contracts import CheckToggles, Direction, RunStatus
from app.db import RunStore
from app.gates import (
    GATE1,
    GATE2,
    PRE_EXISTING_GATE,
    Approval,
    normalize_decision,
    normalize_pre_existing,
)
from app.observability.api import _safe_log, log_event, observe_endpoint

DEFAULT_RETRY_BUDGET = 2
DEFAULT_EVIDENCE_LOOP_BUDGET = 2
_UNSET = object()
TERMINAL = frozenset(s.value for s in RunStatus)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def create_api_app(
    *,
    store: RunStore | None = None,
    settings: Settings | None = None,
    artifacts_root: str | Path | None = None,
    graph_factory: Callable[..., Any] | None = None,
    checkpointer: Any | None = None,
) -> FastAPI:
    """Build the FastAPI app. ``store``/``graph_factory`` injectable for tests."""
    settings = settings or Settings()
    store = store or RunStore(settings.database_url, settings=settings)
    artifacts_root = Path(
        artifacts_root if artifacts_root is not None else settings.artifacts_root
    )
    app = FastAPI(title="UpgradePilot API", version="1.0.0")
    app.state.settings = settings
    app.state.store = store
    app.state.artifacts_root = artifacts_root
    # Task 22: redact secrets in logs + scrubbed tracebacks + sensitive headers
    from app.llm.middleware import add_redaction_middleware

    add_redaction_middleware(app)
    app.state.graph_factory = graph_factory
    app.state.checkpointer = checkpointer if checkpointer is not None else MemorySaver()
    app.state.repos = {}  # repo_id -> info
    app.state.tasks = {}  # run_id -> asyncio.Task
    app.state.interrupts = {}  # run_id -> current interrupt payload
    app.state.retry_budget = {}  # run_id -> int
    app.state.event_bus = {}  # run_id -> list[asyncio.Queue]
    app.state.resume_locks = {}  # run_id -> asyncio.Lock (I2: one resume at a time)

    @app.on_event("startup")
    async def _startup() -> None:
        await store.init()

    # =========================================================================
    # repos
    # =========================================================================
    @app.post("/repos/inspect", response_model=RepoInfoResponse)
    @observe_endpoint("POST /repos/inspect")
    async def repos_inspect(req: RepoInspectRequest) -> RepoInfoResponse:
        from app.versions import inspect_repo, list_libraries

        try:
            info = inspect_repo(req.path, mono_repo=req.mono_repo)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        repo_id = uuid.uuid4().hex
        path = str(info.path.resolve())
        try:
            libraries = list_libraries(info.path)
        except Exception:  # noqa: BLE001
            libraries = []
        rec = {
            "id": repo_id,
            "path": path,
            "main_branch": info.main_branch,
            "head": info.head,
            "current_branch": info.current_branch,
            "branches": list(info.branches),
            "libraries": libraries,
            # Task 22 / spec §15: when mono_repo, `path` is the discovered
            # sub-repo; record the flag + resolved sub-repo path so downstream
            # endpoints (/runs, current-version) target the sub-repo while git
            # ops stay at the root.
            "mono_repo": req.mono_repo,
            "sub_repo_path": path if req.mono_repo else "",
        }
        app.state.repos[repo_id] = rec
        return RepoInfoResponse(**rec)

    @app.get("/repos/{repo_id}/checks")
    @observe_endpoint("GET /repos/{repo_id}/checks")
    async def repos_checks(repo_id: str) -> dict[str, object]:
        rec = _repo(app, repo_id)
        from app.checks import discover_checks

        try:
            present = discover_checks(rec["path"])
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        kinds = sorted({k.value for k in present})
        return {"repo_id": repo_id, "available_checks": kinds}

    @app.get("/repos/{repo_id}/libraries", response_model=LibrariesResponse)
    @observe_endpoint("GET /repos/{repo_id}/libraries")
    async def repos_libraries(repo_id: str) -> LibrariesResponse:
        rec = _repo(app, repo_id)
        from app.versions import list_libraries

        try:
            libraries = list_libraries(rec["path"])
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return LibrariesResponse(repo_id=repo_id, libraries=libraries)

    @app.get("/libraries/{dep}/versions", response_model=VersionsResponse)
    @observe_endpoint("GET /libraries/{dep}/versions")
    async def library_versions(dep: str) -> VersionsResponse:
        from app.versions import available_versions

        try:
            av = available_versions(dep)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return VersionsResponse(
            dep=dep,
            versions=list(av),
            cached=getattr(av, "cached", False),
            index=getattr(av, "index", ""),
        )

    @app.get("/libraries/{dep}/current", response_model=CurrentVersionResponse)
    @observe_endpoint("GET /libraries/{dep}/current")
    async def library_current(
        dep: str, repo_id: str | None = None, repo_path: str | None = None
    ) -> CurrentVersionResponse:
        from app.versions import current_version

        path: str
        if repo_id:
            path = _repo(app, repo_id)["path"]
            rid = repo_id
        elif repo_path:
            path = repo_path
            rid = repo_path
        else:
            raise HTTPException(status_code=422, detail="repo_id or repo_path required")
        try:
            cur = current_version(path, dep)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return CurrentVersionResponse(dep=dep, repo_id=rid, current=cur)

    # =========================================================================
    # runs
    # =========================================================================
    @app.post("/runs")
    @observe_endpoint("POST /runs")
    async def create_run(req: RunCreateRequest, request: Request) -> dict[str, Any]:
        from app.versions import check_already_at_target, current_version, direction

        # repo resolution
        if req.repo_id:
            repo_path = _repo(app, req.repo_id)["path"]
        elif req.repo_path:
            repo_path = req.repo_path
        else:
            raise HTTPException(status_code=422, detail="repo_id or repo_path required")

        if not req.confirm_direction:
            raise HTTPException(
                status_code=422, detail="confirm_direction required (confirm modal)"
            )

        dep = req.dep
        if req.from_version:
            from_version = req.from_version
        else:
            try:
                from_version = current_version(repo_path, dep)
            except Exception as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"cannot resolve current version for {dep}: {exc}",
                ) from exc
        to_version = req.to_version
        if not to_version or not str(to_version).strip():
            raise HTTPException(status_code=422, detail="to_version required")

        try:
            computed = direction(from_version, to_version)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        # confirmation modal payload (SelectionConfirmation)
        conf = req.confirmation
        if conf is not None:
            if conf.dep != dep or conf.to_version != to_version:
                raise HTTPException(
                    status_code=422, detail="confirmation does not match run"
                )
            if conf.direction != computed:
                raise HTTPException(
                    status_code=422,
                    detail=f"confirmation direction {conf.direction} != {computed}",
                )
        chosen = req.direction or computed
        if chosen != computed:
            raise HTTPException(
                status_code=422,
                detail=f"direction {chosen} != computed {computed}; confirm correctly",
            )
        if computed == Direction.SAME or check_already_at_target(
            repo_path, dep, to_version
        ):
            raise HTTPException(
                status_code=422, detail="already at target; direction=same"
            )

        run_id = uuid.uuid4().hex
        toggles = req.toggles or CheckToggles()
        # merge explicit add_tests/c_strict
        updates: dict[str, Any] = {}
        if req.add_tests is not None:
            updates["add_tests"] = req.add_tests
        if req.c_strict is not None:
            updates["c_strict"] = req.c_strict
        if updates:
            toggles = toggles.model_copy(update=updates)
        # merge service defaults
        if req.add_tests is None and not toggles.add_tests:
            toggles = toggles.model_copy(
                update={"add_tests": settings.add_tests or toggles.add_tests}
            )
        if req.c_strict is None and not toggles.c_strict:
            toggles = toggles.model_copy(
                update={"c_strict": settings.c_strict or toggles.c_strict}
            )

        retry_budget = (
            req.retry_budget if req.retry_budget is not None else settings.retry_budget
        )
        if retry_budget < 0:
            raise HTTPException(status_code=422, detail="retry_budget must be >= 0")
        evidence_loop_budget = (
            req.evidence_loop_budget
            if req.evidence_loop_budget is not None
            else settings.evidence_loop_budget
        )

        # one active run per repo
        if not await store.try_acquire_repo_lock(repo_path, run_id):
            log_event(
                "run.lock.rejected", repo_path=repo_path, run_id=run_id, kind="lock"
            )
            raise HTTPException(
                status_code=409, detail="one active run per repo already running"
            )
        log_event("run.lock.acquired", repo_path=repo_path, run_id=run_id, kind="lock")

        # base branch: explicit selection wins; default to inspected/current branch
        repo_rec = app.state.repos.get(req.repo_id) if req.repo_id else None
        known_branches = list((repo_rec or {}).get("branches") or [])
        base_branch = (req.base_branch or "").strip() or str(
            (repo_rec or {}).get("current_branch")
            or (repo_rec or {}).get("main_branch")
            or ""
        )
        if not base_branch:
            # repo_path-only callers: resolve default from the repo (no silent fallback)
            try:
                from app.versions import inspect_repo as _inspect_repo

                info = _inspect_repo(repo_path)
                known_branches = known_branches or list(info.branches)
                base_branch = info.current_branch or info.main_branch
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail=f"base_branch required: {exc}"
                ) from exc
        if known_branches and base_branch not in known_branches:
            raise HTTPException(
                status_code=422,
                detail=f"base_branch {base_branch!r} is not a known local branch",
            )
        if not base_branch:
            raise HTTPException(status_code=422, detail="base_branch is required")

        record = await store.create_run(
            repo_path,
            dep,
            from_version,
            to_version,
            computed,
            run_id=run_id,
            retry_budget=retry_budget,
            evidence_loop_budget=evidence_loop_budget,
            toggles=toggles.model_dump(mode="json"),
            confirm_direction=True,
            direction_confirmed=chosen.value,
        )
        app.state.retry_budget[run_id] = retry_budget

        await store.append_event(
            run_id,
            "run.created",
            {
                "repo_path": repo_path,
                "dep": dep,
                "from_version": from_version,
                "to_version": to_version,
                "direction": computed.value,
                "toggles": toggles.model_dump(mode="json"),
                "base_branch": base_branch,
            },
        )
        log_event(
            "run.created",
            run_id=run_id,
            repo_path=repo_path,
            dep=dep,
            from_version=from_version,
            to_version=to_version,
            direction=computed.value,
            base_branch=base_branch,
            kind="run",
        )

        initial = {
            "run_id": run_id,
            "repo_path": repo_path,
            "dep": dep,
            "from_version": from_version,
            "to_version": to_version,
            "direction": computed,
            "toggles": toggles.model_dump(mode="json"),
            "worktree_base": base_branch,
        }
        task = asyncio.create_task(
            _drive(
                app,
                run_id,
                initial=initial,
                retry_budget=retry_budget,
                evidence_loop_budget=evidence_loop_budget,
                toggles=toggles,
            )
        )
        app.state.tasks[run_id] = task

        return _run_json(record.model_dump(mode="json"))

    @app.get("/runs")
    @observe_endpoint("GET /runs")
    async def list_runs(
        repo_path: str | None = None, status: str | None = None, dep: str | None = None
    ) -> dict[str, Any]:
        runs = await store.list_runs(
            repo_path=repo_path,
            status=RunStatus(status) if status else None,
            dep=dep,
        )
        return {"runs": [_run_json(r.model_dump(mode="json")) for r in runs]}

    @app.get("/runs/{run_id}")
    @observe_endpoint("GET /runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        rec = await _get(store, run_id)
        return _run_json(rec.model_dump(mode="json"))

    @app.get("/runs/{run_id}/events")
    @observe_endpoint("GET /runs/{run_id}/events")
    async def run_events(
        run_id: str, since: int | None = None, follow: bool = False
    ) -> StreamingResponse:
        await _get(store, run_id)

        async def stream() -> AsyncIterator[str]:
            log_event("sse.open", run_id=run_id, kind="sse", since=since, follow=follow)
            try:
                cursor = since or 0
                # replay persisted
                replayed = await store.list_events(run_id, since=cursor)
                log_event("sse.replay", run_id=run_id, kind="sse", count=len(replayed))
                for ev in replayed:
                    cursor = ev.id
                    yield _sse(ev.kind, ev.model_dump(mode="json"))
                if not follow:
                    return
                # live until terminal
                log_event("sse.live", run_id=run_id, kind="sse")
                while True:
                    rec = await store.get(run_id)
                    events = await store.list_events(run_id, since=cursor)
                    for ev in events:
                        cursor = ev.id
                        yield _sse(ev.kind, ev.model_dump(mode="json"))
                    if rec.status is not None and rec.status.value in TERMINAL:
                        # drain any final events
                        for ev in await store.list_events(run_id, since=cursor):
                            cursor = ev.id
                            yield _sse(ev.kind, ev.model_dump(mode="json"))
                        return
                    await asyncio.sleep(0.02)
            finally:
                # cancellation not swallowed; close event always emitted
                log_event("sse.close", run_id=run_id, kind="sse")

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/runs/{run_id}/approvals")
    @observe_endpoint("POST /runs/{run_id}/approvals")
    async def post_approval(run_id: str, req: ApprovalRequest) -> dict[str, Any]:
        await _get(store, run_id)
        gate = req.gate.strip()
        if gate not in {GATE1, GATE2}:
            raise HTTPException(
                status_code=422, detail=f"gate {gate!r}; two gates only (gate1,gate2)"
            )
        lock = app.state.resume_locks.setdefault(run_id, asyncio.Lock())
        async with lock:
            # C1: must match the currently-pending interrupt; no wrong-gate /
            # cross-endpoint advance; pre-existing is NOT resumable here.
            pending = app.state.interrupts.get(run_id)
            pending_gate = pending.get("gate") if isinstance(pending, dict) else None
            if pending_gate is None:
                raise HTTPException(
                    status_code=409, detail="no pending gate to approve"
                )
            if pending_gate == PRE_EXISTING_GATE:
                raise HTTPException(
                    status_code=422,
                    detail="pre-existing modal requires /runs/{id}/pre-existing",
                )
            if gate != pending_gate:
                raise HTTPException(
                    status_code=422,
                    detail=f"gate {gate!r} != pending {pending_gate!r}",
                )
            decision = normalize_decision(req.decision, kind=gate)
            from app.gates import approve as _approve
            from app.gates import reject as _reject

            # I1: persisted Approval.user/notes; return persisted record.
            if decision == "approve":
                approval = await _approve(
                    run_id,
                    gate,
                    store=store,
                    user=req.user or "local",
                    notes=req.notes or "",
                )
            else:
                approval = await _reject(
                    run_id,
                    gate,
                    store=store,
                    user=req.user or "local",
                    notes=req.notes or "",
                )
            log_event(
                "approval.persisted",
                run_id=run_id,
                gate=gate,
                decision=decision,
                kind="approval",
            )
            # consume the pending interrupt once (I2: no duplicate resume)
            app.state.interrupts.pop(run_id, None)
            await store.append_event(
                run_id,
                "gate.resumed",
                {
                    "gate": gate,
                    "decision": decision,
                    "user": approval.user,
                    "notes": approval.notes,
                },
            )
            log_event(
                "gate.resumed", run_id=run_id, gate=gate, decision=decision, kind="gate"
            )
            resume = {
                "decision": decision,
                "user": approval.user,
                "notes": approval.notes,
            }
            task = asyncio.create_task(_drive(app, run_id, resume=resume, gate=gate))
            app.state.tasks[run_id] = task
            return {
                "run_id": run_id,
                "gate": gate,
                "decision": decision,
                "approval": approval.model_dump(mode="json"),
            }

    @app.post("/runs/{run_id}/pre-existing")
    @observe_endpoint("POST /runs/{run_id}/pre-existing")
    async def post_pre_existing(run_id: str, req: PreExistingRequest) -> dict[str, Any]:
        await _get(store, run_id)
        lock = app.state.resume_locks.setdefault(run_id, asyncio.Lock())
        async with lock:
            pending = app.state.interrupts.get(run_id)
            pending_gate = pending.get("gate") if isinstance(pending, dict) else None
            if pending_gate is None:
                raise HTTPException(status_code=409, detail="no pending pre-existing")
            if pending_gate != PRE_EXISTING_GATE:
                raise HTTPException(
                    status_code=422,
                    detail=f"no pending pre-existing modal; pending={pending_gate!r}",
                )
            # C2: pre-existing requires explicit proceed; reject approve/approved
            raw_decision = req.decision
            decision, attest = normalize_pre_existing(
                {"decision": raw_decision, "attest": req.attest}
            )
            approval = Approval(
                gate=PRE_EXISTING_GATE,
                decision=decision,
                user=req.user or "local",
                timestamp=_now(),
                notes=req.notes or "",
            )
            app.state.interrupts.pop(run_id, None)
            await store.append_event(
                run_id, "pre-existing.resumed", {"decision": decision}
            )
            log_event(
                "approval.persisted",
                run_id=run_id,
                gate=PRE_EXISTING_GATE,
                decision=decision,
                kind="approval",
            )
            log_event(
                "pre_existing.abort" if decision == "abort" else "pre_existing.proceed",
                run_id=run_id,
                gate=PRE_EXISTING_GATE,
                decision=decision,
                kind="pre_existing",
            )
            # Task 6 fix (I3): pre-existing `gate.resumed` + `pre_existing` metric
            # exactly-once; guarded `_safe`. (app.gates.record_approval not used
            # on this path.)
            from app.observability.metrics import (
                record_gate_resumed,
                record_pre_existing,
            )

            record_gate_resumed(gate=PRE_EXISTING_GATE, decision=decision, kind="gate")
            record_pre_existing(decision=decision, kind="pre_existing")
            log_event(
                "gate.resumed",
                run_id=run_id,
                gate=PRE_EXISTING_GATE,
                decision=decision,
                kind="gate",
            )
            resume = {
                "decision": decision,
                "attest": attest,
                "user": approval.user,
                "notes": approval.notes,
            }
            task = asyncio.create_task(
                _drive(app, run_id, resume=resume, gate=PRE_EXISTING_GATE)
            )
            app.state.tasks[run_id] = task
            return {
                "run_id": run_id,
                "decision": decision,
                "approval": approval.model_dump(mode="json"),
            }

    @app.post("/runs/{run_id}/cancel")
    @observe_endpoint("POST /runs/{run_id}/cancel")
    async def cancel_run(
        run_id: str, req: CancelRequest | None = None
    ) -> dict[str, Any]:
        await _get(store, run_id)
        reason = (req.reason if req else "") or "cancelled by user"
        # cancel any in-flight task
        t = app.state.tasks.pop(run_id, None)
        in_flight = t is not None and not t.done()
        if in_flight:
            t.cancel()
        app.state.interrupts.pop(run_id, None)
        # no artifacts on cancel; release lock
        log_event("run.cancel", run_id=run_id, kind="cancel", reason=reason)
        await store.update_status(
            run_id, RunStatus.CANCELLED, reason, release_lock=True
        )
        await store.append_event(run_id, "run.cancelled", {"reason": reason})
        _publish(app, run_id, "run.cancelled", {"reason": reason})
        log_event("run.cancelled", run_id=run_id, kind="cancelled", status="cancelled")
        # Task 6 fix (I5): cancel-at-gate / no in-flight `_drive`. `_ACTIVE_RUNS`
        # guard avoids double-count when `_drive` `CancelledError` also records.
        if not in_flight:
            from app.observability.metrics import record_run_cancelled

            record_run_cancelled(run_id=run_id, kind="cancelled", status="cancelled")
        return {"run_id": run_id, "status": "cancelled", "reason": reason}

    @app.post("/runs/{run_id}/retry")
    @observe_endpoint("POST /runs/{run_id}/retry")
    async def retry_run(run_id: str, req: RetryRequest | None = None) -> dict[str, Any]:
        rec = await _get(store, run_id)
        req = req or RetryRequest()
        if req.extra_budget < 0:
            raise HTTPException(status_code=422, detail="extra_budget must be >= 0")
        base = app.state.retry_budget.get(
            run_id, int(rec.meta.get("retry_budget", DEFAULT_RETRY_BUDGET))
        )
        new_budget = base + req.extra_budget
        app.state.retry_budget[run_id] = new_budget

        # cancel in-flight
        t = app.state.tasks.pop(run_id, None)
        if t is not None and not t.done():
            t.cancel()
        app.state.interrupts.pop(run_id, None)

        await store.append_event(
            run_id,
            "retry.retrigger",
            {
                "extra_budget": req.extra_budget,
                "retry_budget": new_budget,
                "user": req.user,
                "notes": req.notes,
            },
        )
        log_event(
            "retry.retrigger",
            run_id=run_id,
            kind="retry",
            status="retriggered",
        )

        # human re-trigger: release + re-acquire repo lock, re-drive
        await store.update_status(run_id, None, release_lock=True)
        await store.release_repo_lock(rec.repo_path, run_id)
        if not await store.try_acquire_repo_lock(rec.repo_path, run_id):
            raise HTTPException(status_code=409, detail="one active run per repo")
        initial = {
            "run_id": run_id,
            "repo_path": rec.repo_path,
            "dep": rec.dep,
            "from_version": rec.from_version,
            "to_version": rec.to_version,
            "direction": Direction(rec.direction),
            "toggles": rec.meta.get("toggles", {}),
        }
        toggles = CheckToggles.model_validate(rec.meta.get("toggles", {}) or {})
        task = asyncio.create_task(
            _drive(
                app,
                run_id,
                initial=initial,
                retry_budget=new_budget,
                evidence_loop_budget=int(
                    rec.meta.get("evidence_loop_budget", DEFAULT_EVIDENCE_LOOP_BUDGET)
                ),
                toggles=toggles,
            )
        )
        app.state.tasks[run_id] = task
        return {
            "run_id": run_id,
            "retriggered": True,
            "retry_budget": new_budget,
            "status": rec.status.value if rec.status else None,
        }

    @app.get("/runs/{run_id}/artifacts")
    @observe_endpoint("GET /runs/{run_id}/artifacts")
    async def run_artifacts(run_id: str) -> dict[str, Any]:
        await _get(store, run_id)
        root = app.state.artifacts_root / run_id
        items: list[dict[str, Any]] = []
        if root.exists():
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    items.append(
                        {
                            "name": str(p.relative_to(root)),
                            "path": str(p),
                            "size": p.stat().st_size,
                        }
                    )
        # also persisted checkpoint artifacts (report/evidence/patch)
        artifacts: dict[str, Any] = {}
        try:
            artifacts = await store.load_checkpoint(run_id, "report")
            if not isinstance(artifacts, dict):
                artifacts = {}
        except KeyError:
            artifacts = {}
        log_event(
            "artifacts.served",
            run_id=run_id,
            kind="artifacts",
            count=len(items),
            status=artifacts.get("status"),
        )
        return {
            "run_id": run_id,
            "artifacts_root": str(root),
            "artifacts": items,
            "report_path": artifacts.get("report_path"),
            "evidence_path": artifacts.get("evidence_path"),
            "patch_path": artifacts.get("patch_path"),
            "status": artifacts.get("status"),
        }

    @app.get("/runs/{run_id}/evidence")
    @observe_endpoint("GET /runs/{run_id}/evidence")
    async def run_evidence(run_id: str) -> dict[str, Any]:
        """Per-change evidence.json (sidecar artifact); non-silent + path-confined."""
        from app.contracts import Evidence as _Evidence

        await _get(store, run_id)
        candidate = _confined_evidence_path(app.state.artifacts_root, run_id)
        if not candidate.exists() or not candidate.is_file():
            raise HTTPException(status_code=404, detail="no evidence artifact")
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail=f"evidence.json unreadable: {exc}"
            ) from exc
        if not isinstance(raw, list):
            raise HTTPException(status_code=422, detail="evidence.json is not a list")
        try:
            evidence = [_Evidence.model_validate(item) for item in raw]
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"evidence.json invalid Evidence: {exc}"
            ) from exc
        return {
            "run_id": run_id,
            "evidence": [e.model_dump(mode="json") for e in evidence],
            "evidence_path": str(candidate),
        }

    @app.get("/runs/{run_id}/patch", response_class=PlainTextResponse)
    @observe_endpoint("GET /runs/{run_id}/patch")
    async def run_patch(run_id: str) -> PlainTextResponse:
        await _get(store, run_id)
        root = app.state.artifacts_root / run_id
        # prefer a plain .patch sidecar
        candidates: list[Path] = []
        if root.exists():
            candidates = sorted(root.rglob("*.patch")) + sorted(root.rglob("*.diff"))
            # format-patch dir
            fp = root / "format-patch"
            if fp.exists():
                candidates += sorted(fp.glob("*.patch"))
        # fall back to stored patch_path
        if not candidates:
            try:
                rep = await store.load_checkpoint(run_id, "report")
            except KeyError:
                rep = {}
            pp = (rep or {}).get("patch_path")
            if pp:
                cand = Path(pp)
                if not cand.is_absolute():
                    cand = root / pp
                if cand.exists():
                    candidates = [cand]
        if not candidates:
            raise HTTPException(status_code=404, detail="no patch artifact")
        return PlainTextResponse(
            candidates[0].read_text(encoding="utf-8"),
            media_type="text/x-diff",
        )

    # Task 3 / spec §14: configure-once + instrument FastAPI + request logging.
    # Keep `add_redaction_middleware(app)` above where it is; do NOT reorder.
    # `/health` (added by app.main.create_app) is NOT excluded.
    try:
        from app.observability import install_fastapi_instrumentation

        install_fastapi_instrumentation(app, settings)
    except Exception:  # noqa: BLE001 - instrumentation never breaks startup
        import logging

        # scrubbed message only; no raw exc_info / secrets; root RedactFilter too
        logging.getLogger("app.observability").error(
            "observability: install_fastapi_instrumentation failed; continuing"
        )

    # Task 5 / spec §14: HTTP metrics middleware (guarded `_safe`; never breaks).
    try:
        from app.observability.middleware import HttpMetricsMiddleware

        app.add_middleware(HttpMetricsMiddleware)
    except Exception:  # noqa: BLE001 - instrumentation never breaks startup
        import logging

        logging.getLogger("app.observability").error(
            "observability: add HttpMetricsMiddleware failed; continuing"
        )

    # Task 10 / spec §14: guarded additive OTel instrumentors (httpx +
    # SQLAlchemy store engine + optional pydantic/system-metrics + optional
    # native LLM clients + optional LangSmith bridge); `_safe`; no-op when
    # disabled; no double-instrumentation; never breaks startup.
    try:
        from app.observability.setup import install_instrumentors

        install_instrumentors(app, store=app.state.store, settings=settings)
    except Exception:  # noqa: BLE001 - instrumentation never breaks startup
        import logging

        logging.getLogger("app.observability").error(
            "observability: install_instrumentors failed; continuing"
        )

    # CORS: permissive — any origin, any method/header; no credentials.
    # Added last => outermost app-added middleware (OTel/logfire wraps outside
    # when instrumentation is on); short-circuits preflight OPTIONS; SSE-safe;
    # does not reorder existing redaction/observability middleware.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    return app


def _confined_evidence_path(artifacts_root: str | Path, run_id: str) -> Path:
    """Resolve ``<artifacts_root>/<run_id>/evidence.json`` confined to artifacts root.

    Fail closed: invalid run_id, escaping path, or symlinked artifact/run-dir
    rejected with 422; confinement to the artifacts root is enforced.
    """
    if not run_id or Path(run_id).name != run_id or run_id in (".", ".."):
        raise HTTPException(status_code=422, detail="invalid run_id for evidence")
    base = Path(artifacts_root).resolve()
    run_root = (base / run_id).resolve()
    if not run_root.is_relative_to(base):
        raise HTTPException(
            status_code=422, detail="evidence path escapes artifacts root"
        )
    candidate = run_root / "evidence.json"
    if candidate.is_symlink():
        raise HTTPException(status_code=422, detail="evidence.json symlink not allowed")
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise HTTPException(
            status_code=422, detail=f"evidence path error: {exc}"
        ) from exc
    if not resolved.is_relative_to(base):
        raise HTTPException(
            status_code=422, detail="evidence path escapes artifacts root"
        )
    return resolved


def _safe_exception_run(run_id: str, msg: str) -> None:
    """Guarded `logfire.exception` for `_drive`; scrubbed; never raises."""
    try:
        logfire.exception(
            "run.error", run_id=run_id, kind="error", error=msg, _exc_info=False
        )
    except Exception:  # noqa: BLE001
        # no silent swallowing: log scrubbed observability failure; never raises
        _safe_log("exception_run")
        return  # guarded; instrumentation never breaks a run


# --- background graph driver -------------------------------------------------
async def _drive(
    app: FastAPI,
    run_id: str,
    *,
    initial: dict[str, Any] | None = None,
    resume: Any = _UNSET,
    gate: str | None = None,
    retry_budget: int = DEFAULT_RETRY_BUDGET,
    evidence_loop_budget: int = DEFAULT_EVIDENCE_LOOP_BUDGET,
    toggles: CheckToggles | None = None,
) -> None:
    store: RunStore = app.state.store
    # Task 6 / spec §14: run lifecycle metrics (low-cardinality; no run_id attr;
    # in-process bookkeeping only; guarded; no behaviour change).
    from app.observability.metrics import record_run_started

    log_event("drive.start", run_id=run_id, kind="drive", gate=gate)
    # Task 9 / spec §14: `run_span(run_id)` run correlation; nested spans
    # (api -> _drive -> graph node -> llm -> provider); harvest/build spans;
    # cancellation/error paths close spans + emit; `asyncio.CancelledError`
    # re-raised. No behaviour change.
    from app.observability.tracing import run_span

    # Task 6 fix (I1): record started + build graph INSIDE try so a `_build`
    # failure records `runs.failed` + `_active_exit`; cancellation not swallowed.
    async with run_span(run_id, kind="run"):
        try:
            record_run_started(run_id=run_id, kind="run")
            graph = _build(
                app,
                run_id,
                retry_budget=retry_budget,
                evidence_loop_budget=evidence_loop_budget,
                toggles=toggles or CheckToggles(),
            )
            config = {"configurable": {"thread_id": run_id}}
            if resume is not _UNSET:
                arg: Any = Command(resume=resume)
            else:
                arg = initial or {}
            result = await graph.ainvoke(arg, config=config)
            result = result if isinstance(result, dict) else {}

            await _harvest(app, run_id, result)

            intr = result.get("__interrupt__")
            if intr:
                payload = getattr(intr[0], "value", None) or {}
                gate_name = payload.get("gate") if isinstance(payload, dict) else None
                app.state.interrupts[run_id] = payload
                await store.append_event(
                    run_id,
                    "gate.requested",
                    {"gate": gate_name, "payload": _jsonable(payload)},
                )
                await store.append_event(
                    run_id, str(gate_name or "gate"), _jsonable(payload)
                )
                _publish(app, run_id, "gate.requested", {"gate": gate_name})
                log_event(
                    "gate.requested",
                    run_id=run_id,
                    gate=gate_name,
                    kind="gate",
                    status="awaiting_approval",
                )
                # gate.requested metric is recorded in app.gates.request_gate;
                # no terminal here, run stays active across the gate.
                return  # awaiting approval; no terminal status; lock held

            status_raw = result.get("status")
            if isinstance(status_raw, RunStatus):
                status = status_raw
            elif status_raw:
                status = RunStatus(status_raw)
            else:
                status = RunStatus.NEEDS_MANUAL_REVIEW  # never silently green
            err = result.get("error")
            await store.update_status(run_id, status, err, release_lock=True)
            await store.append_event(
                run_id, "run.completed", {"status": status.value, "error": err}
            )
            _publish(app, run_id, "run.completed", {"status": status.value})
            from app.observability.metrics import (
                record_run_cancelled,
                record_run_completed,
            )

            if status is RunStatus.CANCELLED:
                log_event(
                    "run.cancelled", run_id=run_id, kind="cancelled", status="cancelled"
                )
                record_run_cancelled(
                    run_id=run_id, kind="cancelled", status="cancelled"
                )
            else:
                log_event(
                    "run.completed", run_id=run_id, kind="run", status=status.value
                )
                record_run_completed(run_id=run_id, kind="run", status=status.value)
        except asyncio.CancelledError:
            # cancellation handled by cancel endpoint; don't silently mark success
            # cancellation path still emits + closes spans; CancelledError re-raised
            log_event(
                "run.cancelled", run_id=run_id, kind="cancelled", status="cancelled"
            )
            from app.observability.metrics import record_run_cancelled

            record_run_cancelled(run_id=run_id, kind="cancelled", status="cancelled")
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced, never silent
            from app.llm.scrub import scrub_secrets

            msg = scrub_secrets(str(exc))  # M7/I2: no secrets/SQL leak in run.error
            await store.update_status(run_id, RunStatus.ERROR, msg, release_lock=True)
            await store.append_event(run_id, "run.error", {"error": msg})
            _publish(app, run_id, "run.error", {"error": msg})
            log_event(
                "run.error", run_id=run_id, kind="error", status="error", error=msg
            )
            _safe_exception_run(run_id, msg)
            from app.observability.metrics import record_run_failed

            record_run_failed(run_id=run_id, kind="error", status="error")
        finally:
            app.state.tasks.pop(run_id, None)
            log_event("drive.end", run_id=run_id, kind="drive")


async def _harvest(app: FastAPI, run_id: str, result: dict[str, Any]) -> None:
    """Persist graph `events` to the event store (append-only)."""
    store: RunStore = app.state.store
    log_event("harvest", run_id=run_id, kind="harvest")
    # Task 9 / spec §14: `harvest` span (nested under `_drive` run span).
    from app.observability.tracing import span

    with span("harvest", run_id=run_id, kind="harvest"):
        events = result.get("events") or []
        for ev in events:
            if isinstance(ev, dict):
                kind = str(ev.get("node", "node"))
                await store.append_event(run_id, kind, ev)
                _publish(app, run_id, kind, ev)
        # persist terminal report checkpoint
        if result.get("current_node") == "report" or result.get("status"):
            await store.save_checkpoint(
                run_id,
                "report",
                {
                    "status": _status_value(result.get("status")),
                    "report_path": result.get("report_path"),
                    "evidence_path": result.get("evidence_path"),
                    "patch_path": result.get("patch_path"),
                    "artifacts": result.get("artifacts", {}),
                },
            )


def _build(
    app: FastAPI,
    run_id: str,
    *,
    retry_budget: int,
    evidence_loop_budget: int,
    toggles: CheckToggles,
) -> Any:
    store = app.state.store
    log_event("build", run_id=run_id, kind="build")
    # Task 9 / spec §14: `build` span (nested under `_drive` run span).
    from app.observability.tracing import span

    with span("build", run_id=run_id, kind="build"):
        artifacts_root = app.state.artifacts_root
        if app.state.graph_factory is not None:
            return app.state.graph_factory(
                store=store,
                run_id=run_id,
                retry_budget=retry_budget,
                evidence_loop_budget=evidence_loop_budget,
                c_strict=bool(toggles.c_strict),
                add_tests=bool(toggles.add_tests),
                artifacts_root=str(artifacts_root),
                checkpointer=app.state.checkpointer,
                settings=app.state.settings,
            )
        from app.artifacts import Artifacts
        from app.artifacts_out import emit_artifacts
        from app.graph import build_graph

        art = Artifacts(root=artifacts_root)

        def emit(worktree: Any, **kw: Any) -> Any:
            kw.setdefault("artifacts_root", str(artifacts_root))
            kw.setdefault("artifacts", art)
            kw.setdefault("c_strict", bool(toggles.c_strict))
            kw.setdefault("add_tests", bool(toggles.add_tests))
            return emit_artifacts(worktree, **kw)

        return build_graph(
            emit_fn=emit,
            store=store,
            settings=app.state.settings,
            retry_budget=retry_budget,
            evidence_loop_budget=evidence_loop_budget,
            c_strict=bool(toggles.c_strict),
            add_tests=bool(toggles.add_tests),
            checkpointer=app.state.checkpointer,
        )


def _jsonable(obj: Any) -> Any:
    """Best-effort JSON conversion (Pydantic models, enums, etc.)."""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if hasattr(obj, "model_dump"):
        try:
            return obj.model_dump(mode="json")
        except Exception:  # noqa: BLE001 - fall through to str()
            return str(obj)
    if hasattr(obj, "value"):
        return obj.value
    try:
        return json.dumps(obj, default=str)
    except Exception:  # noqa: BLE001 - last resort
        return str(obj)


def _publish(app: FastAPI, run_id: str, kind: str, payload: Any) -> None:
    for q in app.state.event_bus.get(run_id, []):
        try:
            q.put_nowait({"kind": kind, "payload": payload})
        except Exception:  # noqa: BLE001 - drop if subscriber gone; SSE replays
            q.queue.clear()


def _sse(kind: str, data: Any) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"


def _status_value(s: Any) -> Any:
    if isinstance(s, RunStatus):
        return s.value
    return s


def _run_json(d: dict[str, Any]) -> dict[str, Any]:
    return d


async def _get(store: RunStore, run_id: str) -> Any:
    from app.db import RunNotFoundError

    try:
        return await store.get(run_id)
    except (RunNotFoundError, KeyError) as exc:
        raise HTTPException(status_code=404, detail=f"run {run_id} not found") from exc


def _repo(app: FastAPI, repo_id: str) -> dict[str, Any]:
    rec = app.state.repos.get(repo_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"repo {repo_id} not found")
    return rec
