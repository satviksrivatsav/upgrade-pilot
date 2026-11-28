# UpgradePilot — Locked Specification

Status: **locked** (from grilling session, 2026-11-27). This spec is the binding authority; the implementation plan argues from it.

## 1. What we're building

A **standalone service** (FastAPI backend + React/TS frontend, built in `upgrade-pilot/`, stock scaffold) that upgrades **one dependency at a time in a local Python `uv` project**, producing a **reviewable git patch + verification report**.

- **General dependency upgrade** (not Pydantic-only); Pydantic v1→v2 is an example.
- **Upgrade *and* downgrade**, with a confirmation modal.
- **No PR opening, no merging, no pushing, no cloning. Local repo only.**
- **Stop at reviewable git patch.**

## 2. Inputs & version selection flow

1. **Pick local repo path** → validated: is git, has `main`, **clean**, uv-managed Python, clear errors.
2. **Pick library** from declared deps (`pyproject.toml` + `uv.lock`, all groups; extras marked; already-at-target marked).
3. **Current version auto-fetched** (lockfile + manifest, validated); **no manual current input**.
4. **Target** = **dropdown of fetched available versions** (project's configured package index) **+ manual-entry option** (validated); **no clone URLs**.
5. **Confirmation modal labels upgrade vs. downgrade** → confirm starts run.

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

- **Baseline** on unmodified `main` in worktree; run checks; record results.
- **Original test suite byte-identical** (existing tests never modified/deleted); **pass on target**; **no regressions vs. baseline**; baseline-green stays green.
- **Q11**: pre-existing listed + warning label; **not blocking**; **not counted as regression**; accurate reporting; we are responsible; never hidden/disclaimed.
- **Pre-existing-failures modal** (warn list; abort→cancel; proceed→continue); **persistent warning label always**; proceeding yields **`success-with-warnings`**.
- **Toggle: require original-suite-green-after** (c-strict); **toggle: add-tests** (**add *new* test files only**, migration-caused, flagged; **needs relevant runner on**; originals always byte-identical); **checks auto-discovered**; **conditional toggles shown only for detected tools**.
- Checks: **pytest + `mypy`/`pyright` + `ruff` + lint/format**, **run if present, skipped if absent**; clean `uv sync` env; original tests unmodified hard requirement.
- **Failure classification**: migration-caused vs. pre-existing (baseline) vs. flaky vs. unrelated; **only migration-caused consumes retry budget**; flaky re-run once.

## 8. Patch output (QA10)

- New **worktree branch**; **`git format-patch` + plain `.patch`**; **`migration-report.md` + `evidence.json`** committed + sidecar copy; **per-attempt commits retained**; **persistent warning label**; originals byte-identical proven; **stop at patch**.

## 9. Isolation & git safety (Q6/QA5)

- `git worktree` off **`main`**; **clean main** required; **no push, no merge, no history rewrite**; original tree untouched.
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
