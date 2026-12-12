# UpgradePilot — Monorepo support implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a "Mono repo" toggle to the repo-picker UI so the backend can discover, validate, and run against a uv-managed Python sub-repo (pyproject.toml + uv.lock) living in a subdirectory of a git monorepo root, while the git root stays the repo for git operations.

**Architecture:** `RepoInspectRequest` gains `mono_repo: bool`; when true, `validate_repo`/`inspect_repo` searches immediate subdirectories of the git root for a uv-managed python project, validates that sub-repo (clean tree, local branches, pyproject.toml+uv.lock), and returns it via `RepoInfoResponse` (`mono_repo`, `sub_repo_path`); `/runs` reuses the resolved path so uv/pyproject ops target the sub-repo while git ops target the root.

**Tech Stack:** Python 3.15, FastAPI, Pydantic v2, LangGraph, uv; backend `backend.app`; frontend React/TS; `uv run pytest -q`, `uv run ruff check`, `ruff format`, frontend `npm test`/`lint`/`build`.

**Spec:** `docs/spec.md` locked §1–§14 + new §15 Monorepo support (added by this plan; §1–§14 byte-identical). Plan argues from §15.

**Baseline:** Tasks 1–11 (observability) complete + post-plan frontend reorg + CORS done. Spec §1–§14 locked; §15 to be appended by this plan. HEAD `a0cf41c` + CORS `90ccf1d..a5ab98e` on `dev`; backend 612 passed, frontend 35/35 + build ✓. No implementation of monorepo done yet.

## Global Constraints

- **Runtime:** Python 3.15; backend package `backend.app`; FastAPI; Pydantic v2 (`extra="forbid"`); LangGraph; uv; no auth v1; single-user local service.
- **Verify:** `cd backend && uv run pytest -q`; `uv run ruff check .`; `ruff format --check .`; `cd frontend && npm test` + `npm run lint` + `npm run build`.
- **No remote ops:** no push/merge/PR, no remote fetch; local commits only.
- **No junk:** no `.superpowers`; no `.worktrees`; no scratch in repo root; docs only `docs/{AGENTS,spec,plan,handoff}.md`; transient scratch to OS temp only.
- **Locked contracts:** §1–§14 byte-identical; only §15 appended. No API contract added/removed; no pipeline, status, gate, or `app.llm` output change.
- **No silent anything:** discovery failures are surfaced to the user with clear errors; no arbitrary silent sub-repo pick; verification failures logged, never swallowed.
- **Process:** TDD (red → green), frequent local commits, update `docs/plan.md` + `docs/handoff.md` after every major task, append `Task N: complete (commits <base7>..<head7>, review clean)` to `docs/handoff.md`.
- **Frontend `App.tsx`/`api.ts` changes are implementation; follow existing `src/lib/`, `src/components/` layout.**

## Review Focus

Five failure modes most likely to bite; each names its owning task and the test that pins it.

1. **No silent arbitrary sub-repo selection** — multiple sub-repo candidates must error, not pick silently; owning Task 2; tests `test_mono_multiple_subrepos_errors`, `test_mono_exactly_one_subrepo_used`.
2. **Sub-repo validation is real (clean tree + branches + pyproject+uv.lock)** — a dirty or non-uv subdirectory is rejected, not used; owning Task 1/2; tests `test_mono_subrepo_dirty_rejected`, `test_mono_subrepo_missing_uv_lock_rejected`.
3. **Git root stays the repo for git ops; uv ops target sub-repo** — worktree off base branch at root; current_version/list_libraries run against sub-repo path; owning Task 3; tests `test_runs_targets_subrepo_uv_ops`, `test_git_root_unchanged_for_worktree`.
4. **UI toggle wiring** — `mono_repo=true` sent to inspectRepo; discovered sub-repo shown; `RepoInfo` interface extended; owning Task 4; tests `test_inspect_repo_sends_mono_repo`, `test_repo_info_sub_repo_path_shown`.
5. **Locked spec untouched** — §1–§14 byte-identical; only §15 added; no API contract change; owning Task 5; test `git diff -- docs/spec.md` shows only appended §15.

## Approaches considered

- **A — Backend sub-repo discovery + UI toggle (CHOSEN).** `mono_repo` flag flows UI→`/repos/inspect`→sub-repo discovery/validation→`RepoInfoResponse`; `/runs` reuses resolved path. Minimal contract change, reuses `validate_repo` machinery, git root vs sub-repo separation clean.
- **B — Always search subdirectories, no toggle (rejected).** Surprises single-repo users; changes default behaviour; violates "no silent anything" and the locked root-validation contract in §16-style expectations. Toggle keeps opt-in explicit.
- **C — Recursive unlimited subdirectory search (rejected).** Infinite/expensive search; risk of picking the wrong nested project; spec §15.4 non-goal. Bounded to immediate subdirectories.
- **D — New endpoint `/repos/inspect-monorepo` (rejected).** Extra API surface; one endpoint with a flag is simpler and keeps `RepoInfoResponse` shape stable.
- **E — Let user type the sub-repo path manually (rejected as sole approach).** Could be a nice-to-have later, but the feature asks for automatic discovery; manual-only fails the requirement.

## File map

**Create**
- `backend/tests/gitwork/test_monorepo.py` — sub-repo discovery + validation tests (Task 1).
- `backend/tests/api/test_monorepo_inspect.py` — `POST /repos/inspect` mono_repo flag tests (Task 2).
- `backend/tests/api/test_monorepo_runs.py` — `/runs` sub-repo propagation tests (Task 3).
- `frontend/src/tests/App.test.tsx` (extend) — mono toggle + sub-repo display tests (Task 4).
- `frontend/src/lib/api.test.ts` (extend) — inspectRepo mono_repo signature tests (Task 4).

**Modify**
- `backend/app/api/schemas.py` — `RepoInspectRequest.mono_repo: bool = False`; `RepoInfoResponse.mono_repo: bool = False`, `sub_repo_path: str = ""`.
- `backend/app/gitwork/validate.py` — add `find_sub_repo(root) -> Path | None` (bounded subdirectory search for pyproject.toml+uv.lock, disambiguate on multiple) and `validate_monorepo(path, mono_repo=False)`; keep `validate_repo` unchanged for `mono_repo=false`.
- `backend/app/versions/selection.py` — `inspect_repo(path, mono_repo=False)` passes flag through to validation.
- `backend/app/api/app.py` — `repos_inspect` passes `req.mono_repo`; store `sub_repo_path`/`mono_repo` in `app.state.repos[repo_id]`; `create_run` uses resolved path (sub-repo when mono) for uv/current_version ops; git ops stay at root.
- `frontend/src/lib/api.ts` — `inspectRepo(path, mono_repo?: boolean)` sends `{ path, mono_repo }`; `RepoInfo` interface gains `mono_repo`/`sub_repo_path`.
- `frontend/src/App.tsx` — "Mono repo" toggle in repo panel; when enabled send `mono_repo=true`; show discovered sub-repo path; use sub-repo path for run.
- `docs/spec.md` — append §15 Monorepo support (§1–§14 untouched).
- `README.md`, `backend/README.md`, `frontend/README.md` — mono repo section + env/usage note.

## Tasks

### Task 1: backend — sub-repo discovery + validation (schemas + validate)

**Files:**
- Modify: `backend/app/api/schemas.py`, `backend/app/gitwork/validate.py`
- Create: `backend/tests/gitwork/test_monorepo.py`

**Interfaces:**
- Consumes: `RepoInfo`, `validate_repo`, `RepoInspectRequest`/`RepoInfoResponse`.
- Produces: `RepoInspectRequest.mono_repo: bool = False`; `RepoInfoResponse.mono_repo: bool = False`; `RepoInfoResponse.sub_repo_path: str = ""`; `find_sub_repo(root: Path) -> Path | None` (bounded immediate-subdirectory search for `pyproject.toml`+`uv.lock`; errors on multiple candidates); `validate_monorepo(path, mono_repo=False) -> RepoInfo` (root validation then sub-repo discovery+validation when flag set).

- [x] **Step 1: Write the failing test** `backend/tests/gitwork/test_monorepo.py`: `test_validate_repo_unchanged_when_mono_false` (root uv project still validates); `test_find_sub_repo_finds_pyproject_and_uv_lock` (temp monorepo: root not uv-managed, one subdir has both files → returns that subdir); `test_find_sub_repo_none_when_no_candidate`; `test_find_sub_repo_errors_on_multiple_candidates`; `test_validate_monorepo_dirty_subrepo_rejected`; `test_validate_monorepo_missing_uv_lock_rejected`; `test_validate_monorepo_returns_subrepo_path`. Use tmp_path fixtures; no network.
- [x] **Step 2: Run** `cd backend && uv run pytest tests/gitwork/test_monorepo.py -v` → FAIL (schemas/validate don't have mono fields/functions), then PASS after implementation.
- [x] **Step 3: Implement** add `mono_repo`/`sub_repo_path` to schemas (extra=forbid preserved); add `find_sub_repo` (immediate subdirs only, require both files, multiple → `RepoValidationError`) and `validate_monorepo` (root git resolve + clean-tree check at root, then sub-repo discovery, then validate the sub-repo as uv-managed with clean tree + branches; return `RepoInfo` with `path=sub_repo`). Wire `inspect_repo` to accept/pass `mono_repo`.
- [x] **Step 4: Run** → PASS; `uv run ruff check app/gitwork tests/gitwork`; `ruff format --check`.
- [x] **Step 5: Commit** locally; update `docs/handoff.md` ledger. Commits `1acfc6f` (planning docs) + `d262978` (Task 1 code).

**Ruling:** bounded immediate-subdirectory search + error-on-multiple keeps discovery deterministic and silent-free; reusing `validate_repo`-style checks on the sub-repo keeps one validation code path. Cost of wrong pick is a mis-targeted run, caught by the multiple-candidates + subrepo validation tests.

---

### Task 2: backend — POST /repos/inspect accepts mono_repo flag

**Files:**
- Modify: `backend/app/api/app.py`
- Create: `backend/tests/api/test_monorepo_inspect.py`

**Interfaces:**
- Consumes: `inspect_repo(path, mono_repo)`, `RepoInspectRequest`, `RepoInfoResponse`.
- Produces: `repos_inspect` passes `req.mono_repo` to `inspect_repo`; stores `mono_repo`/`sub_repo_path` in `app.state.repos[repo_id]`; returns `RepoInfoResponse` with `mono_repo`/`sub_repo_path` populated; `GET /repos/{id}/libraries` and `GET /libraries/{dep}/current` use the stored resolved path (sub-repo when mono).

- [x] **Step 1: Write the failing test** `backend/tests/api/test_monorepo_inspect.py`: `test_inspect_mono_repo_true_finds_subrepo` (TestClient POST with `{"path": root, "mono_repo": true}` → 200, `mono_repo=true`, `sub_repo_path` set, `path` = sub-repo); `test_inspect_mono_repo_false_root_validates` (default, root uv project → `mono_repo=false`, `sub_repo_path=""`); `test_inspect_mono_repo_root_not_uv_but_subrepo_is` → 200 with sub-repo; `test_inspect_mono_repo_no_subrepo` → 400 clear error; `test_stored_rec_has_mono_repo_and_sub_repo_path` (check `app.state.repos`). Use tmp repos + `create_api_app` + httpx ASGI client as existing api tests do.
- [x] **Step 2: Run** → FAIL (4 of 5; `repos_inspect` didn't pass `mono_repo`).
- [x] **Step 3: Implement** in `repos_inspect`: `info = inspect_repo(req.path, mono_repo=req.mono_repo)`; build `rec` including `"mono_repo": req.mono_repo` and `"sub_repo_path": path if req.mono_repo else ""`; return `RepoInfoResponse(**rec)`. `RepoInfo` doesn't carry mono fields, so store `mono_repo`/`sub_repo_path` in the `rec` dict and map into `RepoInfoResponse`. `repos_libraries`/`library_current` already use `rec["path"]` (sub-repo when mono).
- [x] **Step 4: Run** → PASS; existing api tests still pass; `uv run ruff check app/api tests/api`.
- [x] **Step 5: Commit** locally; update `docs/handoff.md` ledger. Commits `d262978..fc09c7b`.

**Ruling:** store `mono_repo`/`sub_repo_path` in the per-repo record so downstream endpoints (`/runs`, current-version) reuse the resolved sub-repo path without re-discovery. Cost of forgetting is `/runs` targeting the root again.

---

### Task 3: backend — propagate resolved sub-repo path through /runs

**Files:**
- Modify: `backend/app/api/app.py` (`create_run` repo_path resolution)
- Create: `backend/tests/api/test_monorepo_runs.py`

**Interfaces:**
- Consumes: `app.state.repos[repo_id]` (has `path`/resolved + `mono_repo`/`sub_repo_path`), `current_version(path, dep)`, `check_already_at_target`, `discover_checks`.
- Produces: `create_run` resolves `repo_path` from `app.state.repos[req.repo_id]["path"]` (sub-repo when mono) — already the stored resolved path; ensures `current_version`/`check_already_at_target`/`discover_checks` run against the sub-repo; git worktree (in `_drive`/`build_graph`, off base branch) stays at the git root. No new request field needed: `mono_repo` is captured at inspect time and bound to `repo_id`.

- [x] **Step 1: Write the failing test** `backend/tests/api/test_monorepo_runs.py`: `test_run_store_records_subrepo_path` (inspect mono repo → startRun → run record `repo_path` = sub-repo, `current_version`/`check_already_at_target` called with sub-repo path via monkeypatch); `test_run_defaults_to_root_when_mono_false` (no regression: plain uv repo targets root); `test_git_root_preserved_for_worktree_uv_ops_at_subrepo` (branches/head from git repo; uv path = sub-repo). Use `create_api_app` + `graph_factory=fake_graph_factory` + httpx ASGI client.
- [x] **Step 2: Run** → PASS (no app.py change needed: `create_run` already reuses `rec["path"]` = sub-repo stored at inspect).
- [x] **Step 3: Implement** none required in `app.py` beyond Task 2 — `repo_path = _repo(app, req.repo_id)["path"]` is already the resolved sub-repo; `current_version`/`check_already_at_target`/`discover_checks` receive it; git worktree (in `_drive`/`build_graph`) stays at root. No new `RunCreateRequest` field: `mono_repo` bound to `repo_id` at inspect.
- [x] **Step 4: Run** → PASS; existing api tests still pass; `uv run ruff check app/api tests/api`.
- [x] **Step 5: Commit** locally; update `docs/handoff.md` ledger. Commits `fc09c7b..add86f1`.

**Ruling:** the resolved path is already stored per `repo_id` at inspect time, so `/runs` needs no new input — just reuse it. Git-worktree separation (root vs sub-repo) is a `_drive`/`build_graph` concern verified by the spy test; no contract change.

---

### Task 4: frontend — "Mono repo" toggle + sub-repo display

**Files:**
- Modify: `frontend/src/lib/api.ts`, `frontend/src/App.tsx`
- Modify (tests): `frontend/src/tests/App.test.tsx`, create `frontend/src/lib/api.test.ts`

**Interfaces:**
- Consumes: `inspectRepo(path, mono_repo?)`, `RepoInfo` (gains `mono_repo?: boolean`, `sub_repo_path?: string`).
- Produces: `inspectRepo(path: string, mono_repo?: boolean)` posts `{ path, mono_repo: true }` when enabled; `RepoInfo` interface extended; App gains `monoRepo` state + toggle in repo panel; on inspect pass `monoRepo`; show `sub_repo_path` hint ("using sub-repo: ..."); run uses repo_id (bound to sub-repo) so no further frontend change needed for `/runs`.

- [x] **Step 1: Write the failing test** `frontend/src/lib/api.test.ts`: `test_inspect_repo_sends_mono_repo_true` (mock fetch asserts body `{path, mono_repo: true}`); `test_inspect_repo_defaults_mono_repo_false` (body `{path}` or `mono_repo: false`). `frontend/src/tests/App.test.tsx`: `test_mono_toggle_sends_flag_and_shows_sub_repo` (render App, toggle Mono repo, enter path, inspect → fetch body has mono_repo true; sub-repo hint rendered); `test_mono_toggle_off_sends_false`.
- [x] **Step 2: Run** `cd frontend && npx vitest run src/lib/api.test.ts src/tests/App.test.tsx` → FAIL (behaviour missing), then PASS after implementation.
- [x] **Step 3: Implement** `api.ts`: `export async function inspectRepo(path: string, mono_repo = false)` → body `JSON.stringify({ path, mono_repo })`; extend `RepoInfo` with `mono_repo?: boolean; sub_repo_path?: string`. `App.tsx`: add `const [monoRepo, setMonoRepo] = useState(false)`; checkbox "Mono repo" in repo panel (always available, not post-inspect); `onInspect` calls `inspectRepo(repoPath.trim(), monoRepo)`; on success show hint `✓ uv project … → using sub-repo: {sub_repo_path}` when `info.mono_repo`.
- [x] **Step 4: Run** → PASS; `npm test` 39/39 (35 baseline + 4 new); `npm run lint` clean (only pre-existing `baseBranch` warning); `npm run build` ✓ (tsc).
- [x] **Step 5: Commit** locally; update `docs/handoff.md` ledger. Commits `add86f1..f7010ff`.

**Ruling:** toggle is opt-in and explicit; `repo_id` binds the run to the already-resolved sub-repo, so the frontend needs no `/runs` change. Cost of a wiring bug is the run targeting root, caught by the toggle/fetch-body tests.

---

### Task 5: e2e/integration + docs + final verify + invariants

**Files:**
- Modify: `README.md`, `backend/README.md`, `frontend/README.md` (mono repo section)
- Verify (no new source): `uv run pytest -q`, `uv run ruff check .`, `ruff format --check .`, `npm test`/`lint`/`build`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces: end-to-end confidence a mono repo (root not uv-managed, one backend/ subdir with pyproject.toml+uv.lock) inspects → validates → runs targeting the sub-repo; spec invariants confirmed.

- [x] **Step 1: Write/extend an e2e-ish integration test** — satisfied by `backend/tests/api/test_monorepo_runs.py::test_run_store_records_subrepo_path`: tmp monorepo (root git not uv; `backend/` subdir with pyproject.toml+uv.lock+dep), POST `/repos/inspect` mono_repo:true → 200 + `sub_repo_path`; POST `/runs` → run record `repo_path` = sub-repo path; no remote ops.
- [x] **Step 2: Run** → PASS (end-to-end path connected via Tasks 1–4).
- [x] **Step 3: Implement docs** `README.md`/`backend/README.md`/`frontend/README.md`: "Mono repo" toggle subsection — opt-in, discovers subdirectory with pyproject.toml+uv.lock, validates sub-repo, git root stays repo for git ops, uv ops target sub-repo; non-goals list.
- [x] **Step 4: Verify** `cd backend && uv run pytest -q` **630 passed**; `uv run ruff check .` clean; `ruff format --check .` clean for all monorepo files (3 pre-existing unformatted files left untouched); `cd frontend && npm test` **39/39** + `npm run lint` clean + `npm run build` ✓.
- [x] **Step 5: Verify invariants** `git diff -- docs/spec.md` empty (§1–§14 byte-identical, only §15 appended, committed); no `app.contracts`/API contract/pipeline/status/gate/`app.llm` change; no secret/token in diff; no junk folders (no `.superpowers`/`.worktrees`/root scratch); no remote ops.
- [x] **Step 6: Commit** locally; update `docs/handoff.md` ledger and append `Task 5: complete (commits <base7>..<head7>, review clean)`. Commits `f7010ff..d0ebf2c`. No push/merge/PR.

**Ruling:** e2e integration proves the root→sub-repo split works end to end; invariant check guards the locked spec. Cost of skipping is unverified "done".

---

## Rulings made (planning session)

- `RepoInfo` (dataclass) stays unchanged; `mono_repo`/`sub_repo_path` live on `RepoInfoResponse` and the per-repo `app.state.repos` record — keeps dataclass contract stable and avoids threading through git/worktree layers.
- `mono_repo` is captured at inspect time and bound to `repo_id`; `/runs` needs no new field — reuse the stored resolved path. This keeps `RunCreateRequest` unchanged.
- Sub-repo search bounded to immediate subdirectories of the git root; multiple candidates → clear 400 error (no silent pick).
- Clean working tree required on the discovered sub-repo; git root cleanliness also checked (root validation first).
- Git root remains the repo for git operations (worktree off base branch); uv/pyproject/dependency ops target the sub-repo.
