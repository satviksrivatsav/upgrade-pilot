# Handoff — UpgradePilot worktree `upgradepilot-dev`

**Repo:** `/home/satvik/.local/share/opencode/worktree/e38422/upgradepilot`
**Branch:** `upgradepilot-dev`
**HEAD:** `ef89b9b` feat: add uv layer with single-dependency upgrade and TDD tests
**Parent:** `ea9e70f` (Task 4 complete)
**Status:** Clean working tree. Task 5 complete (146 passed, ruff clean), pending review.

---

## Where it was left off

**Last completed task: Task 5 — uv layer** (commit `ef89b9b`)
- `backend/app/uv/` created: `__init__.py`, `command.py`, `errors.py`, `lockfile.py`, `models.py`, `names.py`, `pyproject.py`, `upgrade.py`, `versions.py`
- `backend/tests/uv/test_uv.py` — TDD: RED (`ModuleNotFoundError: app.uv`) → GREEN
- `uv run pytest -q` → **146 passed** (126 prior + 20 new); 17 pre-existing langsmith DeprecationWarnings (not ours)
- `uv run ruff check .` → All checks passed
- `git diff --check` clean

**Next task: Task 6 — Repo inspection, library & version selection, direction**
- Files: Create `backend/app/versions/*`; test `backend/tests/versions/test_selection.py`
- Interfaces to implement:
  - `inspect_repo(path)`
  - `list_libraries(path)`
  - `current_version(path, dep)`
  - `available_versions(dep)`
  - `validate_manual_target(dep, version)`
  - `direction(from, to) -> upgrade|downgrade|same`
  - `SelectionConfirmation{dep,from,to,direction}`
  - `check_already_at_target`
- TDD loop: Step 1 write failing test → Step 2 FAIL → Step 3 implement → Step 4 PASS → Step 5 commit

---

## Completed tasks (Tasks 1–5)

| Task | Commit(s) | Status |
|------|-----------|--------|
| 1 app/config + health | ee8510b..9db3dfa | complete, review clean |
| 2 typed Pydantic contracts | 9db3dfa..91c0cf2 | complete, review clean |
| 3 RunStore + artifacts | 91c0cf2..c7530ae | complete, review clean |
| 4 git/worktree manager | c7530ae..ea9e70f | complete, review clean |
| 5 uv layer | ef89b9b | complete, **pending review** |

**Spec:** `docs/superpowers/specs/2026-11-27-upgradepilot-design.md` (committed on branch)
**Plan:** `docs/superpowers/plans/2026-11-27-upgradepilot.md` (committed on branch)
**SDD ledger:** `.superpowers/sdd/2026-11-27-upgradepilot/progress.md`

---

## Key existing interfaces (built by Tasks 1–5, consumed by Task 6+)

- `backend/app/config.py` — `Settings` (env-loaded; `database_url`, `artifacts_root`, `tmp_root`, LLM env keys, `retry_budget`, `evidence_loop_budget`, `c_strict`, `add_tests`); `create_app(settings) -> FastAPI`
- `backend/app/contracts/*.py` — Pydantic v2 StrictModel schemas (`RunStatus` = exactly 5 canonical values; `RunState` StrictModel extra=forbid; `Citation`, `Confidence`, `Usage`, `BreakingChange`, `CheckToggles`, `Evidence`, etc.)
- `backend/app/db/*` — `RunStore` async (`create_run`, `get`, `update_status`, `append_event`, `save_checkpoint`, `load_checkpoint`, `record_approval`, `list_runs`); SQLite + aiosqlite
- `backend/app/artifacts.py` — `Artifacts` (`write_json`, `write_text`, `path_for`)
- `backend/app/gitwork/*` — `validate_repo`, `create_worktree`, `original_tree_untouched`, `cleanup`, `snapshot`, `restore`, `commit_attempt`; per-repo lock; no push/fetch
- `backend/app/uv/*` — `read_current_version`, `list_dependencies`, `list_available_versions`, `upgrade_package`, `sync`, `preserve_pin_policy`, `preserve_python`, `run`

---

## Build / test commands (run from `backend/`)

```
uv sync                    # install deps (Py3.15, 51 pkgs)
uv run pytest -q           # run all tests (currently 146 passed)
uv run ruff check .        # lint (clean)
uv run ruff format --check app/uv tests/uv  # format check
```

Frontend (from `frontend/`): `npm install`; `tsc -b && eslint && vite build` (PASS at baseline).

---

## Deferred / minor items (do not block Task 6)

- 17 pre-existing `langsmith` DeprecationWarnings in test output (not ours; no filter added)
- `llm_api_key` in `Settings.__repr__` — consider `field(repr=False)`; fold into Task 22 secrets hardening
- `from_env()` redundant on `Settings`; `anyio` unused directly
- Task 4 minors: `except GitError, OSError:` PEP-758 style; `_subcommand` global-option bypass; branch base not sha-pinned; artifacts_root inside repo

---

## Global constraints (from plan, binding)

- One dependency per run; local repo only; Python `uv` projects; no clone URLs; no remote ops; no push/merge/PR; stop at reviewable git patch
- Upgrade **and** downgrade; confirmation modal labels upgrade vs. downgrade
- Pipeline order: Release Researcher ∥ Repository Analyst → Impact Analyst → Migration Engineer → Verification Engineer
- Statuses: `success` | `success-with-warnings` | `needs-manual-review` | `cancelled` | error
- Retry: N=2 per verification stage; only migration-caused consumes budget; exhausted → `needs-manual-review` never `success`
- TDD; frequent commits; no silent anything

---

## How to pick up

1. `cd /home/satvik/.local/share/opencode/worktree/e38422/upgradepilot`
2. Confirm `git status` is clean and branch is `upgradepilot-dev`
3. `cd backend && uv run pytest -q` → expect 146 passed
4. Start Task 6: write failing test in `backend/tests/versions/test_selection.py`, implement `backend/app/versions/*`, commit
5. **Rewrite this `handoff.md` after each task/commit** to reflect current state
