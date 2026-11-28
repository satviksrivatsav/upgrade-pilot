# Handoff — UpgradePilot worktree `upgradepilot-dev`

**Repo:** `/home/satvik/.local/share/opencode/worktree/e38422/upgradepilot`
**Branch:** `upgradepilot-dev`
**HEAD:** `520c7bb` feat: add repo inspection, library listing, version selection, direction (Task 6)
**Parent:** `9c7bb2c` (docs: add handoff.md)
**Status:** Clean working tree. Tasks 1–6 complete (166 passed, ruff clean). Task 6 just committed.

---

## Where it was left off

**Last completed task: Task 6 — selection** (commit `520c7bb`)
- `backend/app/versions/__init__.py` + `backend/app/versions/selection.py`
- `backend/tests/versions/test_selection.py` — 20 TDD tests, all passing
- `uv run pytest -q` → **166 passed** (146 prior + 20 new); ruff clean; ruff format clean

**Next task: Task 7 — Baseline + checks discovery + conditional toggles**
- Files: Create `backend/app/checks/*`; test `backend/tests/checks/test_checks.py`
- Interfaces:
  - `discover_checks(worktree) -> checks_present[]` (pytest cfg/tests; mypy/pyright cfg; ruff; lint; format)
  - `conditional_toggles(checks_present)`
  - `run_checks(worktree, kinds, toggles) -> list[CheckResult]`
  - `capture_baseline(worktree) -> Baseline{results, pre_existing[], original_tests_hash}`
  - originals-hash snapshot; restore baseline
- Review Focus #2: baseline-red / original-modified test
- Depends on Task 2 contracts (`CheckResult`, `FailureClass`, `FailureAnalysis`, `CheckToggles`)

---

## Completed tasks (Tasks 1–6)

| Task | Commit(s) | Status |
|------|-----------|--------|
| 1 app/config + health | ee8510b..9db3dfa | complete, review clean |
| 2 typed Pydantic contracts | 9db3dfa..91c0cf2 | complete, review clean |
| 3 RunStore + artifacts | 91c0cf2..c7530ae | complete, review clean |
| 4 git/worktree manager | c7530ae..ea9e70f | complete, review clean |
| 5 uv layer | ef89b9b | complete, **pending review** |
| 6 selection | 520c7bb | complete, just committed |

**Spec:** `docs/superpowers/specs/2026-11-27-upgradepilot-design.md` (committed on branch)
**Plan:** `docs/superpowers/plans/2026-11-27-upgradepilot.md` (committed on branch)
**SDD ledger:** `.superpowers/sdd/2026-11-27-upgradepilot/progress.md`

---

## Key existing interfaces (built by Tasks 1–6, consumed by Task 7+)

- `backend/app/config.py` — `Settings`; `create_app(settings) -> FastAPI`
- `backend/app/contracts/*.py` — Pydantic v2 StrictModel schemas (`CheckResult{kind,tool,passed,skipped,output,duration}`, `FailureClass`, `FailureAnalysis`, `CheckToggles{pytest,typecheck,static,lint,format}`, `RunStatus` = 5 canonical, `RunState` StrictModel extra=forbid)
- `backend/app/db/*` — `RunStore` async (`create_run`, `get`, `update_status`, `append_event`, `save_checkpoint`, `load_checkpoint`, `record_approval`, `list_runs`)
- `backend/app/artifacts.py` — `Artifacts` (`write_json`, `write_text`, `path_for`)
- `backend/app/gitwork/*` — `validate_repo`, `create_worktree`, `original_tree_untouched`, `cleanup`, `snapshot`, `restore`, `commit_attempt`
- `backend/app/uv/*` — `read_current_version`, `list_dependencies`, `list_available_versions`, `upgrade_package`, `sync`, `preserve_pin_policy`, `preserve_python`, `run`
- `backend/app/versions/*` — `inspect_repo`, `list_libraries`, `current_version`, `available_versions`, `validate_manual_target`, `direction`, `SelectionConfirmation`, `check_already_at_target`

---

## Build / test commands (run from `backend/`)

```
uv sync                    # install deps (Py3.15, 51 pkgs)
uv run pytest -q           # run all tests (currently 166 passed)
uv run ruff check .        # lint (clean)
uv run ruff format --check app/  # format check
```

Frontend (from `frontend/`): `npm install`; `tsc -b && eslint && vite build` (PASS at baseline).

---

## Deferred / minor items (do not block Task 7)

- 17 pre-existing `langsmith` DeprecationWarnings in test output (not ours; no filter added)
- `llm_api_key` in `Settings.__repr__` — consider `field(repr=False)`; fold into Task 22 secrets hardening
- `from_env()` redundant on `Settings`; `anyio` unused directly
- Task 4 minors: `except GitError, OSError:` PEP-758 style; `_subcommand` global-option bypass; branch base not sha-pinned; artifacts_root inside repo
- Task 5 minors: on failed `uv lock`, worktree text rollback is caller's T4 `restore`; unrelated-package guard is lock-version-level not hash-level; `sync` intentionally recreates `.venv`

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
3. `cd backend && uv run pytest -q` → expect 166 passed
4. Start Task 7: write failing test in `backend/tests/checks/test_checks.py`, implement `backend/app/checks/*`, commit
5. **Rewrite this `handoff.md` after each task/commit** to reflect current state
