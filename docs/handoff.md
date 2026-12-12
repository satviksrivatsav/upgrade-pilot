# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD (code):** `fc09c7b` (Task 2 committed; planning `1acfc6f`, Task 1 `d262978`) (no remote ops; no push/merge/PR; no history rewrite).
**Verify (baseline):** backend `627 passed` (622 + 5 Task 2); `uv run ruff check .` + `ruff format --check .` clean; frontend `npm test` **35/35**, `npm run lint` clean, `npm run build` ✓. `docs/spec.md` §1–§14 byte-identical + §15 appended; no locked-contract change.

## Current body of work — Monorepo support (IN PROGRESS)

Monorepo support per the user's explicit approval. Tasks 1–2 done; Tasks 3–5 remain.

- **Plan:** `docs/plan.md` — Tasks 1–5. Tasks 1–2 complete (sub-repo discovery/validation + schemas; `POST /repos/inspect` mono_repo flag). Tasks 3–5 remaining: `/runs` sub-repo propagation → frontend "Mono repo" toggle → e2e/docs/final verify + invariants.
- **Spec:** `docs/spec.md` — §1–§14 byte-identical (untouched); §15 "Monorepo support" appended.
- **Interfaces built (Tasks 1–2):** `RepoInspectRequest.mono_repo: bool = False`; `RepoInfoResponse.mono_repo: bool = False`, `sub_repo_path: str = ""`; `find_sub_repo(root) -> Path | None`; `validate_monorepo(path, mono_repo=False) -> RepoInfo`; `inspect_repo(path, mono_repo=False)`; `repos_inspect` passes `req.mono_repo`, stores `mono_repo`/`sub_repo_path` per `repo_id`, returns them in `RepoInfoResponse`. `GET /repos/{id}/libraries` and `GET /libraries/{dep}/current` use `rec["path"]` (sub-repo when mono). `RepoInfo` dataclass unchanged.

**Next task:** Task 3 — propagate resolved sub-repo path through `POST /runs` (reuse stored `rec["path"]` for current_version/check_already_at_target/discover_checks; git worktree stays at root). Tests (TDD red first).

**Ledger:**
- Task 1: complete (commits 1acfc6f..d262978, review clean). Backend: schemas + `validate.py` sub-repo discovery/validation + `selection.py` wire; 8 new tests, all pass; ruff check + format clean; full backend suite 622 passed.
- Task 2: complete (commits d262978..fc09c7b, review clean). `POST /repos/inspect` accepts `mono_repo`, stores/returns `mono_repo`/`sub_repo_path`; existing libraries/current endpoints reuse resolved path; 5 new tests, all pass; full backend suite 627 passed. No remote ops.

