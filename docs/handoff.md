# Handoff — UpgradePilot (main repo `dev`)

**Repo:** `/home/satvik/Code/upgrade-pilot`
**Branch:** `dev`
**HEAD:** Task 20 `18f8c5c` (code `e42ba8d`, docs `18f8c5c`) + Task 19 `294dad7` + Task 18 `ae96f6a` + final-review fix pass `caca22a`; clean tree
**Status:** Tasks 1–22 complete + final-review fix pass (**backend 475 passed**; frontend **35 vitest** + `npm run build`; `uv run ruff check .` clean; `uv run ruff format --check` clean; frontend `npm run build` passes; offline; no contracts modified; no remote ops). `app.artifacts`/`app.db.store` ruff-format applied.
- Clean tree; no untracked scratch. No `.superpowers`/`.worktrees`/`.ruff_cache`. **`docs/` is the central board.**

### Task 16 review round 1 — fixes (review clean)
#1 `app.llm.scrub.scrub_messages`/`scrub_message` scrub **prompts/input** for `complete`/`complete_sync`/`structured`, preserving `BaseMessage` type/role + kwargs; no secret reaches model. #2 `structured` Pydantic output **scrubbed + `scrub_identity` + re-validated** (`model_dump(mode="json")`→scrub→`model_validate`); no secret/model identity. #3 `RedactFilter` scrubs **`record.exc_info`** (render+scrub traceback, clear `exc_info`) + `exc_text`. #4 per-agent merge **only-set-fields** + `provider=None` inherits base (no provider reset); **no caller mutation** (`dataclasses.replace`); no cross-request bleed. #5 `extra` **can't override key** + secret-ish keys stripped; always explicit non-empty `not-needed`; no vendor env. #6 `max_tokens` **optional**, relied on at **invocation + model**, **not** `with_structured_output` kwarg; verified real `ChatOpenAI` shape. #7 plain-string messages → **`HumanMessage`** (not `AIMessage`). Fixed `resolve_api_key` docstring. Re-TDD: failing `test_r1_*` first → `uv run pytest -q` **399 passed**; `uv run ruff check .` + `ruff format --check` clean. No contracts/spec.
- Tracked docs: `docs/spec.md` (locked), `docs/plan.md`, `docs/handoff.md`, `docs/AGENTS.md`. See `docs/AGENTS.md`.

---

## Where it was left off

## Task 16: LLM layer (provider-independent BYOK) — COMPLETE
- `backend/app/llm/*`: `__init__.py`, `factory.py`, `provider.py`, `config.py`, `retry.py`, `tokens.py`, `scrub.py`, `registry.py`, `redact.py`, `fake.py`, `structured.py`, `injection.py`, `middleware.py`; test `backend/tests/llm/test_llm.py` (**48 TDD tests**; written failing-first). No contracts modified; spec not edited; no `app.graphs`; `app.graph` kept (vendor-free `__init__`, Task 17 not built).
- **3-tier `app.llm.factory.build_chat_model` -> langchain_core `BaseChatModel`**: native `ChatOpenAI`/`ChatAnthropic`/`ChatGoogleGenerativeAI` (no custom `base_url`) → universal OpenAI-compatible `ChatOpenAI(base_url=..., api_key=...)` → `.with_fallbacks`. `ChatModel=BaseChatModel`. **ALL provider instantiation in `app.llm.factory`**; core vendor-free; vendor pkgs optional `native` extra, lazy + `ImportError`-guarded. `uv add --optional native` + `uv sync --extra native` **succeeded**; locked `native`; **offline green** w/o vendor (verified vendor-blocked import).
- **Per-request BYOK, zero global keys**: `ProviderConfig`; `api_key` request-only; **no `Settings.llm_api_key`**; never reads `OPENAI_API_KEY`/`ANTHROPIC_API_KEY`/`GOOGLE_API_KEY`/`LLM_API_KEY`/vendor-native env; explicit key always passed; `api_key="not-needed"`; non-secret `LLM_PROVIDER`/`LLM_MODEL`/`LLM_BASE_URL` + `LLM_MODEL_<AGENT>`; `ProviderConfig.from_settings`. `app.config` minimal change: removed `llm_api_key`.
- **Per-request isolation**: `config["configurable"]["llm"]`; FastAPI `Depends` `app.llm.injection.get_llm`; `build_runnable_config`; no model/key in `State`, **not persisted** (we inject only `llm`+`thread_id`; NOTE LangGraph copies extra `configurable` keys into persisted `metadata` — never add `api_key` to `configurable`); per-agent override; concurrent users no leak.
- **structured(output_schema, messages, *, model=...)**; `method="function_calling"`/`"json_mode"`, **not** strict `json_schema` on custom endpoints; `complete`; retry/backoff; **token caps** `max_tokens`; **secrets `scrub`**; header **redaction** `Authorization`/`X-Api-Key`; **ASGI `RedactKeysMiddleware`/`RedactSensitiveHeadersMiddleware`** + `RedactFilter` scrubbed tracebacks; nothing secret on disk; **no model identity leakage** (text-only, metadata dropped, `scrub_identity`).
- **base_url normalization**: trim, strip `/`, `/v1`, `/v1` compatible. **`FakeChatModel`** deterministic offline. **cached offline `ModelRegistry`** (OpenRouter `/api/v1/models`/Models.dev; disk+mem cache; offline fallback; arbitrary custom id; no secrets).
- `uv run pytest -q` → **390 passed**; `uv run ruff check .` clean; `uv run ruff format` applied (only my files + `uv run ruff format` repo-wide + committed); offline full suite; `docs/plan.md` Task16 + ruling. No contracts modified; no push/merge/rewrite. **Ruling applied:** `app.llm.factory` vendor-isolated; `app.graph` vendor-agnostic; native `not-needed` dummy + always-explicit key to block provider env fallback; LangGraph `metadata` persistence caveat.

---


---

## Task 17: Supervisor LangGraph + checkpoint + bounded loops + parallel — COMPLETE (commit `f5a0520`)
- `backend/app/graph/`: `graph.py` (`build_graph(...)->CompiledGraph`), `state.py` (`GraphState(RunState)` subclass + graph-only channels; **locked contracts NOT modified**; JSON-serializable; no model/key), `nodes.py`, `planning.py`, `_util.py`, vendor-free `__init__`; test `backend/tests/graph/test_graph.py` (**15 TDD tests**). **421 passed**; `ruff check`+`format` clean; frontend build passes.
- **Order (spec §3)**: `validate`→`baseline`→`supervisor`→**parallel** `research`∥`repo_analysis`→`impact`→`sufficient_evidence`→[`request_more_evidence`→`supervisor`]→`generate_migration_plan`→`pre_existing`(separate modal; skipped when none)→**GATE1**→`migration`→`verification`→tests?→[`analyze_failures`→`migration`]→[`needs_manual_review`→`report`]→**GATE2**→`report`→END; `cancelled`→END. **Vendor-free**; per-request LLM at `config["configurable"]["llm"]` (Task16), never in state/persisted; no key.
- **Sufficient Evidence?** N=2 `evidence_loop_budget`; `request_more_evidence`→`supervisor`; `research|rescan|re-analyze|clarify`; gaps flagged; unresolved→gap; user can attest; never silently `sufficient`; bound `evidence_at_bound` `proceed-with-flagged-gaps`(default+`evidence-bound-reached` warning; `sufficient=False`)|`needs-manual-review`.
- **Retry (Task14)**: reuse `app.retry.migration_caused_count`/`score`/`build_feedback`/`RetryAttempt`/`RetryResult`; per-stage N=2 `retry_budget`; only `migration_caused` consumes; `mc==0` no-retry+not-success; flaky re-run once (Task13); no per-retry gate; incremental; per-attempt commits (Task12); keep best-verified; exhausted→`needs-manual-review` never `success`; `analyze_failures`(=Verification Engineer)→feedback→migration; `recommended_manual_fixes`. **Ruling:** explicit LangGraph retry edges reuse Task-14 primitives instead of nesting `RetryController.run` (separate migration+verification agent nodes); identical bounded semantics; Task14 unmodified.
- **Gates**: `interrupt`+`Command(resume=...)`; `gate1`(pre-migration)/`gate2`(post-patch after verification) + **separate pre-existing modal**(`abort`→cancelled/`proceed`→continue+`proceed_with_pre_existing`); decision normalization (`approve`/`reject`,`approve:false`→reject,`abort`→cancelled); reject→`cancelled`; two gates only; no per-retry.
- **Checkpointing**: LangGraph checkpointer default `MemorySaver` (injectable) + `interrupt` resume; **Task3 `RunStore.save_checkpoint` per-node** when `store` passed; **no `langgraph-checkpoint-sqlite`** (not installed; no new dep); `app.db` unchanged. **cancelled** no artifacts. **report**→Task15 `app.artifacts_out.emit_artifacts`→`success`/`success-with-warnings`/`needs-manual-review`; `proceed_with_pre_existing`→`success-with-warnings`; `c_strict`; persistent `WarningLabel`; `git format-patch`+`.patch`; evidence.json+migration-report.md; originals byte-identical; also on needs-manual-review.
- **Generate Migration Plan**: honest mechanical default `app.graph.planning.generate_migration_plan`→empty-`changes` `MigrationPlan` (no fabricated before→after; no LLM-memory-as-evidence); concrete edits injected `plan_fn`. **Migration Engineer**: `app.migration.apply`(Task12)+optional `upgrade_fn`(`app.uv.upgrade_package` Task5; default None; committed `uv.lock`); uv-bump failure→migration-caused (never silently green). **Verification** `app.verification.verify`(Task13). **Baseline** `app.checks.capture_baseline`. **Worktree** `app.gitwork.validate_repo`+`create_worktree`. All collaborators injectable; real Task4/5/7/8/9/10/11/12/13/15 defaults. 
- **`app.llm`(Task16)** consumed, not modified; nothing persisted secret; no vendor. `app.retry`/`app.migration`/`app.verification`/`app.artifacts_out`/`app.gitwork`/`app.uv`/`app.checks`/`app.research`/`app.analysis`/`app.impact`/`app.contracts` untouched; **no contracts added**; `app.graph` vendor-free `__init__` extended. 
**Ruling (Task 17):** see `docs/plan.md`. **Cost if wrong:** explicit-edge retry duplicates Task-14 loop rather than `RetryController.run`; `MemorySaver` not durable cross-process without `RunStore`; no-LLM default planner empty changes; real-uv migration path deferred to Task 23 e2e; pre-existing modal ordering before GATE1 (spec-consistent); `evidence_at_bound` default `proceed-with-flagged-gaps`. 
**Task 17: complete (commits 321d141..f5a0520 + fix round 94e0876, review clean)**
**Task 17 fix round 1/5** (separate reviewer `ses_dc8a6261dffeH8aHLgnVJnwtAA`): C1 clamp NMR; C2 safe-default reject/abort; C3 apply_fn→migration-caused; I1 retry_budget; I2 c_strict/add_tests; I3 drop commit_fn; I4 merge warnings; I5 check-discovery; I8 unresolved; I9 latest uv_failed; +7 tests; **421 passed**; ruff clean. Noted not fully implemented: I6 request-type routing, I7 evidence_attested no-op, C3-full restore/repair, I10 no-op/uv-bump honesty, extend/re-trigger (Task19), M9 msgpack, ERROR not produced. `f5a0520..94e0876`.

**Last completed task: Task 22 — Secrets scrubbing + safe env (`app.secrets` standalone `scrub` + `safe_subprocess_env`; JSON-aware; `.env`/`*_KEY`/`*_TOKEN`/`*_SECRET`/passwords/provider-tokens/connection-strings; applied LLM prompts + artifacts + logs (`add_redaction_middleware` wired); no secrets on disk artifacts; `.patch` integrity preserved; scoped fail-closed subprocess env all 5 sites; scrubbed errors + `append_event`; no contracts; TDD; backend 475 + ruff clean).**

**Last completed task: Task 21 — Frontend run view + SSE + gates + pre-existing modal + warning label + per-change evidence + patch download (`frontend/src/RunView.tsx` + `WarningLabel` + `GateModal`/`PreExistingModal`/`EvidenceList`; `app.api.connectEvents` SSE `follow=true`; gate1/gate2 approve/reject→`POST /runs/{id}/approvals`; pre-existing abort/proceed→`POST /runs/{id}/pre-existing`; cancel; patch `GET /runs/{id}/patch` download; always-on persistent warning; `needs-manual-review`; additive read-only `GET /runs/{id}/evidence` (path-confined, `Evidence`-validated, non-silent 404/422); no locked contracts; TDD; backend 463 + frontend 35 + build + ruff clean).**

**Last completed task: Task 19 — HTTP API + SSE + artifacts + cancel + retry controls (`app.api`; POST /repos/inspect; GET /repos/{id}/libraries; GET /libraries/{dep}/versions; GET /libraries/{dep}/current; POST /runs +confirm_direction +toggles; GET /runs; GET /runs/{id}; GET /runs/{id}/events SSE; POST /runs/{id}/approvals; POST /runs/{id}/pre-existing; POST /runs/{id}/cancel; POST /runs/{id}/retry; GET /runs/{id}/artifacts; GET /runs/{id}/patch; background job; one active per repo; `app.db` `_op_lock`; 9 TDD tests).**

**Last completed task: Task 18 — Gate mechanics + persisted approvals + pre-existing modal + cancel + resume (`app.gates`; `Approval{gate,decision,user,timestamp,notes}`; `request_gate`; `approve`/`reject` persisted; no timeout; reject→cancelled; pre-existing abort→cancelled/proceed→continue; two gates only + separate modal; no per-retry; checkpoint resume; 22 TDD tests).**

**Last completed task: Task 12 — Migration Engineer (apply + per-attempt commit + add-tests + byte-identical originals)** (commits `55f7edf` + fix `9ecd0d1`, base `b7f8bd4`)
- `backend/app/migration/*`: `engineer.py`, `models.py`, `errors.py`, `__init__.py`; test `backend/tests/migration/test_migration_engineer.py` — **32 TDD tests** (+fix-round); subagent-driven TDD, reviewed (spec ✅ + quality approved after 1 fix round; deferred minors listed below)
- `apply(plan, worktree, retry_feedback=None) -> MigrationEngineerOutput`; `plan` = `MigrationPlan{changes, tests_to_add, add_tests}` (app.migration; NOT a locked contract); `PlannedChange{file,before,after,why,breaking_change_id,citation}`; `NewTestFile{path,content}`; `worktree` = gitwork `Worktree`; `retry_feedback: str|None` recorded in commit+notes (no mechanical effect; no LLM in slice)
- Mechanical exact-substring `before`→`after` once; reject empty/no-op/missing-`before`; worktree-path confinement (reject absolute/`..`/NUL/`.git` anywhere/symlink escape); CRLF-preserving; multiple-match `multiple-matches` warning
- **Per-attempt commit**: `snapshot()` before → mutate → `_verify_original_tests()` → `commit_attempt()`; return sha in `commits`; ONE local commit per successful attempt; empty plan → empty commit + `empty-plan`; any failure `restore(force=True)` + re-raise + attach `RestoreResult` (`.restore`, note); no push/merge/history-rewrite
- **Originals byte-identical (hard check)**: original tests = pre-existing `test_*.py`/`*_test.py` at **base commit** (`git ls-tree` + blob-sha, not working tree); prove attempt-start==base before edits; verify byte-identical + present after; reject original test as edit target; reject any test-named file as edit target; reject deletion; refuse pre-modified-and-committed original; `original_tree_untouched(repo)` + `original-tree-modified` warning (not suppressed if already dirty, states before/after); **no silent anything**
- **add-tests toggle**: only NEW test files (test pattern; no overwrite; confined; only when `add_tests`; `tests_added[]`; flagged in `notes` + `WarningLabel` `add-tests`); disabled → skip + `add-tests-skipped` warning + note, don't validate disabled payload; duplicates rejected; `retry_feedback`, flag, skips, original-test verification, snapshot/commit sha in `notes`
- `gitcmd` now exported from `app.gitwork` `__all__`; no contracts modified; no LLM; local only
- `uv run pytest -q` → **307 passed**; `uv run ruff check .` clean; `uv run ruff format`-clean on `app/migration` + `tests/migration`

**Last completed task: Task 14 — Retry controller + best-attempt + needs-manual-review**
- `backend/app/retry/*`: `controller.py`, `__init__.py`; test `backend/tests/retry/test_retry.py` — **10 TDD tests**; no contracts modified
- `RetryController(n=2)` per-stage; `run(attempt_fn, initial_feedback=None, *, worktree=None, snapshot_fn=None) -> RetryResult`; `attempt_fn(feedback)->RetryAttempt`
- **only migration_caused consumes budget**; pre_existing/flaky/unrelated don't; **N=2 retries + initial**; `attempts_used`; `n=0` no retries
- **snapshot before** attempt (app.gitwork.snapshot; recorded); per-attempt commits retained; incremental; `app.migration.apply(...,retry_feedback)` + `app.verification.verify` (Analyze Failures = Verification Engineer); **analyze→feedback→migration** `build_feedback`→next attempt; `app.gitwork.restore` available
- **keep best-verified attempt** `score` (passed +1000, −mc−regressions); full attempts_log; `RetryResult.status`; exhausted/not-passing→**needs-manual-review** **never success**; recommended_manual_fixes
- **`extend_budget(extra)`**; **`retrigger`** human re-trigger; `RunStatus`
- `uv run pytest -q` → **307 passed**; `ruff check` clean; format-clean `app/retry`+`tests/retry`

**Last completed task: Task 15 — Evidence + artifacts + patch + report + warnings**
- `backend/app/evidence/*`, `backend/app/artifacts_out/*`; test `backend/tests/evidence/test_artifacts.py` (35 TDD tests); no contracts modified; **307 + 35 = 342 passed**; `ruff check` clean; `ruff format`-clean on new files; review clean (1 fix round + scoped round 2)
- `app.evidence.build_evidence(applied_changes, *, breaking_changes=None, usages=None, verification=None, tests_added=None, confidence=None, verification_result=None, needs_manual_review=False, retry_status=None, ...)->list[Evidence]`; `app.evidence.determine_status(...)->RunStatus` Q11.1; `app.evidence.originals_proof(...)->dict`; `app.evidence.warning_label` + `persistent_warning`
- `app.artifacts_out.emit_artifacts(worktree, *, evidence|applied_changes, verification, retry, migration, commits, tests_added, warnings, unresolved, pre_existing, recommended_manual_fixes, needs_manual_review, retry_status, c_strict, proceed_with_pre_existing, base, run_id, artifacts, artifacts_root, commit=True, ...)->EmitResult`; `EmitResult{status,evidence,evidence_json_path,report_path,patch_path,format_patch_dir,warnings,originals_proof,commits,sidecar_dir,output_layout}`
- committed `evidence.json`+`migration-report.md` + sidecar `app.artifacts.Artifacts` `<artifacts_root>/<run_id>/`; `git format-patch <base>..HEAD -o` + plain `.patch` sidecar after artifacts commit; per-attempt retained; patch applies cleanly to base; originals byte-identical + original checkout untouched re-checked (pre + post-commit); `success`/`success-with-warnings`/`needs-manual-review`/`cancelled`; Q11 pre-existing abort→cancelled / proceed→success-with-warnings; honest originals proof (`git ls-tree`/`git show` failure not silent); c-strict `CheckToggles.c_strict`
- `app.retry.RetryStatus = RunStatus` alias (no new vocabulary)

**Task 15 ledger:** `Task 15: complete (commits a7ac791..d179d0f, review clean)`. `Task 15: fix round 1/5 (3 addressed; Q11 abort→cancelled; honest originals proof on git error; post-commit originals folded into status/proof/report; commits 0e180a8..53bae98)`. `Task 15: fix round 2/5 (1 addressed; strengthen unreadable-blob originals test; ledger cleanup; commit 53bae98..d179d0f)`. Minors deferred (see above).

---

## Completed tasks (Tasks 1–15)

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
| 13 Verification Engineer (checks + classification + regressions + flaky + failure analysis) | 90a1bee | complete |
| 14 Retry controller + best-attempt + needs-manual-review | a7ac791 | complete |
| 15 Evidence + artifacts + patch + report + warnings | a7ac791..d179d0f | complete, review clean (1 fix round + scoped round 2) |

**Spec:** `docs/spec.md` (locked); **Plan:** `docs/plan.md`; **progress ledger:** `docs/handoff.md` (+ rulings in `docs/plan.md`); no `.superpowers`. **Execution method:** `subagent-driven-development` / `executing-plans`.

---

## Key existing interfaces (Tasks 1–14, consumed by Task 15+)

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
- `backend/app/retry/*` — `RetryController` (per-stage N=2 `n`, `extend_budget`, `retrigger`); `run(attempt_fn, initial_feedback=None, *, worktree=None, snapshot_fn=None)->RetryResult`; `RetryAttempt`, `RetryResult`; `score(attempt)`; `migration_caused_count`; `build_feedback`; only migration-caused consumes budget; snapshot before attempt; per-attempt commits retained; keep best-verified; exhausted→needs-manual-review (never success); status never success for exhausted; wiring `app.migration.apply`+`app.verification.verify`+`app.gitwork`; `app.gitwork.restore` available
- `backend/app/verification/*` — `verify(worktree, baseline, checks, toggles, attempts) -> VerificationOutput`; `classify_failure`; `worktree: Worktree|str|Path`; clean `uv sync` env; classification migration_caused|pre_existing|flaky|unrelated; only migration_caused (+originals-modified) blocks; flaky re-run once; originals byte-identical re-check (git-aware; added new tests allowed); `original_tests_hash`; regressions_vs_baseline; pre_existing; failure_analysis; `app.checks.original_tests_hash`
- `backend/app/evidence/*` (Task 15) — `build_evidence(applied_changes, ...) -> list[Evidence]`; `determine_status(verification, *, retry_status, c_strict, originals_intact, proceed_with_pre_existing, ...) -> RunStatus`; `originals_proof(...) -> dict`; `warning_label` + `persistent_warning`; no contracts modified
- `backend/app/artifacts_out/*` (Task 15) — `emit_artifacts(worktree, *, verification, retry, migration, ..., c_strict, proceed_with_pre_existing, base, run_id, artifacts_root, commit=True, ...) -> EmitResult`; committed `evidence.json`+`migration-report.md` + sidecar `<artifacts_root>/<run_id>/`; `git format-patch` + plain `.patch`; patch applies to base; per-attempt retained; consumes Task12/13/14 + `app.artifacts` + `app.gitwork`; `app.retry.RetryStatus = RunStatus`

---

## Build / test commands (run from `backend/`)

```
uv sync                    # install deps (Py3.15)
uv run pytest -q           # currently 307 passed
uv run ruff check .        # lint (clean)
uv run ruff format --check app/  # format (2 pre-existing files unformatted; my files clean)
```

Frontend (from `frontend/`): `npm install`; `tsc -b && eslint && vite build` (PASS at baseline).

---

## Deferred / minor items (do not block Task 16)

### Task 15 deferred minors (not blocking)
- `original_tests_hash_baseline/current` SHA-256 over only-originals temp dirs, not full-tree `app.checks.original_tests_hash(root)`; `originals_modified`/`originals_byte_identical` authoritative; full-tree hash callable directly
- `original_suite_green_after` default None; under c-strict `is not True`→needs-manual-review; `emit_artifacts` computes honestly; direct `determine_status` callers must pass it
- `**_: Any` on `emit_artifacts`/`build_evidence`/`originals_proof` swallows unknown kwargs (forward-compat; no silent signals lost—real ones propagated); `original_suite_green_after` passed to `emit_artifacts` is swallowed (computed internally)
- `_match_usage` matches on file only, not symbol; `unresolved` relies on `Usage.unresolved`; `nmr` per-change `verification_result`=`failed` not `needs-manual-review`; `attempts_log_retained` bool (attempts-log contents not re-emitted; per-attempt commits are); `nmr` not merged into `nmr_final`
- `originals_proof` plain `dict` not pinned contract; `originals_intact` added; `artifacts_commit` comma-joined
- ordering: `needs-manual-review` checked before `cancelled`; final post-commit re-check not re-folded after 2nd artifacts commit (provably can't affect originals); committed vs sidecar `migration-report.md` `commits` tail differs (evidence.json bytes equal)
- `RetryStatus = RunStatus` alias; `cancelled` produced for pre-existing-abort; upstream Task-18 gate-reject→cancelled separate; `error` not produced here

### Pre-existing (unchanged)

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
3. `cd backend && uv run pytest -q` → expect **475 passed**; frontend `npm test` → **35**; `npm run build`
4. Tasks 1–22 complete; next per `docs/plan.md`: **Task 23 — End-to-end on fixture uv repos** (and Task 24 docs); TDD; commit
5. **Update `docs/plan.md` + rewrite `docs/handoff.md` after each major task/commit**; append completion `Task <N>: complete (commits <base7>..<head7>, review clean)`. See `docs/AGENTS.md`. No `.superpowers` workspace.


**Task 16: complete (commits c2e46eb..97b8a58, review clean)**
**Task 18: complete (commits 4a53ef1..ae96f6a, review clean)**
**Task 19: complete (commits 294dad7..294dad7, review clean)**
**Final review fix pass: C1/C2/I1/I2 + M1/M7 fixed (commits 2846316..caca22a); 459 passed; ruff clean**

**Task 20: complete (commits 7950921..e42ba8d, review clean)**
**Task 21: complete (commits e977e61..f86a8b0, review clean)**
**Task 22: complete (commits 49bb2b8..8ce0d42, review clean)**
