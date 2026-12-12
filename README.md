# UpgradePilot

UpgradePilot is a standalone local service (FastAPI backend + React/TypeScript frontend) that **upgrades or downgrades one dependency at a time in a local Python [`uv`](https://docs.astral.sh/uv/) project**, verifies there are no regressions, and produces a **reviewable git patch + verification report with per-change evidence**. It runs checks in an isolated `git worktree`, pauses for two human-approval gates, and **stops at a reviewable git patch** — it never opens PRs, merges, pushes, or clones.

> Spec: [`docs/spec.md`](docs/spec.md) (locked). Plan: [`docs/plan.md`](docs/plan.md). Progress ledger: [`docs/handoff.md`](docs/handoff.md).

---

## What you get

- **One dependency per run**, upgrade **or** downgrade, with explicit confirmation of direction (upgrade vs. downgrade).
- **No regressions**: original test suite stays **byte-identical**; checks must pass on target; no regressions vs. a clean baseline on `main`; pre-existing failures are listed, warned, and not counted (never hidden); baseline-green stays green.
- **Reviewable output**: new worktree branch `upgrade-pilot/<dep>-<from>-to-<to>-<runid>`; `git format-patch` + plain `migration.patch`; `migration-report.md` + `evidence.json` (per-change evidence: breaking change, citation, usage, confidence, before→after, why safe, tests added, verification result); per-attempt commits retained; persistent warning label; originals byte-identical proven; sidecar copy under `<artifacts_root>/<run_id>/`.
- **Statuses**: `success` · `success-with-warnings` · `needs-manual-review` · `cancelled` · `error`. `needs-manual-review` is never `success`.
- **Two human-approval gates**: pre-migration report (Gate 1) + post-patch (Gate 2); separate pre-existing-failures modal; persisted approvals, no timeout; reject → `cancelled`. No per-retry gate.

## Scope & non-goals (spec §12)

**No** clone URLs; **no** remote ops (no fetch unless explicitly configured, no push, no merge, no history rewrite); **no** PR opening; **no** auth (v1, single-user local); **not** Pydantic-only (any dependency); **no** non-uv Python projects; **no** non-git repos; **no** `main`-less repos; **no** dirty `main`; **no** auto-add current-version typing; **no silent anything** (unresolved/dynamic usages, conflicts, gaps, pre-existing failures, warnings are always surfaced); stops at reviewable git patch.

**Trust model** (spec §13): running checks executes repo + dependency code in the worktree; no extra sandbox v1; no network restriction beyond package install; secrets are scrubbed from prompts, artifacts, logs, and subprocess env.

---

## Architecture

```
upgrade-pilot/
├── backend/            # FastAPI + LangGraph service, package backend.app
│   ├── app/
│   │   ├── api/        # REST + SSE (app.api.create_api_app); app.main.create_app mounts /health
│   │   ├── graph/      # LangGraph supervisor + 5 typed agents (vendor-free)
│   │   ├── contracts/  # typed Pydantic schemas (locked)
│   │   ├── gates/      # gate1/gate2 + pre_existing; persisted Approval
│   │   ├── retry/      # per-stage N=2 retry controller; keep best-verified
│   │   ├── migration/  # Migration Engineer: apply + commit per attempt; originals byte-identical
│   │   ├── verification/ # checks + classification + regressions + flaky + failure analysis
│   │   ├── checks/     # check discovery; clean uv sync; baseline; originals hash
│   │   ├── analysis/   # Repository Analyst: AST + symbol resolution + sweep + unresolved
│   │   ├── research/   # Release Researcher: official guide + changelog + release notes + citations
│   │   ├── apidiff/    # mechanical API diff (AST; no import of target)
│   │   ├── impact/     # Impact Analyst: impact map + sufficiency + gaps
│   │   ├── uv/         # uv layer: sync; upgrade only named dep; pin/python preserved
│   │   ├── gitwork/    # worktree manager; validation; per-repo lock; snapshot/restore
│   │   ├── evidence/   # per-change Evidence; originals proof; status determination
│   │   ├── artifacts_out/ # evidence.json + migration-report.md + format-patch + .patch
│   │   ├── artifacts.py # disk artifacts <artifacts_root>/<run_id>/
│   │   ├── db/         # SQLite run store (SQLAlchemy async + aiosqlite); checkpoints; events
│   │   ├── llm/        # provider-agnostic BYOK LLM layer (see backend/README.md)
│   │   ├── secrets/    # scrub + safe subprocess env
│   │   ├── versions/   # repo inspection; library/version selection; direction
│   │   └── config.py   # Settings (env-loaded)
│   └── tests/          # TDD; offline + @pytest.mark.network; e2e on real local git + uv
└── frontend/           # React 19 + TypeScript + Vite; repo picker; confirmation modal;
                        # run view + SSE; gate modals; pre-existing modal; warning label; patch download
```

**Pipeline (exact order, spec §3):**

`Validate Repository` → `Create Baseline` → `Supervisor: Plan Investigation` → **parallel** `Release Researcher` ∥ `Repository Analyst` → `Impact Analyst` → `Sufficient Evidence?` (bounded **N=2** loop → `Request More Evidence` → Supervisor; request types research/rescan/re-analyze/clarify; gaps flagged; unresolved usages count as gaps; user can attest; at bound: proceed-with-flagged-gaps **or** `needs-manual-review`, never silently `sufficient`) → `Generate Migration Plan` → **Gate 1: Pre-Migration Report** (+ separate pre-existing-failures modal) → `Migration Engineer` → `Verification Engineer` → `Tests & Checks Pass?` → *no* → `Retry Budget Left?` (**N=2/stage**, configurable; `Analyze Failures` = Verification Engineer; only **migration-caused** consumes budget; flaky re-run once; auto retries, no per-retry gate; incremental; commit per attempt; keep **best-verified**; exhausted → `needs-manual-review`, never `success`; human can extend/re-trigger) → *yes* → **Gate 2: Post-Patch** → `Generate Final Report` → **Reviewable Git Patch**.

---

## Quickstart

Requires **Python 3.15**, **[`uv`](https://docs.astral.sh/uv/)**, **Node.js** + **npm**, and **git**. Run backend from `backend/`, frontend from `frontend/`. No remote ops; local repo only.

### 1. Backend

```bash
cd backend
uv sync                                   # creates backend/.venv (Python 3.15)
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
# app = app.main.create_app(); /health -> {"status":"healthy"}; OpenAPI at /docs
```

`uv sync --extra native` additionally installs optional native LLM vendor packages (see [LLM](#llm-provider-agnostic-byok)). **Core + `FakeChatModel` work offline**, but two repo LLM tests require `langchain-openai` (`native`); use `uv sync --extra native` for the full suite.

### 2. Frontend

```bash
cd frontend
npm install
# point at the backend; default '' = same origin; backend CORS middleware
# allows any origin, so cross-origin dev also works (no reverse proxy needed)
VITE_API_BASE=http://127.0.0.1:8000 npm run dev   # http://localhost:5173
```

### 3. Start a run

1. `POST /repos/inspect` with `{"path": "/abs/path/to/local/repo"}` — repo must be **git, have `main`, be clean, uv-managed Python** (clear errors otherwise). Or use the frontend repo picker.
2. `GET /repos/{id}/libraries` → pick a declared dependency (all groups; extras marked; already-at-target marked). Current version is auto-fetched (`GET /libraries/{dep}/current`); **no manual current input**.
3. Target: `GET /libraries/{dep}/versions` (project's configured package index) **+ manual entry** (validated); **no clone URLs**.
4. **Confirm direction** (`confirm_direction=true` + matching `direction` + `confirmation{dep,from_version,to_version,direction}`; `direction=same`/already-at-target rejected) → `POST /runs`. Choose **toggles** (`add_tests`, `c_strict`, `retry_budget`, `evidence_loop_budget`, `CheckToggles{pytest,typecheck,static,lint,format,...}`); conditional toggles shown only for detected tools.
5. Watch **SSE** `GET /runs/{id}/events`; respond at gates (`POST /runs/{id}/approvals`, `POST /runs/{id}/pre-existing`); `POST /runs/{id}/cancel`; `POST /runs/{id}/retry`; fetch `GET /runs/{id}/artifacts`, `GET /runs/{id}/evidence`, `GET /runs/{id}/patch`.

The result is a **reviewable git patch** on a worktree branch. Apply artifacts, e.g. `git am` the `format-patch/` series or `git apply migration.patch`. Nothing is pushed or merged.

### Mono repo support (spec §15)

A local git monorepo root may **not** itself be uv-managed, while a backend/Python sub-repo in an immediate subdirectory has its own `pyproject.toml` + `uv.lock`. Root-only validation would fail, so UpgradePilot can discover and run against that sub-repo:

1. In the frontend repo picker, enable the **Mono repo** toggle (off by default) and enter the **git root** path of the monorepo.
2. On Inspect, the backend searches **immediate subdirectories** of the root for a directory containing both `pyproject.toml` and `uv.lock`, validates that sub-repo (clean working tree, local branches, uv-managed), and returns it as the target.
   - Exactly one candidate → used. Multiple candidates → clear error (no silent arbitrary pick). None → clear error.
3. The run targets the discovered sub-repo for uv/pyproject/dependency operations, while the git root stays the repo for git operations (worktree off the selected base branch).
4. `POST /repos/inspect` accepts `{"path", "mono_repo": true}` and `RepoInfoResponse` includes `mono_repo` + `sub_repo_path`. `repo_id` binds the run to the resolved sub-repo, so no `/runs` change is needed.

Non-goals: no recursive/unbounded subdirectory search; no clone URLs or remote ops; no multi-sub-repo selection; clean working tree still required on the sub-repo; no change to spec §1–§14 (purely additive, §15 appended).

---

## Configuration

`backend.app.config.Settings` (frozen dataclass; **env-loaded at construction; explicit args win; local-friendly defaults; nothing secret stored**). Run from `backend/`. Nothing auto-loads `.env`; set environment variables in the process (no `python-dotenv` auto-loading; `.env` is not committed and should contain no secrets). (There is an empty `.env` in repo root.)

| Env var | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///./upgrade-pilot.db` | SQLite run store (relative to backend cwd) |
| `ARTIFACTS_ROOT` | `.upgrade-pilot/artifacts` | per-run artifacts `<root>/<run_id>/` |
| `TMP_ROOT` | `<system tmp>/upgrade-pilot-tmp` | worktrees under temp; per-repo lock |
| `RETRY_BUDGET` | `2` | per-stage retry **N=2**, configurable (≥0; per-run override); only migration-caused consumes budget |
| `EVIDENCE_LOOP_BUDGET` | `2` | `Sufficient Evidence?` loop bound **N=2** (per-run override) |
| `C_STRICT` | `false` | require original-suite-green-after + originals byte-identical (per-run override) |
| `ADD_TESTS` | `false` | add **new** test files only, migration-caused, flagged; originals always byte-identical; needs relevant runner on (per-run override) |
| `LLM_PROVIDER` | `""` | non-secret operator default; `app.llm` canonicalizes (default provider `openai`) |
| `LLM_MODEL` | `""` | non-secret operator default model |
| `LLM_BASE_URL` | `""` | non-secret custom OpenAI-compatible endpoint; normalized (trailing slashes stripped; `/v1` compatible) |
| `LLM_MODEL_<AGENT>` | unset | per-agent model override (agent name upper-cased, non-alphanumerics→`_`) |

Booleans accept `1/0, true/false, yes/no, on/off` (case-insensitive); invalid → `ValueError`. **No `Settings.llm_api_key`. No vendor-native env keys are ever read** (`OPENAI_API_KEY`/`ANTHROPIC_API_KEY`/`GOOGLE_API_KEY`/…). LLM keys are **BYOK per request**. Backend artifacts/db paths are configurable; **no auth v1**; **single-user local**; `pythonpath=["."]` for tests.

---

## HTTP API (FastAPI + SSE; extra=forbid; no auth v1)

Mounted by `app.main.create_app` + `app.api.create_api_app`. JSON; Pydantic validation; `/health`. OpenAPI `/docs`. (All under root; `app.api` routes as listed.)

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | `{"status":"healthy"}` |
| `POST` | `/repos/inspect` | `{"path"}` (+ optional `{"mono_repo": true}` for a monorepo root) → validate git + `main` + clean + uv; for `mono_repo` discovers a uv-managed sub-repo under the root; `RepoInfoResponse{id,path,main_branch,head,libraries,mono_repo,sub_repo_path}` |
| `GET` | `/repos/{repo_id}/checks` | discovered `CheckKind[]` (sorted unique); 404 unknown repo; 400 on error |
| `GET` | `/repos/{repo_id}/libraries` | `LibrariesResponse{repo_id,libraries}` |
| `GET` | `/libraries/{dep}/versions` | `VersionsResponse{dep,versions,cached,index}` (project index; `cached` flagged) |
| `GET` | `/libraries/{dep}/current` | `CurrentVersionResponse{dep,repo_id,current}` (`repo_id`/`repo_path` query) |
| `POST` | `/runs` | `RunCreateRequest`; **`confirm_direction=true` required**; `repo_id` or `repo_path`; `dep`,`to_version`,`from_version?`,`direction?`,`confirmation?`; `toggles?`,`add_tests?`,`c_strict?`,`retry_budget?`,`evidence_loop_budget?`; **422** invalid/confirmation mismatch/`same`/already-at-target; **409** one active run per repo; background job |
| `GET` | `/runs` | list; filters `repo_path`,`status`,`dep` |
| `GET` | `/runs/{id}` | run record |
| `GET` | `/runs/{id}/events` | **SSE** `text/event-stream`; `since`, `follow`; replay + live until terminal; JSON-safe; `Cache-Control: no-cache`, `X-Accel-Buffering: no` |
| `POST` | `/runs/{id}/approvals` | `ApprovalRequest{gate,decision,user,notes}`; must match currently-pending interrupt; pre-existing only via `/pre-existing`; pending consumed once; `Command(resume=...)`; persisted `Approval`; **reject→cancelled**; safe-default **reject** |
| `POST` | `/runs/{id}/pre-existing` | `PreExistingRequest{decision,user,notes,attest}`; pre-existing modal; `abort`→**cancelled** (default) / `proceed`→continue+`success-with-warnings`; explicit `proceed`; safe-default **abort**; pending consumed once |
| `POST` | `/runs/{id}/cancel` | `CancelRequest{reason}`; cancel task + `cancelled` + no artifacts + release lock; `run.cancelled` |
| `POST` | `/runs/{id}/retry` | `RetryRequest{extra_budget≥0,user,notes}`; `retry.retrigger` event + re-drive; Task-14 semantics; `extend_budget` |
| `GET` | `/runs/{id}/artifacts` | artifact listing `<artifacts_root>/<run_id>/` |
| `GET` | `/runs/{id}/evidence` | `evidence.json` (also on `needs-manual-review`); path-escape safe |
| `GET` | `/runs/{id}/patch` | plain `migration.patch`, `text/x-diff` |

**Events** (append-only `RunEvent`, replayed over SSE): `run.created`, `gate.requested`, `gate.resumed`, `run.completed`, `run.cancelled`, `run.error`, `retry.retrigger`, plus per-node harvested events. **Two gates only** (`gate1`,`gate2`); `pre_existing` separate modal; **no per-retry approval**. **Terminal statuses**: `success`,`success-with-warnings`,`needs-manual-review`,`cancelled`,`error`. **One active run per repo** (409; released on terminal/cancel/retry). **Persistence**: `RunStore` async SQLite + disk artifacts + checkpoints + resume; LangGraph checkpoint (in-memory in v1, injectable; no durable cross-process checkpointer); persisted approvals, no timeout. **Secrets scrubbed** (`app.secrets.scrub`, LLM scrub/redact, `RedactKeysMiddleware`, `X-Api-Key`/`Authorization`/`X-Llm-Api-Key` redaction, safe subprocess env, `run.error` scrubbed); nothing secret written to disk artifacts; patch integrity preserved.

**RunStore** (`app.db.RunStore`): `create_run`,`get`,`update_status`,`append_event`,`list_events`,`save_checkpoint`,`load_checkpoint`,`list_checkpoints`,`record_approval`,`list_approvals`,`list_runs`,`set_active_repo`,`try_acquire_repo_lock`,`release_repo_lock`,`get_active_run`. **Gates** (`app.gates`): `Approval`,`request_gate`,`approve`,`reject`,`gate_outcome`,`normalize_decision`,`normalize_pre_existing`.

---

## Pipeline & verification

**Agents** (LangGraph; typed Pydantic `RunState`; checkpointed; supervisor-routed; **vendor-free** `app.graph`; no hardcoded LLM; per-request model injected `config["configurable"]["llm"]`, never in `State`, never persisted; no key in checkpoints):

- **Supervisor** owns bounded loops + routing.
- **Release Researcher**: `{dep,from_version,to_version,direction}` → `{breaking_changes,citations,api_diff,gaps}`. Official **migration guide + changelog + release notes** + mechanical cross-check; **no-official-guide fallback** (changelog + diff + signature inference); **no LLM-memory-as-evidence**; conflicts surfaced; citations `{url_or_path,kind,version,snippet,accessed_at}`; offline cached/local flagged.
- **Repository Analyst**: → `{usages(file,line,symbol,kind,confidence,unresolved),reexports,dynamic_usages,project_layout,checks_present}`. **AST + symbol resolution + text-search sweep**; aliases; re-exports; `from x import *`; **unresolved/dynamic** (`getattr`, runtime-built names, monkeypatch, plugins, generated, vendored) surfaced with confidence, **never silently skipped**, count as gaps; false positives flagged.
- **Impact Analyst**: → `{impact_map(breaking_change→usages→proposed_fix),severity,confidence,sufficient,gaps}`. Judges sufficiency (cited source + exact version range + mechanical diff + mapped usages + proposed fix + verification plan); separate from post-apply verification; no-usage⇒no-change.
- **Migration Engineer**: `{plan,worktree,retry_feedback}` → `{applied_changes,commits,tests_added,notes}`. `app.migration.apply`; **commit per attempt**; snapshot/rollback; only **named dep** `uv lock --upgrade-package X==target` + `uv sync`; concrete edits via injected `plan_fn`; **honest mechanical default planner `app.graph.planning.generate_migration_plan`** = empty `changes` (no fabricated before→after; no LLM-memory-as-evidence); dep bump via `app.uv.upgrade_package`, not a synthesized `PlannedChange`; uv-bump failure surfaced as migration-caused, never silently green.
- **Verification Engineer**: `{worktree,baseline,checks,toggles}` → `{per_check_results,passed,failure_analysis(classification,suggested_fix),regressions_vs_baseline,pre_existing,attempts}`. **Analyze Failures** = Verification Engineer; only **migration-caused** blocks + consumes retry budget; `failure_analysis` → feedback → migration.

**Verification & success (spec §7):**

- **Baseline** on unmodified `main` in worktree; clean `uv sync`; record results; `pre_existing` captured.
- **Checks auto-discovered** (`app.checks.discover_checks`); **pytest + `mypy`/`pyright` + `ruff` + lint/format run if present, skipped if absent**; **conditional toggles only for detected tools** (`CheckToggles{pytest,typecheck,static,lint,format,add_tests,c_strict,available_checks}`); `GET /repos/{id}/checks`.
- **Original test suite byte-identical** (existing tests never modified/deleted; added new tests only with `add_tests`, migration-caused, flagged, runner on); originals-hash + git blob check vs base; `git ls-tree`/`git show` failure not silent; re-checked pre + post artifacts-commit; `original_tree_untouched`.
- **Pass on target**; **no regressions vs. baseline**; baseline-green stays green; clean `uv sync`.
- **Pre-existing (Q11)**: listed + **persistent warning label always**; **not blocking**; **not counted as regression**; accurate reporting; **never hidden/disclaimed**; modal abort→cancel / proceed→continue; proceeding yields `success-with-warnings`; responsibility not disclaimed.
- **c-strict** (`c_strict`): require original-suite-green-after + originals byte-identical.
- **Failure classification**: `migration_caused|pre_existing|flaky|unrelated`; **only migration-caused consumes retry budget**; **flaky re-run once**; `unrelated`/`pre_existing` not counted.
- **Retry (N=2/stage, configurable; `retry_budget`; `RetryController`)**: `migration_caused_count`; `score(attempt)`; keep **best-verified**; `retry_feedback`; `Analyze Failures`→feedback→migration; `commit per attempt`; `snapshot` before; exhausted→**`needs-manual-review` + best attempt + full report + attempts log + recommended manual fixes**; never `success`; `extend_budget`; `retrigger`; human can extend/re-trigger. **No per-retry gate.**
- **Status (`app.evidence.determine_status`, Q11.1)**: `success` vs `success-with-warnings` vs `needs-manual-review` vs `cancelled` (pre-existing-abort; gate reject→cancelled separate); `needs-manual-review` never success; `proceed_with_pre_existing`→`success-with-warnings`; pre-existing not blocking/not regression/never hidden; persistent `WarningLabel` always (pre-existing + unresolved + needs-manual-review + originals proof); `nmr` clamped; apply-failure→migration-caused+`apply-failed`+NMR; uv-failed; check-discovery-failed; empty-plan warning; safe-default reject/abort. `error` only for unexpected run error. `c_strict` honored. `unresolved` populated; `reexports`; `evidence_attested`.

**uv mechanics (spec §10):** `uv sync` clean `.venv` in worktree; **upgrade only named dep** (`uv lock --upgrade-package X==target`); **don't re-resolve unrelated**; preserve `requires-python`/`.python-version`; **preserve existing pin policy**; regenerate + **commit `uv.lock`**; verify original + target versions actually installed; **project's configured index**; no required network beyond package install; root member; chosen group; target-only resolution; **unrelated lock version changes/removals rejected**; target-owned transitive add/drop allowed. Workspace-root-member limitation noted.

---

## Worktree & git safety (spec §9)

- `git worktree` off **`main`**; **clean `main` required**; repo must be git + uv-managed Python + have `main` (`app.gitwork.validate_repo`); clear errors; **no clone URLs**.
- **No push, no merge, no history rewrite, no remote ops; no remote fetch unless explicitly configured**; **original tree untouched** (byte-identical; `original_tree_untouched`); worktree under temp (`TMP_ROOT`); **per-repo lock** + **one active run per repo**.
- Branch **`upgrade-pilot/<dep>-<from>-to-<to>-<runid>`**; **keep worktree + branch for review**; **cleanup on request** (`app.gitwork.cleanup`); `snapshot`/`restore`; `commit_attempt`; per-attempt commits retained.
- **Originals byte-identical proven** (hash + git blob vs base; added new tests allowed; `git ls-tree`/`git show` failure not silent → `originals_modified`/`originals_intact=False`→`needs-manual-review`; re-checked pre + post artifacts-commit).
- **No silent anything**; honest status; accurate reporting; nothing hidden; **no sandbox v1**; secrets scrubbed; subprocess env scoped (`app.secrets.safe_subprocess_env`).

---

## LLM (provider-agnostic BYOK)

`app.llm` is provider-independent; **all provider instantiation confined to `app.llm.factory.build_chat_model`**; `app.graph` vendor-agnostic; **langchain-core only** core; vendor SDKs **optional `native` extra**, lazily imported, `ImportError` guarded (`uv sync --extra native`); **core + `FakeChatModel` work offline**. `ChatModel = langchain_core BaseChatModel`.

**Env (non-secret operator defaults only):** `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL` (+ per-agent `LLM_MODEL_<AGENT>`); `LLM_BASE_URL` normalized. **No global keys; no vendor-native env keys** (`OPENAI_API_KEY`/`ANTHROPIC_API_KEY`/`GOOGLE_API_KEY`/… never read); explicit key always passed to the provider client (no provider env fallback); **`api_key="not-needed"`** dummy when empty; **no `Settings.llm_api_key`**. BYOK key per request; **never in `State`/checkpoint; never persisted; never logged** (scrubbed); `ProviderConfig.redacted()`; headers `X-Api-Key`/`X-Llm-Api-Key`/`Authorization` redacted; `RedactKeysMiddleware`; `app.llm.injection.get_llm`/`build_runnable_config`; injected `config["configurable"]["llm"]`; only `configurable.llm` + `thread_id` set; `build_chat_model` never mutates caller. **No model identity leakage** in app outputs (`scrub_identity`).

**`ProviderConfig`** (per-request): `provider`, `model`, `api_key`, `base_url`, `max_tokens`, `temperature`, `timeout`, `max_retries`, `extra`, `agent`; `from_settings`; per-agent merge (only set fields override; `provider=None` inherits). Provider canonicalization; native set `openai`/`anthropic`/`google|gemini|google-genai` + aliases.

**3-tier `build_chat_model`:** (1) native-three `ChatOpenAI`/`ChatAnthropic`/`ChatGoogleGenerativeAI` when no custom `base_url`, native features preserved; (2) universal OpenAI-compatible `ChatOpenAI(base_url=...,api_key=...)` for any custom `base_url`/3rd-party (OpenRouter/Ollama/vLLM/Groq/DeepSeek/Together/…); (3) multi-key `.with_fallbacks([...])`. **Structured output** `app.llm.structured(schema,messages,*,model=...)`→`.with_structured_output`; custom endpoint `method="function_calling"`/`"json_mode"`, **not** strict `json_schema`. **Retry/backoff** (`retry_with_backoff`,`retry_async`, `max_retries`); **token caps** (`apply_max_tokens`, conservative `count_tokens`, `max_tokens`); `complete`; `FakeChatModel` deterministic; cached offline `ModelRegistry` (`load_catalog`, disk+memory cache, offline fallback, arbitrary custom model ids, no secrets cached); **secrets scrubbing `scrub`/`scrub_secrets`/`scrub_identity`**; `redact`/`redact_headers`; `app.secrets.scrub` + `safe_subprocess_env`.

**Note (honest):** the built-in v1 pipeline is **mechanical** — evidence comes from official sources + mechanical API diff + verification, **not LLM memory**; `Generate Migration Plan` default emits an empty-`changes` plan; concrete edits require an injected `plan_fn`. The LLM layer is fully provided and per-request-injectable, but `app.api` v1 does not require any provider key to run, and no vendor key is read implicitly. `app.api` scrubs secrets in `run.error`. Operator must supply a real key when actually invoking an LLM.

See [`backend/README.md`](backend/README.md) for backend details and [`frontend/README.md`](frontend/README.md) for frontend details.

---

## Observability (Pydantic Logfire; spec §14; additive, offline-safe)

Optional **backend** observability layer (`app.observability`, `backend/app/observability`; Pydantic **Logfire**, OpenTelemetry-backed; pinned `logfire[fastapi,httpx,sqlalchemy]`, resolved `logfire==6.1.0`). **No locked-contract / API / `app.llm`-output / pipeline-order / status / gate change; no model identity added to outputs; no secrets in telemetry.** Frontend instrumentation is a non-goal. Single-user local stays. **No new required network.**

**Three pillars:** structured **logs**, **traces/spans**, **metrics**. Configured **once** at process startup (`app.main.create_app`/`app.api.create_api_app`, before any `instrument_*`); `app.observability` import has **no side effects**. **Optional + offline no-op when disabled or tokenless; instrumentation failure is caught + logged, never breaks a request or run; `asyncio.CancelledError` not swallowed.** No silent anything.

- **Logs:** every `app.api` endpoint start + outcome + failure (incl. `/health`, validation, lock, `run.created`, `_drive`, `_harvest`, `_build`, `gate.requested`/`gate.resumed`, approvals, pre-existing abort→cancelled/proceed→continue, cancel, retry, artifacts, SSE open/replay/live/close, `run.completed`/`run.cancelled`/`run.error`); pipeline/retry/gates; **uv/git/check subprocess**; structured attrs (`run_id`,`repo_path`,`dep`,`from_version`,`to_version`,`direction`,`gate`,`decision`,`status`,`kind`,…); no f-strings; `logfire.exception` + re-raise.
- **Tracing:** nested `api → _drive → graph node → llm → provider`; run-id correlation; trace-context; guarded FastAPI/httpx/SQLAlchemy + optional native + optional LangSmith→OTel; **manual `app.llm` layer authoritative; no `instrument_langchain`.**
- **Metrics:** `logfire.metric_counter`/`metric_histogram`/`metric_gauge`; `upgrade_pilot.*` + `gen_ai.*`; **low-cardinality; no `run_id`/raw text; unknown LLM tokens not counted.**
- **LLM (`app.llm` unchanged; `app.llm.factory` sole instantiator):** span per call/retry/`structured`/fallback; `gen_ai.*`+`llm.*`; **token usage `unknown` when omitted, never fabricated**; **prompt/completion capture OPT-IN + scrubbed, default off** (`UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`).
- **Secrets (hard; §11 + §14):** reuse `app.llm.scrub` + `app.secrets.scrub` + `app.secrets.safe_subprocess_env`; `RedactSensitiveHeadersMiddleware`/`RedactFilter` preserved; Logfire `ScrubbingOptions` extra patterns; **BYOK key never logged; `LOGFIRE_TOKEN` never logged; token read from env inside observability only, not in `Settings`/`app.state`; `.logfire/` + `.env` not committed.**

**Setup:** `.env.example` placeholder names only (no secrets). `LOGFIRE_TOKEN` (env only) for sending to Pydantic Logfire; `LOGFIRE_SEND_TO_LOGFIRE=if-token-present` default / `false` local; `LOGFIRE_ENABLED`/`UPGRADE_PILOT_OBSERVABILITY_ENABLED`; `LOGFIRE_ENVIRONMENT`; `LOGFIRE_SERVICE_NAME=upgrade-pilot`; `LOGFIRE_SERVICE_VERSION`; `LOGFIRE_CONSOLE`; `LOGFIRE_DATA_DIR=.logfire`; `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS=false`; `UPGRADE_PILOT_INSTRUMENT_PYDANTIC`/`..._SYSTEM_METRICS`; optional LangSmith bridge envs; OTLP passthrough `OTEL_EXPORTER_OTLP_*`. `.logfire/` git-ignored. Full env table + testing note (`send_to_logfire=False`, `logfire.testing.capfire`, `force_flush`): [`backend/README.md`](backend/README.md#observability-appobservability-pydantic-logfire-spec-14-additive-offline-safe).

---

## Verification (TDD; verify before claiming done)

```bash
# Backend (run from backend/; Python 3.15 + uv)
cd backend
uv sync --extra native                 # full suite; `uv sync` for core-only (2 LLM tests need `native`)
uv run pytest -q -m 'not network'      # offline full suite
uv run pytest -q                       # + @pytest.mark.network (requires configured package index)
uv run ruff check .                    # lint
uv run ruff format --check .           # format check
# optional native LLM providers: uv sync --extra native

# Frontend (run from frontend/)
cd ../frontend
npm install
npm test                               # vitest run
npm run build                          # tsc -b && npm run lint && vite build
npm run lint                           # eslint .
```

`@pytest.mark.network` tests require access to the configured package index; offline runs use `-m 'not network'`. E2E uses **real local git + `uv` + pytest + LangGraph + artifacts** on generated local fixtures (offline) + network-tagged real Pydantic variant. Current verified counts are recorded in [`docs/handoff.md`](docs/handoff.md). No silent failure; failures reported honestly.

---

## Repository layout & contributing

See [`AGENTS.md`](AGENTS.md) + [`docs/AGENTS.md`](docs/AGENTS.md). **TDD**; frequent local commits; **no silent anything**; verify (`uv run pytest -q`, `uv run ruff check .`, `ruff format`, frontend build); honest reporting. **No remote ops, no push/merge/PR, no history rewrite. Local repo only.** `docs/spec.md` is **locked** (do not change without explicit approval); update `docs/plan.md` + `docs/handoff.md` after every major task; no `.superpowers`/scratch; docs/ holds only `spec.md`,`plan.md`,`handoff.md`,`AGENTS.md`.

- [`docs/spec.md`](docs/spec.md) — locked spec (authority)
- [`docs/plan.md`](docs/plan.md) — task plan + rulings
- [`docs/handoff.md`](docs/handoff.md) — progress ledger + next task
- [`backend/README.md`](backend/README.md) — backend
- [`frontend/README.md`](frontend/README.md) — frontend
