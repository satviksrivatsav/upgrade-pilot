# Handoff — UpgradePilot (main repo `dev`)

**Repo:** `/home/satvik/Code/upgrade-pilot`
**Branch:** `dev`
**HEAD (last code commit):** `9ecd0d1` Task 12 fix round 1: base-commit original proof, disabled add-tests skip, rollback report (on `55f7edf` Task 12 Migration Engineer; base `b7f8bd4`); this handoff commit on top
**Status:** Tasks 1–13 complete (**297 passed**; `ruff check .` clean; my added files `ruff format`-clean).
- `ruff format --check app/` still flags 2 **pre-existing** files not from recent tasks: `app/artifacts.py`, `app/db/store.py`.
- Clean tree; no untracked scratch. No `.superpowers`/`.worktrees`/`.ruff_cache`. **`docs/` is the central board.**
- Tracked docs: `docs/spec.md` (locked), `docs/plan.md`, `docs/handoff.md`, `docs/AGENTS.md`. See `docs/AGENTS.md`.

---

## Where it was left off

**Last completed task: Task 12 — Migration Engineer (apply + per-attempt commit + add-tests + byte-identical originals)** (commits `55f7edf` + fix `9ecd0d1`, base `b7f8bd4`)
- `backend/app/migration/*`: `engineer.py`, `models.py`, `errors.py`, `__init__.py`; test `backend/tests/migration/test_migration_engineer.py` — **32 TDD tests** (+fix-round); subagent-driven TDD, reviewed (spec ✅ + quality approved after 1 fix round; deferred minors listed below)
- `apply(plan, worktree, retry_feedback=None) -> MigrationEngineerOutput`; `plan` = `MigrationPlan{changes, tests_to_add, add_tests}` (app.migration; NOT a locked contract); `PlannedChange{file,before,after,why,breaking_change_id,citation}`; `NewTestFile{path,content}`; `worktree` = gitwork `Worktree`; `retry_feedback: str|None` recorded in commit+notes (no mechanical effect; no LLM in slice)
- Mechanical exact-substring `before`→`after` once; reject empty/no-op/missing-`before`; worktree-path confinement (reject absolute/`..`/NUL/`.git` anywhere/symlink escape); CRLF-preserving; multiple-match `multiple-matches` warning
- **Per-attempt commit**: `snapshot()` before → mutate → `_verify_original_tests()` → `commit_attempt()`; return sha in `commits`; ONE local commit per successful attempt; empty plan → empty commit + `empty-plan`; any failure `restore(force=True)` + re-raise + attach `RestoreResult` (`.restore`, note); no push/merge/history-rewrite
- **Originals byte-identical (hard check)**: original tests = pre-existing `test_*.py`/`*_test.py` at **base commit** (`git ls-tree` + blob-sha, not working tree); prove attempt-start==base before edits; verify byte-identical + present after; reject original test as edit target; reject any test-named file as edit target; reject deletion; refuse pre-modified-and-committed original; `original_tree_untouched(repo)` + `original-tree-modified` warning (not suppressed if already dirty, states before/after); **no silent anything**
- **add-tests toggle**: only NEW test files (test pattern; no overwrite; confined; only when `add_tests`; `tests_added[]`; flagged in `notes` + `WarningLabel` `add-tests`); disabled → skip + `add-tests-skipped` warning + note, don't validate disabled payload; duplicates rejected; `retry_feedback`, flag, skips, original-test verification, snapshot/commit sha in `notes`
- `gitcmd` now exported from `app.gitwork` `__all__`; no contracts modified; no LLM; local only
- `uv run pytest -q` → **297 passed**; `uv run ruff check .` clean; `uv run ruff format`-clean on `app/migration` + `tests/migration`

**Last completed task: Task 13 — Verification Engineer (checks + classification + regressions + flaky + failure analysis)**
- `backend/app/verification/*`: `engineer.py`, `classify.py`, `__init__.py`; test `backend/tests/verification/test_verification_engineer.py` — **11 TDD tests**; no contracts modified
- `verify(worktree, baseline, checks, toggles, attempts) -> VerificationOutput` (`app.verification.verify`); `worktree: Worktree|str|Path`
- Run checks on target; **clean `uv sync`** env (guarded; `uv-sync-failed` warning, not silent); skipped≠failed
- **classification** `migration_caused|pre_existing|flaky|unrelated` (`app.verification.classify_failure`); order unrelated→pre_existing→flaky→migration_caused; `baseline_failed` kinds; **only migration_caused blocks + consumes budget**; `passed = no migration_caused AND not originals_modified`
- **flaky re-run once** (re-run only non-pre-existing failed kinds; passes→flaky; not counted; not blocking)
- **regressions vs baseline**; `pre_existing` (not counted/blocking); `failure_analysis` root_cause+suggested_fix; `attempts+1`
- **originals byte-identical re-check**: `original_tests_hash` current; git-aware originals at worktree base commit byte-identical + not deleted; **added NEW tests not counted**; `originals-modified` warning + `unrelated`; total-hash fallback; `original_tests_hash` output; `app.checks.original_tests_hash` added
- `uv run pytest -q` → **297 passed**; `ruff check` clean; format-clean `app/verification`+`app/checks`+`tests/verification`

**Next task: Task 14 — Retry controller + best-attempt + needs-manual-review**
- Files: Create `backend/app/retry/*`; test `backend/tests/retry/test_retry.py`
- Interfaces: `RetryController` per-stage **N=2** configurable; counts only migration-caused; incremental; per-attempt commits; snapshot before; **keep best-verified attempt**; `score(attempt)`; `analyze→feedback→migration`; exhausted→**`needs-manual-review`** + best attempt + full report + attempts log + recommended manual fixes; status never `success`; `extend_budget`; `human re-trigger`. **Review Focus #4.**
- Consumes Task 12 `apply`, Task 13 `VerificationOutput`, Task 4 gitwork snapshot/restore/commit_attempt. **Review Focus #4 test.**

---

## Completed tasks (Tasks 1–13)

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
| 12 Migration Engineer (apply + per-attempt commit + add-tests + byte-identical originals) | 55f7edf + 9ecd0d1 | complete, review clean (1 fix round) |
| 13 Verification Engineer (checks + classification + regressions + flaky + failure analysis) | (this commit) | complete |

**Spec:** `docs/spec.md` (locked); **Plan:** `docs/plan.md`; **progress ledger:** `docs/handoff.md` (+ rulings in `docs/plan.md`); no `.superpowers`. **Execution method:** `subagent-driven-development` / `executing-plans`.

---

## Key existing interfaces (Tasks 1–13, consumed by Task 14+)

- `backend/app/config.py` — `Settings`; `create_app(settings) -> FastAPI`
- `backend/app/contracts/*.py` — Pydantic v2 StrictModel (`RepoAnalystOutput`, `Usage`, `DynamicUsage`, `Confidence`, `UsageKind`, `CheckResult`, `FailureClass`, `FailureAnalysis`, `CheckToggles`, `RunStatus`, `ReleaseResearchOutput`, `BreakingChange`, `Citation`, `Direction`, `ImpactAnalystOutput`, `ImpactEntry`, `Severity`, `WarningLabel`, `RunState`, `AppliedChange`, `MigrationEngineerOutput`, `VerificationOutput`, `Evidence`, `CheckKind`, `FailureClass` extra=forbid)
- `backend/app/db/*` — `RunStore` async; `backend/app/artifacts.py` — `Artifacts`
- `backend/app/gitwork/*` — `validate_repo`, `create_worktree`, `original_tree_untouched`, `cleanup`, `snapshot`, `restore`, `commit_attempt`, `gitcmd` (exported); `Worktree`, `Snapshot`, `RestoreResult`
- `backend/app/uv/*` — `read_current_version`, `list_dependencies`, `list_available_versions`, `upgrade_package`, `sync`, `preserve_pin_policy`, `preserve_python`, `run`
- `backend/app/versions/*` — `inspect_repo`, `list_libraries`, `current_version`, `available_versions`, `validate_manual_target`, `direction`, `SelectionConfirmation`, `check_already_at_target`
- `backend/app/checks/*` — `discover_checks`, `conditional_toggles`, `run_checks`, `capture_baseline`, `Baseline{results,pre_existing,original_tests_hash}`, `original_tests_hash`(field)/`_hash_test_files`
- `backend/app/analysis/*` — `analyze_repo(worktree, dep) -> RepoAnalystOutput`
- `backend/app/apidiff/*` — `public_api`, `diff_api`, `download_version`, `APISnapshot`, `APIDiff` (source="mechanical"; offline flagged `mechanical=None`)
- `backend/app/research/*` — `research(dep, from_version, to_version, direction) -> ReleaseResearchOutput`
- `backend/app/impact/*` — `analyze_impact(research, repo) -> ImpactAnalystOutput`
- `backend/app/migration/*` — `apply(plan, worktree, retry_feedback=None) -> MigrationEngineerOutput`; `MigrationPlan`, `PlannedChange`, `NewTestFile`; `PlanError`, `MigrationError`; `ORIGINAL_TESTS_PROTECTED`, `ADD_TESTS_WARNING_KIND`, `TEST_NAME_PATTERNS`
- `backend/app/verification/*` — `verify(worktree, baseline, checks, toggles, attempts) -> VerificationOutput`; `classify_failure`; `worktree: Worktree|str|Path`; clean `uv sync` env; classification migration_caused|pre_existing|flaky|unrelated; only migration_caused (+originals-modified) blocks; flaky re-run once; originals byte-identical re-check (git-aware; added new tests allowed); `original_tests_hash`; regressions_vs_baseline; pre_existing; failure_analysis; `app.checks.original_tests_hash`

---

## Build / test commands (run from `backend/`)

```
uv sync                    # install deps (Py3.15)
uv run pytest -q           # currently 297 passed
uv run ruff check .        # lint (clean)
uv run ruff format --check app/  # format (2 pre-existing files unformatted; my files clean)
```

Frontend (from `frontend/`): `npm install`; `tsc -b && eslint && vite build` (PASS at baseline).

---

## Deferred / minor items (do not block Task 14)

- 17 pre-existing `langsmith` DeprecationWarnings (not ours; no filter added)
- `llm_api_key` in `Settings.__repr__` — `field(repr=False)`; fold into Task 22 secrets hardening
- `from_env()` redundant on `Settings`; `anyio` unused directly
- Task 4 minors: `except GitError, OSError:` PEP-758; `_subcommand` bypass; branch base not sha-pinned; artifacts_root inside repo
- Task 5 minors: on failed `uv lock`, rollback is caller's T4 `restore`; unrelated-package guard lock-version-level not hash-level; `sync` recreates `.venv`
- Task 11 deferred minors (not blocking): proposed_fix wording for matching-unresolved; prose rename vs mechanical `added` conflict; symbol-less breaking change no-usage gate; `usage_mapped_or_no_usage` computed; `citation_ok` memory-kind reject; mechanical `changed_defaults`/`deprecated` in fix text; unreachable empty-fix branch
- Task 12 deferred minors (not blocking): symlinked original test in base refused (fails closed); 2N `git hash-object` subprocesses per attempt; exception `.restore` untyped; disabled add-tests wording calls invalid payloads 'planned test file(s)'; `worktree.commit or "HEAD"` fallback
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
3. `cd backend && uv run pytest -q` → expect **297 passed**
4. Start Task 14 (per `docs/plan.md` Task 14): **subagent-driven-development**; write failing test in `backend/tests/retry/test_retry.py`, implement `backend/app/retry/*`, TDD, commit
5. **Update `docs/plan.md` + rewrite `docs/handoff.md` after each major task/commit**; append completion `Task <N>: complete (commits <base7>..<head7>, review clean)`. See `docs/AGENTS.md`. No `.superpowers` workspace.
