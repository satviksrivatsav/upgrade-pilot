# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD (code):** `a0cf41c` + CORS `90ccf1d..a5ab98e` (no remote ops; no push/merge/PR; no history rewrite).
**Verify (baseline):** backend `612 passed` (609 + 3 CORS); `uv run ruff check .` + `ruff format --check .` clean; frontend `npm test` **35/35**, `npm run lint` clean, `npm run build` ✓. `docs/spec.md` §1–§14 locked + §14 Observability appended; no locked-contract change.

## Current body of work — Monorepo support (NOT started)

The next feature is **monorepo support** per the user's explicit approval. No implementation has been done yet for this feature; no HEAD/commit exists for it.

- **Plan:** `docs/plan.md` — replaces the old observability plan (Tasks 1–11 complete). New Tasks 1–5: backend sub-repo discovery/validation → `POST /repos/inspect` mono_repo flag → `/runs` sub-repo propagation → frontend "Mono repo" toggle → e2e/docs/final verify + invariants.
- **Spec:** `docs/spec.md` — §1–§14 byte-identical (untouched); §15 "Monorepo support" appended (UI toggle, sub-repo discovery for pyproject.toml+uv.lock, `RepoInspectRequest.mono_repo`, `RepoInfoResponse.mono_repo`/`sub_repo_path`, git root stays repo for git ops, uv ops target sub-repo, non-goals).
- **Baseline for this feature:** post-plan + CORS done; spec §1–§14 locked + §15 added; no monorepo implementation yet.

**Next task:** Task 1 — backend: add `mono_repo`/`sub_repo_path` to schemas; sub-repo discovery + validation in `validate.py`; tests (TDD red first).

**Ledger:** no `Task N: complete` entries yet for the monorepo feature. Append `Task N: complete (commits <base7>..<head7>, review clean)` after each task. No remote ops.
