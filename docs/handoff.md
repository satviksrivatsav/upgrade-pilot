# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot`  
**Branch:** `dev`  
**Code HEAD:** `100db9e` + this docs update  
**Status:** Tasks 1–24 complete; Task 24 docs-only, no code/contract changes. Locked `docs/spec.md` unchanged; local commits only; no remote ops.

## Task 23 — End-to-end fixture repositories

- `backend/tests/e2e/test_e2e.py`: real local git + `uv` + pytest + LangGraph + artifacts, no network in offline tests.
- Generated local pure-Python wheels + local wheelhouse provide offline fixture variant; no new static `backend/tests/fixtures/` needed.
- Proven scenarios: tiny uv app; upgrade 1→2 and downgrade 2→1; original test bytes/original checkout intact; no regressions; gate1/gate2 + pre-existing proceed; pre-existing red→`success-with-warnings`; `migration.patch` applies to base; `git format-patch`; committed+sidecar `evidence.json` + `migration-report.md`; N=2 retry→`needs-manual-review`.
- `@pytest.mark.network` real Pydantic `1.10.24`→`2.14.4` on configured index; requires-python/pin policy preserved; target-owned transitive add/drop allowed; unrelated version changes/removals rejected.
- Glue: real `_default_upgrade`; clean baseline `uv sync`; `Worktree` accepted by `app.uv`; uv lock committed; `settings` artifacts routing; clean `PYTHONPATH`; `uv lock --upgrade-package`; target-only resolution; installed target verified; no remote.
- Fresh review: spec + quality PASS; no Critical/Important. Minor deferred below; post-review Q1 unrelated-lock-removal fix added with failing test `test_upgrade_refuses_unrelated_lock_removal`.

## Task 24 — Docs

- Root `README.md` created (overview; scope/non-goals; architecture; quickstart run; config table; full HTTP API + SSE + events; pipeline; gates; verification; artifacts; LLM BYOK + env; worktree/git safety; uv mechanics; verify commands; contributing). `backend/README.md` filled (run; config; API; gates; pipeline; verification; uv; git; artifacts; evidence; knowledge; LLM; persistence; verify; package map; safety; secrets). `frontend/README.md` stock Vite template replaced (run; `VITE_API_BASE`; no CORS v1; commands; features; source layout; verify).
- No new `docs/` files; only 3 tracked + `docs/AGENTS.md`; `docs/spec.md` locked untouched; ledger `docs/plan.md`+`docs/handoff.md`. No ADRs. `executing-plans` w/o `.superpowers`; no merge/push/PR.
- Accuracy fixes found while verifying commands: `python-dotenv` not installed; `uv sync` strips non-declared extras; 2 LLM tests need `native` (`uv sync --extra native`); no CORS v1; `VITE_API_BASE` default `''`; `count_tokens` ~4-chars/token no hard dep; honest v1 mechanical-pipeline note.
- **Verify:** backend `uv sync` / `uv sync --extra native`; `uv run pytest -q` **482**; `uv run pytest -q -m 'not network'` **480 +2 desel**; `uv run pytest -q tests/e2e` **5**; `uv run ruff check .` clean; `uv run ruff format --check .` **126**; frontend `npm test` **35**; `npm run build` clean; `npm run lint` clean. pre-existing warnings remain (counts vary 59–61 backend / 19 e2e); no failures.
- **Ruling (Task 24):** see `docs/plan.md`. Cost if wrong: docs mirror verified behavior; counts session-recorded.

## Verification

- Backend full incl network: **482 passed**, 59 pre-existing deprecation warnings.
- Offline `uv run pytest -q -m 'not network'`: **480 passed, 2 deselected**. E2E `tests/e2e`: **5 passed**. (Full suite requires `uv sync --extra native`; 2 LLM tests need `langchain-openai`.)
- `uv run ruff check .`: clean; `uv run ruff format --check .`: **126 files formatted**.
- Frontend `npm test`: **35 passed**; `npm run build` + lint: clean (no frontend behavior changes).
- Baseline warnings about missing `backend/src` and FastAPI `on_event`/LangSmith deprecations remain.

## Deferred minors

- Synthetic `demo-package` offline variant; Pydantic v1→v2 itself network-tagged.
- `upgrade_fn` default changed `None`→real `_default_upgrade` when `apply_fn` isn't injected; extra uv-lock commit.
- `git add -A` doesn't exclude `.venv` for projects that don't gitignore it; already-at-target no-op not separately evented.
- `PYTHONPATH` applies to all checks; `python` itself remains inherited; `_hash_test_files` can see `.venv` test files, though git-aware originals protection remains authoritative.
- Injected `emit_fn` receives `settings`; `app.uv.as_worktree_path` has a local type suppression.
- Empty-plan pure dependency bump emits warning→`success-with-warnings`; no per-modification evidence added for lockfile-only changes (existing Task-15 behavior).
- Review minors on test naming/order, single-commit TDD nonverifiability, `format-patch` presence vs `git am`, reject-cancel e2e (covered by Task 18) are recorded, not hidden.

## Rulings

**Task 23:** real local e2e over mocks; generated offline fixtures; no locked contracts; target-only uv resolution; no silent no-op/failure. Cost if wrong: network variant requires package index; synthetic offline variant doesn't prove real Pydantic offline; custom graph injections must accept additive kwargs.

## Final review (Task 24, fresh subagent on `git diff af35fce..44e84b5`)

**Pass; no Critical/Important.** Requirement coverage + honest v1 + accuracy + no-new-files + no-spec-change + verification all confirmed; independently re-ran `uv run pytest -q` **482**, `-m 'not network'` **480+2**, `tests/e2e` **5**, ruff check+format **126**, `npm test` **35**, `npm run build`+`npm run lint` clean; `git diff 100db9e..44e84b5 -- docs/spec.md` empty; tree clean; no `.superpowers`. 

**Deferred minors (recorded, not fixed; docs-only):** 
1. `GET /repos/{id}/checks` returns `{"repo_id","available_checks"}` (not bare `CheckKind[]`); 
2. `GET /runs/{id}/evidence` returns `{"run_id","evidence":[…],"evidence_path"}` wrapping `evidence.json`, not raw `evidence.json`; 
3. `GET /libraries/{dep}/versions` `index` = `UV_DEFAULT_INDEX`/`UV_INDEX_URL`+PyPI default, not `pyproject.toml` (upgrade still uses project index); 
4. `uv-failed`→`uv-upgrade-failed`; migration-caused→NMR never silent; 
5. `mypy/pyright` kind `typecheck` discovered but runner executes `mypy`; skipped-if-absent at kind level; 
6. `GET /repos/{id}/libraries`/`POST /repos/inspect` `libraries` is `list[str]` names; already-at-target/extras flags on `app.uv.Dependency`, not endpoint payload; 
7. `app.api` v1 doesn't inject `configurable.llm`; `app.llm` injection available, pipeline mechanical; 
8. `app.llm.structured(output_schema,…)` async; `method=`; 
9. `app.gitwork.cleanup(run_id,repo,…)`; 
10. per-repo `flock` + `RunStore` lock; worktree `<TMP_ROOT>/upgrade-pilot/<run_id>`; 
11. frontend `npm run build`=`tsc -b && npm run lint && vite build`, `lint`=`eslint .`; 
12. `docs/AGENTS.md` root-clean list predates Task-24 `README.md` (ruling recorded); 
13. run-on density in handoff/rulings; `X-Llm-Api-Key`/`app.llm` scrub effect; harmless. 

`Final: review clean (fresh subagent); minors ledgered.`

## Next task

None — all 24 tasks complete. Task 24 docs-only; reviewable local commits on `dev`; no remote ops; `docs/spec.md` locked unchanged.

`Task 23: complete (commits d354faf..100db9e, review clean; minors recorded above)`

`Task 24: complete (commits af35fce..44e84b5, review clean)`
