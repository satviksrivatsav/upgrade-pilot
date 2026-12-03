# UpgradePilot Implementation Plan

> **Progress:** Tasks 1–24 complete (see `docs/handoff.md`); Task 24 docs-only. Updated after every major task.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Build UpgradePilot: a standalone FastAPI+React service that upgrades/downgrades one dependency in a local Python `uv` project in an isolated git worktree, verifies no regressions, and outputs a reviewable git patch + verification report with per-change evidence and two human-approval gates.

**Architecture:** LangGraph supervisor orchestrates 5 typed agents (Release Researcher ∥ Repository Analyst → Impact Analyst → Migration Engineer → Verification Engineer) with checkpointing, bounded loops, and pause/resume gates; worktree isolation + `uv` rebuild; SQLite run store + disk artifacts; provider-agnostic LLM; sequenced as independently-testable vertical slices.

**Tech Stack:** Python 3.15, FastAPI, Pydantic v2, SQLAlchemy 2 (async) + aiosqlite, LangGraph, httpx, uvicorn; `uv`; pytest + pytest-asyncio; ruff; React 19 + TypeScript + Vite; SSE.

**Spec:** `docs/spec.md` (locked). **Progress ledger / context passing:** `docs/handoff.md` (updated after every major task); no `.superpowers` workspace.

## Global Constraints

- **Service** in `upgrade-pilot/`; build on stock FastAPI + React scaffold; **Python 3.15**; backend package `backend.app`; `uv`-managed.
- **Scope**: one dependency per run; **local repo only**; **Python `uv` projects**; **no clone URLs**; **no remote ops**; **no push/merge/PR**; **stop at reviewable git patch**.
- **Upgrade *and* downgrade**; **confirmation modal labels upgrade vs. downgrade**.
- **Pipeline exact order** per spec §3; **parallel** Release Researcher ∥ Repository Analyst; **Sufficient Evidence?** bounded **N=2**; **two gates**: pre-migration report + post-patch; **+ pre-existing-failures modal**; reject→`cancelled`; **no per-retry gate**.
- **Retry**: **N=2 per verification stage**, configurable; `Analyze Failures`=Verification Engineer; **only migration-caused** consumes budget; flaky re-run once; auto retries; incremental; **commit per attempt**; keep **best-verified**; exhausted→**`needs-manual-review`** never `success`.
- **Statuses**: `success` | `success-with-warnings` | `needs-manual-review` | `cancelled` | error.
- **Verification**: **original test suite byte-identical**; **existing tests never modified/deleted**; **pass on target**; **no regressions vs. baseline**; baseline-green stays green; pre-existing listed + warning + **not blocking** + **not counted as regression**; **`success-with-warnings`**; **toggle c-strict original-suite-green-after**; **toggle add-tests** (add **new** test files only, migration-caused, flagged, needs runner on); **checks auto-discovered; conditional toggles only for detected tools**; pytest + mypy/pyright + ruff + lint/format **run if present, skipped if absent**; **clean `uv sync`** env.
- **Q11 responsibility**: accurate reporting; never hidden/disclaimed; **persistent warning label**; **pre-existing-failures modal**; abort→cancel / proceed→continue.
- **Q7**: **AST + symbol resolution + text sweep**; **unresolved/dynamic surfaced with confidence; never silently skipped; user decides; counts as gap**; false positives flagged.
- **Knowledge**: official guide + changelog + release notes **+ mechanical API diff cross-check**; mechanical+verification outrank prose; conflicts surfaced; no-official-guide fallback; **no LLM-memory-as-evidence**; **citations** `{url_or_path,kind,version,snippet,accessed_at}`.
- **Sufficiency**: cited source + version range + diff + mapped usages + proposed fix + verification plan; Impact Analyst judges; separate from verification.
- **Evidence per change**: `{breaking_change,citation,usage,confidence,before→after,why_safe,tests_added,verification_result}`; **evidence.json + migration-report.md**; branch + sidecar; also on `needs-manual-review`.
- **Patch**: worktree branch; **`git format-patch` + `.patch`**; **`migration-report.md`+`evidence.json`**; per-attempt commits retained; originals byte-identical proven; warning label.
- **Git safety**: `git worktree` off **`main`**; **clean main** required; no push/merge/history-rewrite; original tree untouched; branch `upgrade-pilot/<dep>-<from>-to-<to>-<runid>`; per-repo lock; keep for review; cleanup on request; **no remote fetch** unless configured.
- **uv**: `uv sync`; **upgrade only named dep** (`uv lock --upgrade-package X`); **don't re-resolve unrelated**; preserve `requires-python`/`.python-version`; preserve pin policy; regenerate+commit `uv.lock`; verify versions installed; project index; root member + chosen group; no network beyond install.
- **LLM**: provider-agnostic; env-configured; per-agent override; structured output; retry/backoff; **token caps**; **secrets scrubbing**; no secrets in prompts/artifacts.
- **Service**: **SQLite run store** + disk artifacts + checkpoints + resume; **background job + SSE**; **one active run per repo**; **no auth v1**; persisted approvals no timeout; single-user local.
- **Style**: follow existing scaffold; small focused files; **TDD**; frequent commits; no silent anything.

## Review Focus

The five inputs/failure modes most likely to bite a user; each has a test added to the owning task.

1. **Dirty/non-clean `main`, non-git, non-uv, or `main`-less repo** → reject up front, clear error. (Task 4)
2. **Original test file modified/deleted, or original tests failing on `main`, or baseline-red pre-existing** → byte-identical hard check; pre-existing modal; no-regression not absolute; `success-with-warnings`. (Tasks 7, 12, 13, 14, 18)
3. **Unresolvable/dynamic usage** (`getattr`, `import *`, re-exports, monkeypatch, plugins, generated code, strings) → surfaced w/ confidence, never skipped, counts as gap. (Task 8)
4. **Retry-loop pathologies** (flaky, pre-existing counted, unbounded loop, keeps worsening) → flaky re-run once; only migration-caused counts; per-stage N=2; keep best; `needs-manual-review`. (Tasks 13, 14)
5. **Human gate resume / cancel / pre-existing modal** → pause+resume checkpoint; reject→cancelled; abort→cancelled / proceed→continue. (Tasks 17, 18)

---

### Task 1: Backend test infra, app factory, config, /health

**Files:**
- Create: `backend/app/config.py`, `backend/app/main.py` (modify stub)
- Create: `backend/tests/conftest.py`, `backend/tests/test_health.py`
- Modify: `backend/pyproject.toml`

**Interfaces:**
- Produces: `create_app(settings: Settings) -> FastAPI`; `Settings` (env-loaded; `database_url`, `artifacts_root`, `tmp_root`, LLM env keys, `retry_budget`, `evidence_loop_budget`, `c_strict`, `add_tests`); `app = create_app()`.
- Consumes: existing `app = FastAPI(...)` stub; `/health` returns `{"status":"healthy"}` preserved.

- [x] **Step 1: Write failing test** `test_health`: `client.get("/health").json() == {"status":"healthy"}`; `test_create_app_uses_settings`.
- [x] **Step 2: Run** `uv run pytest backend/tests/test_health.py -v` → FAIL.
- [x] **Step 3: Implement** `Settings`, `create_app`, keep `/health`; add `pytest-asyncio`, `httpx`, `anyio`.
- [x] **Step 4: Run** → PASS. **Step 5: Commit.**

### Task 2: Typed contracts (Pydantic schemas)

**Files:** Create `backend/app/contracts/*.py`; test `backend/tests/contracts/test_contracts.py`

**Interfaces (Produces, used by all later tasks):**
- `Citation{url_or_path, kind, version, snippet, accessed_at}`; `Confidence` enum; `UsageKind`; `Usage{file,line,symbol,kind,confidence,unresolved,snippet}`; `DynamicUsage`; `BreakingChange{id,summary,affected_versions,source,citation,kind}`.
- `ReleaseResearchOutput{dep,from_version,to_version,direction,breaking_changes[],citations[],api_diff,gaps[]}`.
- `RepoAnalystOutput{usages[],reexports[],dynamic_usages[],project_layout,checks_present[]}`.
- `ImpactEntry{breaking_change,usages[],proposed_fix}`; `ImpactAnalystOutput{impact_map[],severity,confidence,sufficient,gaps[]}`.
- `AppliedChange{file,before,after,why,breaking_change_id,citation}`; `MigrationEngineerOutput{applied_changes[],commits[],tests_added[],notes}`.
- `CheckKind`; `CheckResult{kind,tool,passed,skipped,output,duration}`; `FailureClass`(migration_caused|pre_existing|flaky|unrelated); `FailureAnalysis{check,location,root_cause,classification,suggested_fix}`; `VerificationOutput{per_check_results[],passed,failure_analysis[],regressions_vs_baseline,pre_existing[],attempts}`.
- `Evidence{breaking_change,citation,usage,confidence,before_after,why_safe,tests_added,verification_result}`; `RunStatus`; `WarningLabel`; `RunState` (LangGraph state).
- `CheckToggles{pytest,typecheck,static,lint,format}` + `available_checks` + `add_tests`, `c_strict`.

- [x] **Step 1: Write failing test** round-trip JSON + enum values + required fields. **Step 2: Run** FAIL. **Step 3: Implement.** **Step 4: Run** PASS. **Step 5: Commit.**

### Task 3: RunStore persistence + artifacts

**Files:** Create `backend/app/db/*`, `backend/app/artifacts.py`; test `backend/tests/db/test_runstore.py`

**Interfaces:** `RunStore` async: `create_run`, `get`, `update_status`, `append_event`, `save_checkpoint`, `load_checkpoint`, `record_approval`, `list_runs`; `Artifacts` `write_json/write_text/path_for`. SQLite `database_url`; artifacts root per run `<artifacts_root>/<run_id>/`. Originals-byte-identical proof recorded.

- [x] **Step 1: Write failing test** create+update+reload run; checkpoint round-trip; approval recorded. **Step 2:** FAIL. **Step 3: Implement** SQLAlchemy async. **Step 4:** PASS. **Step 5: Commit.**

### Task 4: Git/worktree manager

**Files:** Create `backend/app/gitwork/*`; test `backend/tests/gitwork/test_worktree.py`

**Interfaces:** `validate_repo(path) -> RepoInfo` (is git; has `main`; **clean**; uv-managed; errors); `create_worktree(repo, run_id, dep, from, to, base="main") -> Worktree` (`git worktree add <tmp> -b <branch> main`; branch `upgrade-pilot/<dep>-<from>-to-<to>-<runid>`; **no fetch/push**; per-repo lock); `original_tree_untouched`; `cleanup(run_id)`; `snapshot(worktree)`; `restore(worktree,snapshot)`; `commit_attempt(worktree,msg)`. **Review Focus #1 test.**

- [x] **Step 1: Write failing test** reject dirty repo; reject non-git; reject missing `main`; create worktree off `main`; original tree untouched; no push; cleanup. **Step 2:** FAIL. **Step 3: Implement** via `git` subprocess. **Step 4:** PASS. **Step 5: Commit.**

### Task 5: uv layer

**Files:** Create `backend/app/uv/*`; test `backend/tests/uv/test_uv.py`

**Interfaces:** `read_current_version(worktree, dep) -> str` (pyproject + `uv.lock`; validate match; original installed verified); `list_dependencies(worktree) -> list[Dependency]` (all groups; extras; already-at-target); `list_available_versions(dep, index=None) -> list[str]` (project index; validate manual); `upgrade_package(worktree, dep, target)` (`uv lock --upgrade-package X==target`; **don't re-resolve others**); `sync(worktree)` (`uv sync` clean `.venv`); `preserve_pin_policy`; `preserve_python` (`requires-python`, `.python-version`); `run(worktree, *args)`. 

- [x] **Step 1: Write failing test** on a tiny fixture uv project: read current; list deps; upgrade one pinned pkg; assert `uv.lock` changes only named pkg + python preserved + pin policy preserved; sync. (network-tagged; offline variant mocked). **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 6: Repo inspection, library & version selection, direction

**Files:** Create `backend/app/versions/*`; test `backend/tests/versions/test_selection.py`

**Interfaces:** `inspect_repo(path)`; `list_libraries(path)`; `current_version(path, dep)`; `available_versions(dep)`; `validate_manual_target(dep, version)`; `direction(from,to) -> upgrade|downgrade|same`; `SelectionConfirmation{dep,from,to,direction}`; `check_already_at_target`. **Confirmation modal payload.** 

- [x] **Step 1: Write failing test** library list; current auto-fetched; dropdown list; manual validated; direction upgrade/downgrade/same; reject invalid. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 7: Baseline + checks discovery + conditional toggles

**Files:** Create `backend/app/checks/*`; test `backend/tests/checks/test_checks.py`

**Interfaces:** `discover_checks(worktree) -> checks_present[]` (pytest cfg/tests; `mypy`/`pyright` cfg; `ruff`; lint; format); **run-if-present else skipped**; `conditional_toggles(checks_present)`; `run_checks(worktree, kinds, toggles) -> list[CheckResult]`; `capture_baseline(worktree) -> Baseline{results, pre_existing[], original_tests_hash}`; originals-hash snapshot; `restore baseline`. **Review Focus #2 (baseline-red / original-modified) test.**

- [x] **Step 1: Write failing test** discover present/absent; skipped when absent; conditional toggles; baseline capture; originals-hash; pre-existing recorded; no-regression comparator. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 8: Repository Analyst (AST + symbol resolution + sweep + unresolved)

**Files:** Create `backend/app/analysis/*`; test `backend/tests/analysis/test_repo_analyst.py`

**Interfaces:** `analyze_repo(worktree, dep) -> RepoAnalystOutput`; AST scan; symbol resolution; re-exports; aliases; `from x import *`; text sweep; **unresolved/dynamic** (`getattr`, runtime-built names, monkeypatch, plugins, generated, vendored) flagged `unresolved=True` + confidence; project layout; checks-present (uses Task 7). **Review Focus #3 test.**

- [x] **Step 1: Write failing test** find usages; alias; re-export; `import *`; `getattr`; string-name; monkeypatch; `# type: ignore`; don't match comments/strings as false-positive-only; mark unresolved. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 9: Mechanical API diff

**Files:** Create `backend/app/apidiff/*`; test `backend/tests/apidiff/test_apidiff.py`

**Interfaces:** `download_version(dep, version) -> path`; `public_api(pkg_dir) -> APISnapshot` (modules, exports, signatures, defaults, classes, methods, deprecations); `diff_api(current, target) -> API_Diff{added,removed,changed,deprecated}`; works both directions; source="mechanical". Offline flagged.

- [x] **Step 1: Write failing test** two tiny package versions; assert removed/added/changed-signature/default-change/deprecated; direction. **Step 2:** FAIL. **Step 3: Implement** (AST; no import of target). **Step 4:** PASS. **Step 5: Commit.**

### Task 10: Release Researcher (sources + citations + offline)

**Files:** Create `backend/app/research/*`; test `backend/tests/research/test_release_researcher.py`

**Interfaces:** `research(dep, from_version, to_version, direction) -> ReleaseResearchOutput`; fetch official migration guide + changelog + release notes (web; project repo; PyPI); cache; offline fallback flagged; `citations[]`; `breaking_changes[]` extracted; no-official-guide fallback; mechanical diff merged (Task 9); conflicts surfaced; **LLM proposals verified, not memory**.

- [x] **Step 1: Write failing test** (mocked HTTP) guide+changelog→breaking_changes+citations; no-guide fallback; offline; conflict w/ mechanical flagged. **Step 2:** FAIL. **Step 3: Implement** httpx + parsing. **Step 4:** PASS. **Step 5: Commit.**

### Task 11: Impact Analyst (mapping + sufficiency + gaps)

**Files:** Create `backend/app/impact/*`; test `backend/tests/impact/test_impact_analyst.py`

**Interfaces:** `analyze_impact(research, repo) -> ImpactAnalystOutput`; map breaking-change→usages→proposed_fix; severity; confidence; **`sufficient`** + `gaps` (Q12.1); unresolved→gap; no-usage⇒no-change; suggested fixes; **Impact Analyst judges**. 

- [x] **Step 1: Write failing test** mapped impact; sufficient=true case; gap cases (no citation / no usage mapping / unresolved); severity. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 12: Migration Engineer (apply + per-attempt commit + add-tests + byte-identical originals)

**Files:** Create `backend/app/migration/*`; test `backend/tests/migration/test_migration_engineer.py`

**Interfaces:** `apply(plan, worktree, retry_feedback=None) -> MigrationEngineerOutput`; apply patches; **commit per attempt**; snapshot/rollback; `tests_added[]`; **add-tests toggle**: add **new** test files only, migration-caused, flagged; **existing tests byte-identical** (hash check); originals never modified/deleted; notes. 

- [x] **Step 1: Write failing test** apply change; per-attempt commit; snapshot+restore; add-tests on adds only new file; original test bytes unchanged; reject attempt that modifies original test. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 13: Verification Engineer (checks + classification + regressions + flaky + failure analysis)

**Files:** Create `backend/app/verification/*`; test `backend/tests/verification/test_verification_engineer.py`

**Interfaces:** `verify(worktree, baseline, checks, toggles, attempts) -> VerificationOutput`; run checks on target (clean env); **classification**: migration_caused|pre_existing|flaky|unrelated; **only migration_caused blocks + consumes budget**; **flaky re-run once**; **regressions vs. baseline**; originals byte-identical re-check; `failure_analysis[]` (root_cause+suggested_fix); `pre_existing[]`. **Review Focus #4 (flaky/pre-existing) test.**

- [x] **Step 1: Write failing test** green; regression→migration_caused; pre-existing not counted; flaky re-run once→pass; classify; failure_analysis; originals-modified→fail. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 14: Retry controller + best-attempt + needs-manual-review

**Files:** Create `backend/app/retry/*`; test `backend/tests/retry/test_retry.py`

**Interfaces:** `RetryController` per-stage **N=2** configurable; counts only migration-caused; incremental; per-attempt commits; snapshot before; **keep best-verified attempt**; `score(attempt)`; `analyze→feedback→migration`; exhausted→**`needs-manual-review`** + best attempt + full report + attempts log + recommended manual fixes; status never `success`; `extend_budget`; `human re-trigger`. **Review Focus #4 test.**

- [x] **Step 1: Write failing test** 2 retries then needs-manual-review; only migration-caused counts; best kept; not success. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

### Task 15: Evidence + artifacts + patch + report + warnings

**Files:** Create `backend/app/evidence/*`, `backend/app/artifacts_out/*`; test `backend/tests/evidence/test_artifacts.py`

**Interfaces:** build `evidence.json` + `migration-report.md`; per-change `Evidence`; **`git format-patch` + `.patch`**; `migration-report.md`+`evidence.json` committed + sidecar; **warning label** (pre-existing + unresolved + needs-manual-review + originals proof); `success-with-warnings` determination (Q11.1); c-strict toggle; output layout. 

- [x] **Step 1: Write failing test** evidence record; report sections; patch applies cleanly to base; warning label present; success-with-warnings vs success; c-strict. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

**Ruling (Task 15):** `app.evidence.build_evidence` maps Task-12 `AppliedChange`->pinned `Evidence` (`breaking_change_id`->`BreakingChange.summary`; citation; usage=matched file else synthesized `unresolved=True` line=0 symbol/snippet from `before`; `before->after`; `why_safe`=why+verification; `tests_added`; honest `verification_result` passed/failed/needs-manual-review); produced on needs-manual-review; no contracts modified. `app.evidence.determine_status` Q11.1; `originals_proof` (original_tree_untouched + app.checks.original_tests_hash + gitcmd blob check vs base; added new tests allowed; originals at base byte-identical; `git ls-tree`/`git show` failure not silent → originals_modified/originals_intact=False→needs-manual-review; re-checked pre + post artifacts-commit); `app.artifacts_out.emit_artifacts` committed `evidence.json`+`migration-report.md` + sidecar `app.artifacts.Artifacts` `<artifacts_root>/<run_id>/`, `git format-patch <base>..HEAD` + plain `.patch` (sidecar, after artifacts commit; base=worktree.commit|base; applies cleanly), per-attempt commits retained; persistent `WarningLabel` always (pre-existing + unresolved + needs-manual-review + originals proof); `success`/`success-with-warnings`/`needs-manual-review`/`cancelled` (pre-existing not blocking/not regression/never hidden; needs-manual-review never success; Q11 pre-existing abort→cancelled / proceed→success-with-warnings; cancelled produced for pre-existing-abort; `error` not produced; upstream Task-18 gate-reject→cancelled separate); c-strict `CheckToggles.c_strict` require original-suite-green-after + originals byte-identical; consumes Task12/13/14. **Cost if wrong:** artifact/patch honesty relies on git correctness + originals-at-base check; no auto-fix beyond producing evidence.

### Task 16: LLM layer

**Files:** Create `backend/app/llm/*`; test `backend/tests/llm/test_llm.py`

**Interfaces:** provider-agnostic `ChatModel`; env-configured; per-agent override; `structured(output_schema, messages)`; retry/backoff; token caps; secrets scrubbing (Task 22); deterministic test fake; no model identity leakage in app outputs. 

- [x] **Step 1: Write failing test** structured output parse; retry; cap; scrub; per-agent override; fake injection. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

**Ruling (Task 16):** `app.llm` provider-independent BYOK; **all provider instantiation confined to `app.llm.factory`**; `app.graph`/`app.graphs` vendor-agnostic; core vendor-free (`langchain-core` only); **3-tier `build_chat_model`**: native-three `ChatOpenAI`/`ChatAnthropic`/`ChatGoogleGenerativeAI` (no custom `base_url`; native features preserved) → universal OpenAI-compatible `ChatOpenAI(base_url=..., api_key=...)` for any custom `base_url`/3rd-party (OpenRouter/Ollama/vLLM/Groq/DeepSeek/Together/…) → multi-key `.with_fallbacks([...])`. Vendor pkgs **optional `native` extra, lazily imported, `ImportError` guarded** (`uv sync --extra native`); core+tests green **offline** with `FakeChatModel`. **Per-request isolation, zero global keys**: per-request `ProviderConfig`; `api_key` BYOK request-only; **never** read `OPENAI_API_KEY`/`ANTHROPIC_API_KEY`/`GOOGLE_API_KEY`/any vendor-native key env; explicit key always passed to provider client (avoids provider env fallback); **no `Settings.llm_api_key`**; non-secret operator defaults `LLM_PROVIDER`/`LLM_MODEL`/`LLM_BASE_URL` (+per-agent `LLM_MODEL_<AGENT>`) only; model+key **not in LangGraph `State`**, **not persisted** (LangGraph copies extra `configurable` keys into persisted `metadata` → we inject **only** `configurable.llm` + `thread_id`); model injected **`config["configurable"]["llm"]`** via FastAPI `Depends` (`app.llm.injection.get_llm`/`build_runnable_config`); `StateGraph` compiled once, no hardcoded LLM. **base_url normalization**: trim, strip trailing slashes, `/v1` compatible; **`api_key="not-needed"`** dummy when empty. **Structured outputs**: `structured(output_schema, messages, *, model=...)`→`.with_structured_output(schema, method=...)`; custom endpoint `method="function_calling"`/`"json_mode"`, **not strict `json_schema`**. **retry/backoff**; **token caps** (`max_tokens`, conservative `count_tokens`); **secrets scrubbing `scrub`** + header **redaction** (`Authorization`/`X-Api-Key`) + ASGI `RedactKeysMiddleware`/`RedactFilter` scrubbed tracebacks + nothing secret to disk; **no model identity leakage** (text only; no provider/model metadata; `scrub_identity`); **`ChatModel=BaseChatModel`**; `app.llm.ChatModel`; `app.llm.factory.build_chat_model`; `app.llm.ProviderConfig`; `complete`; **`FakeChatModel`** deterministic; **per-agent override**; **cached offline `ModelRegistry`** (OpenRouter `/api/v1/models`/Models.dev; disk+memory cache; offline fallback; **arbitrary custom model id**; no secrets cached); `app.llm.structured`, `app.llm.provider`, `app.llm.config`, `app.llm.retry`, `app.llm.tokens`, `app.llm.scrub`, `app.llm.redact`, `app.llm.middleware`, `app.llm.registry`, `app.llm.fake`, `app.llm.injection`, `app.llm.factory`. **no contracts modified; spec not edited; no app.graphs; app.graph kept for Task 17 (vendor-free).** **Cost if wrong:** provider-client env fallbacks are explicitly disabled by always passing a key; LangGraph `metadata` persistence constrains what goes in `configurable`; structured-method/token-cap kwargs differ per provider (native tier) — guarded, not silently swallowed.

### Task 17: Supervisor LangGraph + checkpoint + bounded loops + parallel

**Files:** Create `backend/app/graph/*`; test `backend/tests/graph/test_graph.py`

**Interfaces:** `build_graph(...) -> CompiledGraph`; nodes per agent + `validate`+`baseline`+`plan`+`gate1`+`gate2`+`report`; **parallel fan-out**; **Sufficient Evidence?** loop N=2; retry loop (Task 14); **checkpointing** (Task 3); `interrupt` for gates; resume; supervisor routing; state=`RunState`. **Review Focus #5 test.**

- [x] **Step 1: Write failing test** full pipeline on fixture repo; parallel; evidence-loop bound; gate pause+resume; retry loop; order matches spec §3. **Step 2:** FAIL. **Step 3: Implement** LangGraph. **Step 4:** PASS. **Step 5: Commit.**

**Fix round (separate reviewer, ses_dc8a6261dffeH8aHLgnVJnwtAA):** **C1** `report` clamps final `status` to `needs-manual-review` when `nmr`, can't be downgraded to success/success-with-warnings regardless of `emit_fn`; `_result_field` `None`→default. **C2** gate safe-default **reject**/`_norm_pre_existing` safe-default **abort** (unknown/empty/missing/garbage→reject/abort; `approve:false`/`approved:false`→reject; `approve` can't be overridden; `reject*`/`cancel*`; pre-existing requires explicit `proceed`; dead `PRE_EXISTING_GATE` branch removed). **C3** `apply_fn` exception→synthetic `migration_caused` `MigrationEngineerOutput` + `apply-failed` `WarningLabel`, not propagated; never silently green. **I1** `retry_budget`→state + `_make_retry_router` + `RetryResult.retry_budget`; `>=0`. **I2** `c_strict`/`add_tests` merged into `CheckToggles` + planner + emit; not no-op. **I3** unused `commit_fn` removed; commit-per-attempt via Task12 `app.migration.apply`+`commit_attempt`. **I4** `MigrationEngineerOutput.warnings` merged into `warnings`. **I5** check-discovery error→`check-discovery-failed` warning + not silently green. **I8** `unresolved` populated; filter `unresolved==True`; `reexports`. **I9** `uv_failed` latest-only. +7 regression tests. **421 passed**; ruff clean. *Noted not fully implemented (recorded, not silently dropped):* **I6** request-type routing (`research|rescan|re-analyze|clarify` recorded; supervisor re-fan-out simplified), **I7** `evidence_attested` recorded but doesn't clear flagged gaps / no evidence `clarify` interrupt, **C3-full** restore-worktree + plan-repair on retry (apply failure→migration-caused→NMR, not silently green), **I10** no-op/uv-bump honesty (empty-plan warning now surfaced; `upgrade_fn` default None; spec §10 enforcement deferred Task23; `status` from `app.artifacts_out.emit_artifacts` + C1 clamp), `human extend/re-trigger` (Task19), M9 msgpack non-strict, `RunStatus.ERROR` not produced. **Ruling (Task 17):** `app.graph.build_graph(...)->CompiledGraph`; **locked contracts NOT modified** — `GraphState(RunState)` subclass in `app.graph.state` adds graph-only JSON-serializable channels; still `RunState`; state fully checkpoint-safe. **Vendor-free** `app.graph` (no vendor imports; `langchain_core` only; only `app.llm.factory` instantiates providers; per-request LLM at `config["configurable"]["llm"]`, never in `RunState`, never persisted; no key). Spec §3 order implemented + tested. **Retry loop (Task 14)**: reuse `app.retry.migration_caused_count`/`score`/`build_feedback`/`RetryAttempt`/`RetryResult` + `FailureClass`; explicit LangGraph `verification -> tests_pass? -> analyze_failures -> migration` edges (migration + verification are separate agent nodes) instead of nesting `RetryController.run`, because Task 14 `RetryController` assumes one combined `attempt_fn` while Task 17 requires separate Migration/Verification agent nodes; **same semantics** (per-stage N=2 default `retry_budget`, only `migration_caused` consumes budget, `mc==0` not retryable + not success, flaky re-run-once happens in Task13 `verify`, no per-retry gate, incremental, per-attempt commits via Task12, keep best-verified `score`, exhausted→`needs-manual-review` never `success`, `recommended_manual_fixes`, `RetryResult` built for `report`/Task15). **Analyze Failures** = Verification Engineer output (`failure_analysis`→`build_feedback`→migration). **Cost if wrong:** a reviewer expecting literal `RetryController.run` sees reused primitives + identical bounded semantics rather than the combined-attempt wrapper; no Task-14 behavior change. **Sufficient Evidence?** N=2 (`evidence_loop_budget`); `request_more_evidence`->`supervisor`; request types `research|rescan|re-analyze|clarify`; gaps flagged; unresolved→gap; user can attest; **never silently `sufficient`**; bound `evidence_at_bound` `proceed-with-flagged-gaps` (default; `evidence-bound-reached` warning; `sufficient=False`) OR `needs-manual-review`. **Generate Migration Plan** honest mechanical default `app.graph.planning.generate_migration_plan` → empty-`changes` `MigrationPlan` (no fabricated before→after; no LLM-memory-as-evidence; dep bump is Migration Engineer's `app.uv.upgrade_package`, not a synthesized `PlannedChange`); concrete edits via injected `plan_fn`. **Gates**: two `interrupt`s `gate1`(pre-migration report)/`gate2`(post-patch after verification passes) + **separate** pre-existing-failures modal (`interrupt`; only when baseline `pre_existing` non-empty; `abort`→cancelled/`proceed`→continue+`proceed_with_pre_existing`); `_norm_decision`/`_norm_pre_existing` (reject/abort→cancelled; `approve:false`→reject; never silently approve); **no per-retry gate**; reject→`cancelled`. **Checkpointing**: LangGraph checkpointer (default `MemorySaver`; injectable); `interrupt`+`Command(resume=...)`; **no durable-SQLite checkpointer** (`langgraph-checkpoint-sqlite` not installed; no new dependency) — relies on LangGraph checkpoint + **Task 3 `RunStore.save_checkpoint`** per-node persistence when `store` passed; `app.db` unchanged. **Cancellation** `cancelled` node→END status `cancelled`, no artifacts. **Report** calls Task15 `app.artifacts_out.emit_artifacts` (status `success`/`success-with-warnings`/`needs-manual-review`; `proceed_with_pre_existing`→`success-with-warnings`; `c_strict`; originals byte-identical; persistent `WarningLabel`; patch sidecar) → reviewable patch. **needs-manual-review→report** emits artifacts too. **Migration Engineer**: `app.migration.apply` (Task12) + optional `upgrade_fn` (`app.uv.upgrade_package`, Task5; **default None**; committed `uv.lock`); **no real uv run in Task-17 tests** (injected `apply_fn`); uv-bump failure surfaced as migration-caused verification (never silently green). **Cost if wrong:** explicit-edge retry duplicates Task-14 loop logic rather than calling `RetryController.run`; `MemorySaver` not durable across processes without RunStore; no-LLM default planner yields empty changes; real-uv path deferred to Task 23 e2e. `app.retry`/`app.migration`/`app.verification`/`app.artifacts_out`/`app.gitwork`/`app.uv`/`app.checks`/`app.research`/`app.analysis`/`app.impact`/`app.contracts` not modified; no contracts added; no vendor; no remote ops.\n\n### Task 18: Gate mechanics + persisted approvals + pre-existing modal + cancel + resume

**Files:** Create `backend/app/gates/*`; test `backend/tests/gates/test_gates.py`

**Interfaces:** `Approval{gate,decision,user,timestamp,notes}`; `request_gate(run, gate, payload)`; `approve/reject`; persisted; no timeout; **reject→cancelled**; **pre-existing-failures modal payload** (list; abort→cancelled/proceed→continue); **two gates only**; no per-retry; checkpoint resume. **Review Focus #5 test.**

- [x] **Step 1: Write failing test** gate1 pause+approve; reject→cancelled; pre-existing modal abort/proceed; resume; no timeout. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

**Ruling (Task 18):** `app.gates` standalone package; `Approval{gate,decision,user,timestamp,notes}` (pydantic, extra=forbid; NOT a locked contract; `app.db.records.Approval` still persisted form); `request_gate(run,gate,payload)->GateRequest` (sync; validates gate ∈ {gate1,gate2,pre_existing}; pre-existing payload built via `pre_existing_payload`; no store arg → persistence separate); `approve`/`reject` async + optional `store` + `user`/`notes`/`timestamp`; persisted via `app.db.RunStore.record_approval` (gate→`approve`/`reject`, pre-existing→`proceed`/`abort`); `record_approval` tolerant if store lacks method; no timeout; reject→cancelled; `normalize_decision`/`normalize_pre_existing` moved from `app.graph.nodes`, `_norm_decision`/`_norm_pre_existing` kept as wrappers; `gate_outcome`; `PRE_EXISTING`=`pre_existing` separate from `GATES={gate1,gate2}`; `app.graph` gate1/gate2/pre_existing use `request_gate`+persist Approval; checkpoint resume unchanged. — cost if wrong: `approve`/`reject` async (not sync) callers must await; `request_gate` doesn't persist request, only returns payload. TDD; **443 passed**; ruff clean. No contracts modified. — `Task 18: complete (commits 4a53ef1..ae96f6a, review clean)`

### Task 19: HTTP API + SSE + artifacts + cancel + retry controls

**Files:** Create `backend/app/api/*` (routes); test `backend/tests/api/test_api.py`

**Interfaces:** `POST /repos/inspect`, `GET /repos/{id}/libraries`, `GET /libraries/{dep}/versions`, `GET /libraries/{dep}/current`, `POST /runs` (+confirm direction), `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/events` (SSE), `POST /runs/{id}/approvals`, `POST /runs/{id}/pre-existing`, `POST /runs/{id}/cancel`, `POST /runs/{id}/retry`, `GET /runs/{id}/artifacts`, `GET /runs/{id}/patch`; background job; one active run per repo; `toggles`. 

- [x] **Step 1: Write failing test** inspect→libraries→versions→start→SSE→approve→artifacts→patch; cancel; retry; one-active-per-repo. **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

**Ruling (Task 19):** `app.api` standalone FastAPI package `create_api_app(store=..., settings=..., artifacts_root=..., graph_factory=..., checkpointer=...)`; `app.main.create_app` mounts it + `/health`. Endpoints exactly as listed. `POST /runs` requires `confirm_direction=true` + `direction` matching `app.versions.direction` (and `SelectionConfirmation` if given); `from_version` explicit or `app.versions.current_version`; rejects `same`/`check_already_at_target`; `toggles` `CheckToggles` + `add_tests`/`c_strict`/`retry_budget`/`evidence_loop_budget`; one active run per repo (`try_acquire_repo_lock`, 409; released on terminal/cancel/retry). `direction` upgrade/downgrade. Running `app.graph.build_graph` as `asyncio` background; shared `MemorySaver` checkpointer (one per app; resume same thread); `POST /approvals`→`Command(resume=...)`, app.graph persists `app.gates.Approval`; reject→cancelled; `/pre-existing`→abort→cancelled/proceed→continue; `/cancel` cancels task + `cancelled` + no artifacts + release lock; `/retry` `extra_budget>=0` + `retry.retrigger` event + re-drive (Task-14 semantics; `app.retry` `extend_budget`/`retrigger` semantics); harvested `events`→`app.db.append_event`; `run.created/gate.requested/gate.resumed/run.completed/run.cancelled/run.error`. SSE `text/event-stream`, `since`, `follow`; JSON-safe. `app.db.RunStore._op_lock` serializes `append_event`/`list_events`/`record_approval` on shared in-memory SQLite (no contract change). artifacts `<artifacts_root>/<run_id>/`; `/artifacts`, `/patch` (`.patch`, `text/x-diff`). Vendor-free; no secrets; no remote ops. — cost if wrong: `app.main` now mounts full app.api (health preserved); `graph_factory` injection keyword surface; in-memory checkpointer not durable cross-process (Task-17 note); retry re-drives from scratch. TDD; **452 passed**; ruff clean+format. No contracts modified. — `Task 19: complete (commits 294dad7..294dad7, review clean)`**

**Final review fix pass (fresh reviewer):** C1 `/approvals` + `/pre-existing` match currently-pending interrupt gate; pre-existing only via `/pre-existing`; pending consumed once; per-run `asyncio.Lock`. C2 drop `approve`/`approved` from `_PROCEED_TOKENS`; pre-existing explicit `proceed`; safe-default abort. I1 persist `Approval.user`/`notes`; `app.gates.approve`/`reject`; `app.graph` propagate `_resume_field`; returned==persisted; `timestamp`. I2 `app.db.save_checkpoint` `_op_lock`; no UNIQUE race. M1 `gate_outcome`→cancelled; M7 `scrub_secrets` `run.error`. +8 regression tests RED→GREEN; **459 passed**; ruff clean. No contracts/spec change. — `Task 19 + Task 18 fix pass complete`. Deferred minors (ledger): M2 `run.cancelled` on reject/abort; M3 `pre-existing.resumed` vs `gate.resumed`; M4 event noise/dead `_publish`; M5 `/cancel` artifacts+terminal; M6 `index` credential scrub; M8 `from_version`/confirmation cross-check; M9 event payloads; M10 `/retry` in-memory.

### Task 20: Frontend — repo picker + library + version selection + confirmation modal

**Files:** `frontend/src/*`; test `frontend/src/*.test.tsx` (add Vitest)

**Interfaces:** repo path input; library dropdown (from `/libraries`); **current auto-shown**; **target dropdown (fetched) + manual option**; **confirmation modal upgrade/downgrade**; toggles (add-tests; conditional check toggles); calls Task 19 API. 

- [x] **Step 1: Write failing component test.** **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS + `npm run build`. **Step 5: Commit.**

**Ruling (Task 20):** frontend-only slice on stock React19+TS scaffold + **Vitest + @testing-library/react** (jsdom; `npm test`=`vitest run`; `vitest.config.ts`); calls Task-19 API. repo path input→`POST /repos/inspect`; **library dropdown** `GET /repos/{id}/libraries` (fallback inspect list; non-silent); **current auto-shown** `GET /libraries/{dep}/current?repo_id=`; **target** `GET /libraries/{dep}/versions` **+ manual option**; manual locally validated (non-empty, no whitespace, ≠current) **and** backend re-validates at `POST /runs`; **confirmation modal labels upgrade vs downgrade** (`Confirm upgrade`/`Confirm downgrade`, dep+from→to, `same`→blocked); confirm→`POST /runs` `{confirm_direction:true, direction, from_version, to_version, confirmation{dep,from_version,to_version,direction}, toggles, add_tests}` matching `app.api.schemas.RunCreateRequest`(extra=forbid); **toggles** add-tests + **conditional check toggles shown only for detected tools** (pytest/typecheck/static/lint/format); **no silent anything** (discovery/listing failures surfaced; no silent `null→ALL`; `conditionalChecks(null/[])→[]`); local version mirror of backend `app.uv.versions._compare`. Added **`GET /repos/{repo_id}/checks`** (backend, TDD) → `app.checks.discover_checks`, sorted unique `CheckKind`, 404 unknown repo, 400 on error; **no locked contract modified**; removed unused `@testing-library/jest-dom` + unreferenced scaffold assets. — cost if wrong: local direction/version compare mirrors backend but backend re-validates; `GET /repos/{id}/checks` additive. TDD; frontend `npm test` **25** + `npm run build`; backend **461 passed**; ruff clean. — `Task 20: complete (commits 7950921..e42ba8d, review clean)`

### Task 21: Frontend — run view + SSE + gates + pre-existing modal + warning label + patch download

**Files:** `frontend/src/*`; test `*.test.tsx`

**Interfaces:** live progress (SSE); **gate modals** (pre-migration + post-patch; approve/reject); **pre-existing-failures modal**; **warning label always**; status; per-change evidence; **patch download**; `needs-manual-review`. 

- [x] **Step 1: Write failing component test.** **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS + `npm run build`. **Step 5: Commit.**

### Task 22: Secrets scrubbing + safe env

**Files:** Create `backend/app/secrets/*`; test `backend/tests/secrets/test_scrub.py`

**Interfaces:** `scrub(text)` (env keys/tokens/passwords; `.env`; `*_KEY`/`*_TOKEN`/`*_SECRET`; connection strings); applied to LLM prompts + artifacts + logs; never write secrets to disk artifacts; subprocess env scoped. 

- [x] **Step 1: Write failing test.** **Step 2:** FAIL. **Step 3: Implement.** **Step 4:** PASS. **Step 5: Commit.**

**Ruling (Task 22):** `app.secrets.scrub` and `app.secrets.safe_subprocess_env` are the standalone safe-env/scrubbing APIs; scrub known env secrets, provider tokens, `.env`, `*_KEY`/`*_TOKEN`/`*_SECRET`, passwords, connection strings, and JSON-aware fields while preserving valid JSON; apply scrubbing to LLM prompts, artifacts, logs/events, and errors; scope every subprocess environment through `safe_subprocess_env`, including re-sanitizing `extra`; no locked contracts changed. Added JSON-artifact regression proof for `Artifacts.write_json`. **Cost if wrong:** pattern-based scrubbing cannot guarantee removal of arbitrary unlabelled secrets; patch integrity remains preserved rather than scrubbing repository patch content. `Task 22: complete (commits 49bb2b8..ffd2642, review clean; broader-review minors parked in docs/handoff.md)`

`Task 22: minor (deferred): broader-review F2-F10 recorded in docs/handoff.md; F1 unscrubbed Artifacts.write_json addressed by ffd2642.`

### Task 23: End-to-end on fixture uv repos

**Files:** Create `backend/tests/e2e/*`, fixtures `backend/tests/fixtures/*`; test `test_e2e.py`

**Scenarios:** tiny uv app; **Pydantic v1→v2** example; **upgrade** + **downgrade**; pre-existing red + modal proceed→`success-with-warnings`; originals byte-identical; no-regression; patch applies to base; `git format-patch` output; `evidence.json` + `migration-report.md`; retry→`needs-manual-review`; gates. Network-tagged + offline variant.

- [x] **Step 1: Write failing e2e.** **Step 2:** FAIL. **Step 3: implement glue.** **Step 4:** PASS. **Step 5: Commit.**

**Ruling (Task 23):** `backend/tests/e2e/test_e2e.py` uses real local git + uv + checks + artifacts; generated local-wheel fixtures satisfy the offline variant without new static `backend/tests/fixtures/*`; no locked contracts changed. Offline scenarios prove tiny app upgrade/downgrade, originals, no regression, gates, pre-existing modal, artifacts/patch, N=2 retry→needs-manual-review; `@pytest.mark.network` real Pydantic 1.10.24→2.14.4. Real-uv glue syncs clean baseline, unwraps `Worktree`, accepts `Worktree` in `app.uv`, defaults real `_default_upgrade`, commits uv lock, routes `settings`, and injects clean `PYTHONPATH`. Preserve transitive add/drop; reject unrelated lock version changes/removals (uv targeted resolution; no unrelated re-resolution). **Cost if wrong:** Pydantic network test needs configured index; offline twin is synthetic `demo-package`; app.api injected `emit_fn` receives extra `settings`. Full suite **482 passed**; offline **480 passed, 2 deselected**; Ruff clean. `Task 23: complete (commits d354faf..100db9e, review clean; minors recorded in docs/handoff.md)`

### Task 24: Docs

**Files:** `README.md`, `docs/`, `backend/README.md`, `frontend/README.md`

- [x] **Step 1:** document run, config, API, pipeline, gates, verification, artifacts, LLM env, worktree safety, non-goals. **Step 2:** verify commands. **Step 3: Commit.**

**Ruling (Task 24):** root `README.md` created per Task 24 (overrides `docs/AGENTS.md` "root clean" list which predates Task 24; nothing else added at root). **No extra docs files**: repo `docs/AGENTS.md` locks `docs/` to `spec.md`,`plan.md`,`handoff.md`,`AGENTS.md`; all user docs go in `README.md`,`backend/README.md`,`frontend/README.md`; `docs/plan.md`+`docs/handoff.md` updated as ledger; **`docs/spec.md` untouched (locked)**. **No ADRs**: no existing ADR convention; architectural rationale already in locked spec + per-task `Ruling:`s; `documentation-and-adrs` "match existing convention first". `frontend/README.md` stock Vite template replaced. **`executing-plans`** honored **without** `.superpowers` workspace per repo `docs/AGENTS.md` ("no `.superpowers`…no SDD workspaces"; ledger = `docs/handoff.md`); `task-start`/`task-done` scripts not used (would create forbidden workspace); **`test-driven-development` not applicable** (docs-only; no code change; verification = run documented commands; repo TDD unaffected). **Finishing**: `finishing-a-development-branch` → keep branch + local commits only; **no merge/push/PR** per repo + user. Docs accuracy fixes found while verifying: **`python-dotenv` not installed** by `uv sync` (dropped `uvicorn --env-file` claim); **`uv sync` strips non-declared extras**; **2 repo LLM tests `test_zero_global_keys`/`test_fastapi_depends_helper` require `langchain-openai`** → full suite documented as `uv sync --extra native`, core+`FakeChatModel` still offline; **no CORS middleware in v1** documented; `VITE_API_BASE` default `''`; `count_tokens` conservative ~4-chars/token no hard dep. **Honest v1 note**: pipeline mechanical, LLM layer provided + per-request injectable but `app.api` runs don't require a key; `Generate Migration Plan` honest empty-`changes`, concrete edits via `plan_fn`; no LLM-memory-as-evidence. — **Cost if wrong:** docs reflect verified current behavior; numbers (tests/lint/format counts) recorded in `docs/handoff.md`, not re-run in this session after edits to docs-only files; `network` counts depend on configured index. **Verified (fresh, this session):** `uv sync`, `uv sync --extra native`, `uv run pytest -q` **482 passed**, `uv run pytest -q -m 'not network'` **480 passed, 2 deselected**, `uv run pytest -q tests/e2e` **5 passed**, `uv run ruff check .` clean, `uv run ruff format --check .` **126 formatted**; `npm test` **35 passed**, `npm run build` clean, `npm run lint` clean.

---

### Verification pass (not a numbered task): SDE team `sde-verify`, read-only

- [x] Launch SDE team; verify implementation against **locked** `docs/spec.md` + this plan; no source changes; no remote ops; no `.superpowers`/scratch; honest reporting; re-run key gates independently; update ledger.

**Ruling (Verification pass):** Fresh independent check. Backend `backend/`: `uv sync`; `uv sync --extra native`; `uv run pytest -q -m 'not network'` **480 passed, 2 deselected**; `uv run pytest -q tests/e2e` **5 passed**; `uv run pytest -q` **482 passed**; `uv run ruff check .` clean; `uv run ruff format --check .` **126**. Frontend `frontend/`: `npm ci`; `npm test` **35 passed (5)**; `npm run build` clean; `npm run lint` clean. Pipeline order `app.graph` == spec §3; N=2 evidence + N=2 retry; two gates + pre-existing; statuses; contracts; no silent anything; git-safety; `docs/spec.md` unchanged; `git status`/`git diff` clean. **Spec-pipeline-audit teammate did not report in time → not counted; scope independently verified.** Frontend honest extras (not blocking; recorded not hidden): no UI **retry** though backend `/retry`+README; no UI **c-strict** (hardcoded false); minimal gate-modal payload; library not marking extras/already-at-target (backend has it); add-tests not gated on runner; 1 critical `cross-spawn` npm-audit; `README` vs impl minors (Task-24 ledger). **Cost if wrong:** read-only verification + fresh full test/lint/build/git runs; nothing silently dropped. No contracts/spec change. — `Verification pass: complete (read-only; no remote ops)`

**Plan saved.** Execution method already chosen: **subagent-driven-development**.
