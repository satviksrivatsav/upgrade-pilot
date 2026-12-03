# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot`  
**Branch:** `dev`  
**Code HEAD:** `100db9e` + this docs update  
**Status:** Tasks 1–23 complete; Task 24 not started. Locked `docs/spec.md` unchanged; no contracts changed; local commits only; no remote ops.

## Task 23 — End-to-end fixture repositories

- `backend/tests/e2e/test_e2e.py`: real local git + `uv` + pytest + LangGraph + artifacts, no network in offline tests.
- Generated local pure-Python wheels + local wheelhouse provide offline fixture variant; no new static `backend/tests/fixtures/` needed.
- Proven scenarios: tiny uv app; upgrade 1→2 and downgrade 2→1; original test bytes/original checkout intact; no regressions; gate1/gate2 + pre-existing proceed; pre-existing red→`success-with-warnings`; `migration.patch` applies to base; `git format-patch`; committed+sidecar `evidence.json` + `migration-report.md`; N=2 retry→`needs-manual-review`.
- `@pytest.mark.network` real Pydantic `1.10.24`→`2.14.4` on configured index; requires-python/pin policy preserved; target-owned transitive add/drop allowed; unrelated version changes/removals rejected.
- Glue: real `_default_upgrade`; clean baseline `uv sync`; `Worktree` accepted by `app.uv`; uv lock committed; `settings` artifacts routing; clean `PYTHONPATH`; `uv lock --upgrade-package`; target-only resolution; installed target verified; no remote.
- Fresh review: spec + quality PASS; no Critical/Important. Minor deferred below; post-review Q1 unrelated-lock-removal fix added with failing test `test_upgrade_refuses_unrelated_lock_removal`.

## Verification

- Backend full incl network: **482 passed**, 59 pre-existing deprecation warnings.
- Offline `uv run pytest -q -m 'not network'`: **480 passed, 2 deselected**.
- `uv run ruff check .`: clean; `uv run ruff format --check .`: **126 files formatted**.
- Frontend `npm test`: **35 passed**; `npm run build` + lint: clean (no frontend changes).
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

## Next task

**Task 24 — Docs**: `README.md`, `docs/`, `backend/README.md`, `frontend/README.md`; run/config/API/pipeline/gates/verification/artifacts/LLM env/worktree safety/non-goals; verify commands; update ledger; commit locally. Do not edit locked `docs/spec.md`.

`Task 23: complete (commits d354faf..100db9e, review clean; minors recorded above)`
