# Handoff — UpgradePilot worktree `upgradepilot-dev`

**Repo:** `/home/satvik/.local/share/opencode/worktree/e38422/upgradepilot`
**Branch:** `upgradepilot-dev`
**HEAD:** `0da3d93` feat: add Repository Analyst — AST + symbol resolution + sweep + unresolved (Task 8)
**Parent:** `a31bce1` (Task 7 complete)
**Status:** Clean working tree. Tasks 1–8 complete (203 passed, ruff clean, format clean).

---

## Where it was left off

**Last completed task: Task 8 — Repository Analyst (AST + symbol resolution + sweep + unresolved)** (commit `0da3d93`)
- `backend/app/analysis/__init__.py`, `analyst.py`
- `backend/tests/analysis/test_repo_analyst.py` — 17 TDD tests, all passing
- `uv run pytest -q` → **203 passed** (186 prior + 17 new); ruff clean; ruff format clean

**Next task: Task 9 — Mechanical API diff**
- Files: Create `backend/app/apidiff/*`; test `backend/tests/apidiff/test_apidiff.py`
- Interfaces: `download_version(dep, version) -> path`; `public_api(pkg_dir) -> APISnapshot` (modules, exports, signatures, defaults, classes, methods, deprecations); `diff_api(current, target) -> API_Diff{added, removed, changed, deprecated}`; works both directions; source="mechanical". Offline flagged.
- Depends on Task 8 (`analyze_repo`) and Task 5 (uv layer for downloading wheels)

---

## Completed tasks (Tasks 1–8)

| Task | Commit(s) | Status |
|------|-----------|--------|
| 1 app/config + health | ee8510b..9db3dfa | complete, review clean |
| 2 typed Pydantic contracts | 9db3dfa..91c0cf2 | complete, review clean |
| 3 RunStore + artifacts | 91c0cf2..c7530ae | complete, review clean |
| 4 git/worktree manager | c7530ae..ea9e70f | complete, review clean |
| 5 uv layer | ef89b9b | complete, **pending review** |
| 6 selection | 520c7bb | complete |
| 7 baseline + checks discovery | a31bce1 | complete |
| 8 Repository Analyst (AST + symbol resolution + sweep + unresolved) | 0da3d93 | complete |

**Spec:** `docs/superpowers/specs/2026-11-27-upgradepilot-design.md` (committed on branch)
**Plan:** `docs/superpowers/plans/2026-11-27-upgradepilot.md` (committed on branch)
**SDD ledger:** `.superpowers/sdd/2026-11-27-upgradepilot/progress.md`

---

## Key existing interfaces (built by Tasks 1–8, consumed by Task 9+)

- `backend/app/config.py` — `Settings`; `create_app(settings) -> FastAPI`
- `backend/app/contracts/*.py` — Pydantic v2 StrictModel schemas (`RepoAnalystOutput`, `Usage`, `DynamicUsage`, `Confidence`, `UsageKind`, `CheckResult`, `FailureClass`, `FailureAnalysis`, `CheckToggles`, `RunStatus` = 5 canonical, `RunState` StrictModel extra=forbid)
- `backend/app/db/*` — `RunStore` async (`create_run`, `get`, `update_status`, `append_event`, `save_checkpoint`, `load_checkpoint`, `record_approval`, `list_runs`)
- `backend/app/artifacts.py` — `Artifacts` (`write_json`, `write_text`, `path_for`)
- `backend/app/gitwork/*` — `validate_repo`, `create_worktree`, `original_tree_untouched`, `cleanup`, `snapshot`, `restore`, `commit_attempt`
- `backend/app/uv/*` — `read_current_version`, `list_dependencies`, `list_available_versions`, `upgrade_package`, `sync`, `preserve_pin_policy`, `preserve_python`, `run`
- `backend/app/versions/*` — `inspect_repo`, `list_libraries`, `current_version`, `available_versions`, `validate_manual_target`, `direction`, `SelectionConfirmation`, `check_already_at_target`
- `backend/app/checks/*` — `discover_checks`, `conditional_toggles`, `run_checks`, `capture_baseline`, `Baseline`
- `backend/app/analysis/*` — `analyze_repo(worktree, dep) -> RepoAnalystOutput` (AST scan; symbol resolution; re-exports; aliases; `from x import *`; text sweep; unresolved/dynamic flagged `unresolved=True` + confidence; project layout; checks-present via Task 7)

---

## Build / test commands (run from `backend/`)

```
uv sync                    # install deps (Py3.15, 51 pkgs)
uv run pytest -q           # run all tests (currently 203 passed)
uv run ruff check .        # lint (clean)
uv run ruff format --check app/  # format check
```

Frontend (from `frontend/`): `npm install`; `tsc -b && eslint && vite build` (PASS at baseline).

---

## Deferred / minor items (do not block Task 9)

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
3. `cd backend && uv run pytest -q` → expect 203 passed
4. Start Task 9: write failing test in `backend/tests/apidiff/test_apidiff.py`, implement `backend/app/apidiff/*`, commit
5. **Rewrite this `handoff.md` after each task/commit** to reflect current state
