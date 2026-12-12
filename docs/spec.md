# UpgradePilot — Locked Specification

Status: **locked** (from grilling session, 2026-11-27). This spec is the binding authority; the implementation plan argues from it.

## 1. What we're building

A **standalone service** (FastAPI backend + React/TS frontend, built in `upgrade-pilot/`, stock scaffold) that upgrades **one dependency at a time in a local Python `uv` project**, producing a **reviewable git patch + verification report**.

- **General dependency upgrade** (not Pydantic-only); Pydantic v1→v2 is an example.
- **Upgrade *and* downgrade**, with a confirmation modal.
- **No PR opening, no merging, no pushing, no cloning. Local repo only.**
- **Stop at reviewable git patch.**

## 2. Inputs & version selection flow

1. **Pick local repo path** → validated: is git, uv-managed Python, has local branches, **clean working tree** (no uncommitted/untracked files), clear errors.
2. **Pick a local base branch** (local branches only; default: the currently checked-out branch when available, else a local `main`/other local branch) → the run is based on that selected branch (never hardcoded to `main`).
3. **Pick library** from declared deps (`pyproject.toml` + `uv.lock`, all groups; extras marked; already-at-target marked).
4. **Current version auto-fetched** (lockfile + manifest, validated); **no manual current input**.
5. **Target** = **dropdown of fetched available versions** (project's configured package index) **+ manual-entry option** (validated); **no clone URLs**.
6. **Confirmation modal labels upgrade vs. downgrade** → confirm starts run.

## 3. Pipeline (exact order)

`Validate Repository` → `Create Baseline` → `Supervisor: Plan Investigation` →
**parallel** `Release Researcher` ∥ `Repository Analyst` → `Impact Analyst` →
**Sufficient Evidence?** (bounded loop **N=2** → `Request More Evidence` → Supervisor; request types: research/rescan/re-analyze/clarify; **gaps flagged**; **unresolved usages count as gaps**; user can attest; at bound: proceed-with-flagged-gaps OR `needs-manual-review`, **never silently `sufficient`**) →
`Generate Migration Plan` → **🔒 GATE 1: Pre-Migration Report** (= diagram K; + separate **pre-existing-failures modal**) →
`Migration Engineer` → `Verification Engineer` →
**Tests & Checks Pass?** → *no* → **Retry Budget Left?** (**N=2/stage**, configurable; `Analyze Failures` = Verification Engineer; only **migration-caused** consumes budget; flaky re-run once; **auto retries, no per-retry gate**; incremental; **commit per attempt**; keep **best-verified** attempt; exhausted → **`needs-manual-review`**, never `success`; human can extend/re-trigger) →
*yes* → **🔒 GATE 2: Post-Patch** (after verification passes) → `Generate Final Report` → **Reviewable Git Patch**.

- Reject at either gate → **Cancelled**. Pre-existing-failure modal: **abort→Cancelled / proceed→continue**.
- **Statuses:** `success` · **`success-with-warnings`** · `needs-manual-review` · `cancelled` · error.
- Two human-approval gates total. **No per-retry approval.**

## 4. Agents (LangGraph; typed Pydantic state; checkpointed; supervisor-routed)

**Supervisor** owns bounded loops + routing. **Release Researcher**, **Repository Analyst**, **Impact Analyst**, **Migration Engineer**, **Verification Engineer**.

Contracts:

- **Release Researcher**: in `{dep, from_version, to_version, direction}` → `{breaking_changes[], citations[], api_diff, gaps}`.
- **Repository Analyst**: in `{repo_path, dep, baseline}` → `{usages[](file,line,symbol,kind,confidence,unresolved), reexports, dynamic_usages, project_layout, checks_present[]}`.
- **Impact Analyst**: in both above → `{impact_map[](breaking_change→usages→proposed_fix), severity, confidence, sufficient, gaps}`.
- **Migration Engineer**: in `{plan, worktree, retry_feedback}` → `{applied_changes[], commits[], tests_added[], notes}`.
- **Verification Engineer**: in `{worktree, baseline, checks, toggles}` → `{per_check_results[], passed, failure_analysis[](classification,suggested_fix), regressions_vs_baseline, pre_existing, attempts}`.

## 5. Knowledge sourcing & evidence (Q4/Q12 + QA8)

- Sources: **official migration guide + changelog + release notes**, **cross-checked against mechanical API diff** (current vs. target wheels; AST; exports; type stubs; signatures; defaults; deprecations/removals).
- **Mechanical + verification outrank prose**; **conflicts surfaced**; **no-official-guide fallback** (changelog + diff + signature-change inference); **no LLM-memory-as-evidence**; hypotheses verified.
- **Citations**: `{url_or_path, kind, version, snippet, accessed_at}`. Offline → cached/local flagged.
- **Sufficiency**: cited source + exact version range + mechanical diff + mapped usages + proposed fix + verification plan; **Impact Analyst judges**, Supervisor routes. **Separate from post-apply verification.**
- **Per-modification evidence**: `{breaking_change, citation, usage(file:line,symbol), confidence, before→after, why_safe, tests_added, verification_result}`; **JSON + markdown**; branch + run artifacts; **also on `needs-manual-review`**.

## 6. Usage mapping (Q7)

**AST + symbol resolution + text-search sweep**; re-exports/aliases handled; **unresolvable/dynamic usages surfaced to user with confidence labels — never silently skipped; user decides; count as gaps**; false positives flagged, not hidden.

## 7. Verification & success (Q3/Q8/Q11/Q11.1 + toggles)

- **Baseline** on the unmodified selected local base branch in a worktree; run checks; record results.
- **Original test suite byte-identical** (existing tests never modified/deleted); **pass on target**; **no regressions vs. baseline**; baseline-green stays green.
- **Q11**: pre-existing listed + warning label; **not blocking**; **not counted as regression**; accurate reporting; we are responsible; never hidden/disclaimed.
- **Pre-existing-failures modal** (warn list; abort→cancel; proceed→continue); **persistent warning label always**; proceeding yields **`success-with-warnings`**.
- **Toggle: require original-suite-green-after** (c-strict); **toggle: add-tests** (**add *new* test files only**, migration-caused, flagged; **needs relevant runner on**; originals always byte-identical); **checks auto-discovered**; **conditional toggles shown only for detected tools**.
- Checks: **pytest + `mypy`/`pyright` + `ruff` + lint/format**, **run if present, skipped if absent**; clean `uv sync` env; original tests unmodified hard requirement.
- **Failure classification**: migration-caused vs. pre-existing (baseline) vs. flaky vs. unrelated; **only migration-caused consumes retry budget**; flaky re-run once.

## 8. Patch output (QA10)

- New **worktree branch**; **`git format-patch` + plain `.patch`**; **`migration-report.md` + `evidence.json`** committed + sidecar copy; **per-attempt commits retained**; **persistent warning label**; originals byte-identical proven; **stop at patch**.

## 9. Isolation & git safety (Q6/QA5)

- `git worktree` off the **selected local base branch**; **clean working tree** required; **no push, no merge, no history rewrite**; original checkout untouched.
- Branch `upgrade-pilot/<dep>-<from>-to-<to>-<runid>`; worktree under temp; per-repo lock; keep worktree+branch for review; cleanup on request; no remote fetch (unless configured).

## 10. uv mechanics (QA7/QA12)

- `uv sync` clean `.venv` in worktree; **upgrade only named dep** (`uv lock --upgrade-package X`); **don't re-resolve unrelated packages**; **preserve `requires-python` / `.python-version`**; **preserve existing pin policy**; regenerate + commit `uv.lock`; verify original + target versions actually installed; project's configured index; no required network beyond package install; root member; chosen group; note workspace limitation.

## 11. Service architecture (QA1–QA4 + QA6 + QA2)

- **LangGraph**; FastAPI + React; **background job + SSE**; **one active run per repo**; **no auth v1**; **persisted approvals, no timeout**; **SQLite run store** + disk artifacts + checkpoints + resume; **single-user local service**.
- **Provider-agnostic LLM**; env-configured; **per-agent model override**; **structured output**; retry w/ backoff; **token caps**; **secrets scrubbing**; no secrets in prompts/artifacts.

## 12. Non-goals for now

No clone URLs; no remote ops; no PR/merge; no auth; no Pydantic-only mode; no non-uv Python; no auto-add current-version typing; no silent anything.

## 13. Assumptions (unless objected)

- **Trust model**: running checks executes repo + dependency code in worktree; no extra sandbox v1; no network restriction beyond package install; secrets scrubbed.
- LLM provider chosen by operator; independent of design.
- Frontend layout/components are implementation.

## 14. Observability (Logfire)  [amendment 2026-12-05; §1–§13 unchanged]

A **backend observability layer** is added using **Pydantic Logfire** (`logfire`, OpenTelemetry-backed). No API contract, pipeline order, status, gate, contract, `app.llm` output, secrets rule, or no-silent-anything rule changes; purely additive.

- **Scope**: backend `app` service (`app.main`/`app.api` + background pipeline `app.graph` + provider-agnostic `app.llm` + `app.db` + `app.gitwork` + `app.uv` + `app.checks`). Frontend instrumentation is a non-goal. Single-user local service stays.
- **Three pillars**: structured **logs**, **traces/spans**, **metrics**.
- **Configure once** at process start (`app.main.create_app`/`app.api.create_api_app` startup) before any `instrument_*`. **Optional + offline-safe no-op** when disabled or no token; **instrumentation failure never breaks a request or run** (caught + logged, never swallowed silently); works with no network.
- **Logs — all important steps in API**: every `app.api` endpoint logs start + outcome + failure (incl. `/health`, `POST /repos/inspect`, `GET /repos/{id}/checks`, `GET /repos/{id}/libraries`, `GET /libraries/{dep}/versions`, `GET /libraries/{dep}/current`, `POST /runs`, `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/events` SSE, `POST /runs/{id}/approvals`, `POST /runs/{id}/pre-existing`, `POST /runs/{id}/cancel`, `POST /runs/{id}/retry`, `GET /runs/{id}/artifacts`, `GET /runs/{id}/evidence`, `GET /runs/{id}/patch`); validation failures; **one-active-per-repo** lock acquire/reject; `run.created`; background `_drive` start/end; `_harvest`; `_build`; `__interrupt__`→`gate.requested`; `gate.resumed`; **approvals persisted**; pre-existing **abort→cancelled/proceed→continue**; cancel; retry retrigger; artifacts served; SSE open/replay/live/close; `run.completed`; `run.cancelled`; `run.error`. Also logs for **all important pipeline steps** (`app.graph` nodes, retry loop, gates) and **uv/git/check subprocess** steps. Structured attributes (`run_id`, `repo_path`, `dep`, `from_version`, `to_version`, `direction`, `gate`, `decision`, `status`, `kind`, ...); **not f-strings**; `logfire.exception` on errors; re-raise.
- **LLM call observability** (`app.llm`, provider-agnostic; native OpenAI/Anthropic/Google + universal OpenAI-compatible + `.with_fallbacks` + `FakeChatModel` + `complete` + `complete_sync` + `structured` + `retry_async`; `app.llm.factory` stays sole provider instantiator; **`app.llm` contracts/outputs unchanged**; no model identity added to app outputs): a span per LLM call + per retry attempt + per `structured` wrapper + per retry/fallback; attributes incl. provider/system, model, agent, operation, structured method/schema, `max_tokens`, temperature, message count, **token usage (input/output/total)**, duration, status, error type, retry attempt, retryable, fallback, run correlation; **OpenTelemetry GenAI semconv** names where applicable (`gen_ai.*`); **no secrets**; BYOK key never logged; prompts/completions capture **opt-in, scrubbed, default off**; token usage `unknown` when provider omits (never fabricated).
- **Metrics**: HTTP request count + latency + status/error; active-runs; run lifecycle; gate; pre-existing; retry/attempt; verification; **LLM calls/errors/retries/fallbacks/structured; LLM latency; LLM input/output/total token usage**; optional system metrics. `logfire.metric_counter` / `metric_histogram` / `metric_gauge`; `upgrade_pilot.*` + `gen_ai.*`; **low-cardinality metric attributes only** (no `run_id`/raw text on metrics); bounded sizes.
- **Tracing**: run-id correlation; trace-context propagation; nested spans (api → `_drive` → graph node → llm → provider); SSE + `app.db.append_event` model unchanged; `asyncio.CancelledError` not swallowed; cancellation/error paths still emit logs + close spans + metrics.
- **Secrets (hard; locked §11 + Task-22 style)**: reuse `app.llm.scrub.scrub/scrub_secrets/scrub_identity/scrub_messages`, `app.secrets.scrub`, `app.secrets.safe_subprocess_env`; existing `app.llm.middleware.RedactSensitiveHeadersMiddleware`/`RedactFilter` ordering preserved; Logfire `ScrubbingOptions` extra patterns (`*_KEY`,`*_TOKEN`,`*_SECRET`,`authorization`,`x-api-key`,`x-llm-api-key`,`api_key`,`password`,`.env`,connection strings); sensitive-header redaction; never log secrets; `send_to_logfire=False` in tests; `logfire.testing.capfire`.
- **Config**: `LOGFIRE_TOKEN` (env only; never committed/logged; not an LLM key), `LOGFIRE_ENVIRONMENT`, `LOGFIRE_SERVICE_NAME` (`upgrade-pilot`), `LOGFIRE_SERVICE_VERSION`, `LOGFIRE_SEND_TO_LOGFIRE` (`if-token-present` default; `false` in tests), `LOGFIRE_CONSOLE`, observability enabled flag, `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS` (default false), OTLP env passthrough; **additive `Settings`**; token read from env inside observability (not stored as LLM key; nothing secret in `app.state`); `.logfire` not committed; no remote-ops change; **no new required network** (observability optional; `no silent anything` — instrumentation errors logged).
- **TDD**; `uv run pytest -q`; `uv run ruff check .`; `ruff format`; no locked-contract change; no remote ops.

## 15. Monorepo support

A local git repo may contain a backend/Python sub-repo in a subdirectory with its own `pyproject.toml` + `uv.lock` (a uv-managed Python project), while the git root itself is not uv-managed. Root-only validation (`validate_repo`) then fails. UpgradePilot supports finding and validating that sub-repo so a run targets it.

### 15.1 UI toggle

The repo-picker panel gains a **Mono repo** toggle (off by default). When enabled:

1. User enters the git root path of the monorepo.
2. On Inspect, the backend searches subdirectories of the git root for a uv-managed Python project — a directory containing both `pyproject.toml` and `uv.lock` — prefers a backend/Python code sub-repo, validates that sub-repo (clean working tree, local branches, uv-managed), and returns it as the target.
3. The run targets the discovered sub-repo for uv/pyproject operations while the git root remains the repo for git operations (worktree off the selected base branch).

### 15.2 Contract changes

`RepoInspectRequest` gains an optional `mono_repo: bool` field (default `false`, `extra=forbid` preserved).

`RepoInfoResponse` gains two optional fields:
- `mono_repo: bool` — whether sub-repo discovery was used (`false` when not).
- `sub_repo_path: str` — absolute resolved path of the discovered sub-repo (`""` when not).

All other fields unchanged; no endpoint added or removed; no pipeline, status, gate, or contract change.

### 15.3 Backend behaviour

- When `mono_repo=false`: behaviour unchanged — validate at the git root exactly as before (`validate_repo`).
- When `mono_repo=true`:
  1. Resolve the git root via `git rev-parse --show-toplevel`.
  2. Search immediate subdirectories of the root (not recursive infinite search) for directories containing both `pyproject.toml` and `uv.lock`.
  3. Prefer a backend/Python code sub-repo (e.g. a `backend/` or `python/` directory, or any directory whose declared project name suggests the backend service); if exactly one candidate exists, use it; if multiple, return an error asking the user to disambiguate (no silent arbitrary pick).
  4. Validate the sub-repo as a uv-managed git project: clean working tree (on the sub-repo), local branches available, `pyproject.toml` + `uv.lock` present at the sub-repo root.
  5. Return `RepoInfoResponse` with `path` = the sub-repo path, `mono_repo=true`, `sub_repo_path` = the sub-repo path (and `path`/`id`/branches/etc. from the sub-repo validation).
- The git root remains the repo for git operations (worktree off base branch); uv/pyproject/dependency operations target the discovered sub-repo.
- `/runs` uses the resolved repo path (sub-repo when `mono_repo=true`) for validation/current-version/uv ops; the git repo stays the root. `repo_id`-based runs reuse the stored resolved path.

### 15.4 Non-goals

- No recursive/infinite subdirectory search (bounded to immediate subdirectories; optionally one level deep but no unbounded recursion).
- No clone URLs; no remote fetch/clone; local repo only.
- No automatic multi-sub-repo selection or merging; single sub-repo per run.
- Clean working tree still required on the discovered sub-repo.
- No change to §1–§14; purely additive.

