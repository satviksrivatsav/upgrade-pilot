# Handoff — UpgradePilot (main repo `dev`)

**Repo:** `/home/satvik/Code/upgrade-pilot`
**Branch:** `dev`
**HEAD (last code commit):** `a2d7ede` Task 11 fix: string/dynamic-kind usages count as gaps even when unresolved=false (on `26a7f41` Task 11 Impact Analyst; base `1daac73`); this handoff commit on top
**Status:** Tasks 1–11 complete (**254 passed**; `ruff check .` clean; my added files `ruff format`-clean).
- `ruff format --check app/` still flags 2 **pre-existing** files not from recent tasks: `app/artifacts.py`, `app/db/store.py`.
- Untracked pre-existing (not mine): none currently; `.superpowers/sdd/plan/` is scratch (git-ignored per SDD, see below) — not part of repo docs.
- Tracked docs in this repo: `docs/spec.md` (locked), `docs/plan.md`, this `docs/handoff.md`. (Plan references `docs/superpowers/...` + `.superpowers/sdd/2026-11-27-upgradepilot/progress.md`; in this repo plan=`docs/plan.md`, spec=`docs/spec.md`, SDD ledger=`.superpowers/sdd/plan/progress.md`.)

---

## Where it was left off

**Last completed task: Task 11 — Impact Analyst (mapping + sufficiency + gaps)** (commits `26a7f41` + fix `a2d7ede`, base `1daac73`)
- `backend/app/impact/*`: `analyst.py`, `mapping.py`, `sufficiency.py`, `fixes.py`, `__init__.py`; test `backend/tests/impact/test_impact_analyst.py` — **25 TDD tests** (+2 fix-round) ; subagent-driven TDD, reviewed (spec ✅ after 1 fix round; deferred minors in `.superpowers/sdd/plan/progress.md`)
- `analyze_impact(research, repo) -> ImpactAnalystOutput`; map breaking-change→usages→proposed_fix; `severity`; `confidence`; **`sufficient`** + `gaps` (Q12.1); **unresolved→gap**; **no-usage⇒no-change**; suggested fixes; **Impact Analyst judges**; pure (no I/O, no LLM); no silent anything
- `sufficient = requirements.all_met() and not gaps`; Q12.1 six requirements (cited source + exact version range + mechanical diff + mapped-usage-or-no-usage + proposed fix + verification plan); **`kind=STRING`/`kind=DYNAMIC` or `unresolved` ⇒ gap** (not silently no-usage); research `gaps` propagated; research+repo `warnings` propagated; gaps→`kind="gap"`, conflicts→`kind="conflict"`; mechanical↔prose conflicts surfaced; citation required (no LLM-memory-as-evidence); real Task-10 `APIDiff` shape incl. offline `mechanical=None`
- `uv run pytest -q` → **254 passed**; `uv run ruff check .` clean; `uv run ruff format`-clean on `app/impact` + `tests/impact`

**Next task: Task 12 — Migration Engineer (apply + per-attempt commit + add-tests + byte-identical originals)**
- Files: Create `backend/app/migration/*`; test `backend/tests/migration/test_migration_engineer.py`
- Interfaces: `apply(plan, worktree, retry_feedback=None) -> MigrationEngineerOutput`; apply patches; **commit per attempt**; snapshot/rollback; `tests_added[]`; **add-tests toggle**: add **new** test files only, migration-caused, flagged; **existing tests byte-identical** (hash check); originals never modified/deleted; notes. Contract `MigrationEngineerOutput` + `AppliedChange{file,before,after,why,breaking_change_id,citation}` already in `app/contracts` (Task 2).
- Depends on Task 4 (`gitwork.snapshot/restore/commit_attempt`, `original_tree_untouched`), Task 7 (`original_tests_hash`, `capture_baseline`), Task 11 `ImpactAnalystOutput`, Task 2 contracts. **GATE 1 precedes it** in pipeline (Task 18) but slice is standalone.

---

## Completed tasks (Tasks 1–11)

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
| 9 Mechanical API diff | 7426cfd | complete |
| 10 Release Researcher (sources + citations + offline) | 6fd55c9 | complete |
| 11 Impact Analyst (mapping + sufficiency + gaps) | 26a7f41 + a2d7ede | complete, review clean (1 fix round) |

**Spec:** `docs/spec.md` (locked); **Plan:** `docs/plan.md`; **SDD ledger:** `.superpowers/sdd/plan/progress.md`; **Execution method:** `subagent-driven-development` (fresh implementer + task review + scoped re-review per task).

---

## Key existing interfaces (Tasks 1–11, consumed by Task 12+)

- `backend/app/config.py` — `Settings`; `create_app(settings) -> FastAPI`
- `backend/app/contracts/*.py` — Pydantic v2 StrictModel (`RepoAnalystOutput`, `Usage`, `DynamicUsage`, `Confidence`, `UsageKind`, `CheckResult`, `FailureClass`, `FailureAnalysis`, `CheckToggles`, `RunStatus`, `ReleaseResearchOutput`, `BreakingChange`, `Citation`, `Direction`, `ImpactAnalystOutput`, `ImpactEntry`, `Severity`, `WarningLabel`, `RunState`, `AppliedChange`, `MigrationEngineerOutput`, `VerificationOutput`, `Evidence`, `CheckKind`, `FailureClass` extra=forbid)
- `backend/app/db/*` — `RunStore` async; `backend/app/artifacts.py` — `Artifacts`
- `backend/app/gitwork/*` — `validate_repo`, `create_worktree`, `original_tree_untouched`, `cleanup`, `snapshot`, `restore`, `commit_attempt`
- `backend/app/uv/*` — `read_current_version`, `list_dependencies`, `list_available_versions`, `upgrade_package`, `sync`, `preserve_pin_policy`, `preserve_python`, `run`
- `backend/app/versions/*` — `inspect_repo`, `list_libraries`, `current_version`, `available_versions`, `validate_manual_target`, `direction`, `SelectionConfirmation`, `check_already_at_target`
- `backend/app/checks/*` — `discover_checks`, `conditional_toggles`, `run_checks`, `capture_baseline`, `Baseline`, `original_tests_hash`
- `backend/app/analysis/*` — `analyze_repo(worktree, dep) -> RepoAnalystOutput`
- `backend/app/apidiff/*` — `public_api`, `diff_api`, `download_version`, `APISnapshot`, `APIDiff` (source="mechanical"; offline flagged `mechanical=None`)
- `backend/app/research/*` — `research(dep, from_version, to_version, direction) -> ReleaseResearchOutput`
- `backend/app/impact/*` — `analyze_impact(research, repo) -> ImpactAnalystOutput`

---

## Build / test commands (run from `backend/`)

```
uv sync                    # install deps (Py3.15)
uv run pytest -q           # currently 254 passed
uv run ruff check .        # lint (clean)
uv run ruff format --check app/  # format (2 pre-existing files unformatted; my files clean)
```

Frontend (from `frontend/`): `npm install`; `tsc -b && eslint && vite build` (PASS at baseline).

---

## Deferred / minor items (do not block Task 12)

- 17 pre-existing `langsmith` DeprecationWarnings (not ours; no filter added)
- `llm_api_key` in `Settings.__repr__` — `field(repr=False)`; fold into Task 22 secrets hardening
- `from_env()` redundant on `Settings`; `anyio` unused directly
- Task 4 minors: `except GitError, OSError:` PEP-758; `_subcommand` bypass; branch base not sha-pinned; artifacts_root inside repo
- Task 5 minors: on failed `uv lock`, rollback is caller's T4 `restore`; unrelated-package guard lock-version-level not hash-level; `sync` recreates `.venv`
- Task 11 deferred minors (from review; not blocking): see `.superpowers/sdd/plan/progress.md` (`Task 11: minor (deferred): ...`) — proposed_fix wording for matching-unresolved; prose rename vs mechanical `added` conflict; symbol-less breaking change no-usage gate; `usage_mapped_or_no_usage` computed; `citation_ok` memory-kind reject; mechanical `changed_defaults`/`deprecated` in fix text; unreachable empty-fix branch.
- 2 pre-existing unformatted files: `app/artifacts.py`, `app/db/store.py`

---

## Global constraints (from plan, binding)

- One dependency per run; local repo only; Python `uv` projects; no clone URLs; no remote ops; no push/merge/PR; stop at reviewable git patch
- Upgrade **and** downgrade; confirmation modal labels upgrade vs. downgrade
- Pipeline order: Release Researcher ∥ Repository Analyst → **Impact Analyst** → **Sufficient Evidence?** N=2 → Generate Migration Plan → **GATE 1** → **Migration Engineer** → **Verification Engineer** → Tests&Checks Pass? → Retry N=2/stage (only migration-caused; flaky re-run once; keep best; exhausted→needs-manual-review) → **GATE 2** → Generate Final Report → Reviewable Git Patch
- Statuses: `success` | `success-with-warnings` | `needs-manual-review` | `cancelled` | error
- Retry: N=2 per verification stage; only migration-caused consumes budget; exhausted → `needs-manual-review` never `success`
- Verification: original test suite **byte-identical**; existing tests never modified/deleted; **existing tests byte-identical hard check**; **add-tests** adds **new** test files only; **no silent anything**
- TDD; frequent commits; no silent anything; `uv sync` clean env; `uv lock --upgrade-package X`; don't re-resolve unrelated; preserve pin policy + `requires-python`/`.python-version`
- Knowledge: official guide + changelog + release notes + mechanical API diff; mechanical + verification outrank prose; conflicts surfaced; no-official-guide fallback; **no LLM-memory-as-evidence**; citations `{url_or_path,kind,version,snippet,accessed_at}`; **sufficiency Q12.1**; **unresolved/dynamic count as gaps**
- Evidence per change `{breaking_change,citation,usage,confidence,before→after,why_safe,tests_added,verification_result}`; `evidence.json` + `migration-report.md`

---

## How to pick up

1. `cd /home/satvik/Code/upgrade-pilot`
2. Confirm `git status` is clean and branch is `dev`
3. `cd backend && uv run pytest -q` → expect **254 passed**
4. Start Task 12 (per `docs/plan.md` Task 12): **subagent-driven-development**; write failing test in `backend/tests/migration/test_migration_engineer.py`, implement `backend/app/migration/*`, TDD, commit
5. **Rewrite this `docs/handoff.md` after each task/commit** to reflect current state
6. SDD: workspace `.superpowers/sdd/plan/`, ledger `progress.md`, per-task brief `task-N-brief.md`, report `task-N-report.md`, review packages; append completion `Task <N>: complete (commits <base7>..<head7>, review clean)`
