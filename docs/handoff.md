# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD (code):** `d262978` (Task 1 committed; planning `1acfc6f`) (no remote ops; no push/merge/PR; no history rewrite).
**Verify (baseline):** backend `622 passed` (612 + 10 monorepo Task 1); `uv run ruff check .` + `ruff format --check .` clean; frontend `npm test` **35/35**, `npm run lint` clean, `npm run build` ✓. `docs/spec.md` §1–§14 byte-identical + §15 appended; no locked-contract change.

## Current body of work — Monorepo support (IN PROGRESS)

Monorepo support per the user's explicit approval. Task 1 done; Tasks 2–5 remain.

- **Plan:** `docs/plan.md` — Tasks 1–5. Task 1 complete (sub-repo discovery/validation + schemas). Tasks 2–5 remaining: `POST /repos/inspect` mono_repo flag → `/runs` sub-repo propagation → frontend "Mono repo" toggle → e2e/docs/final verify + invariants.
- **Spec:** `docs/spec.md` — §1–§14 byte-identical (untouched); §15 "Monorepo support" appended (UI toggle, sub-repo discovery for pyproject.toml+uv.lock, `RepoInspectRequest.mono_repo`, `RepoInfoResponse.mono_repo`/`sub_repo_path`, git root stays repo for git ops, uv ops target sub-repo, non-goals).
- **Interfaces built (Task 1):** `RepoInspectRequest.mono_repo: bool = False`; `RepoInfoResponse.mono_repo: bool = False`, `sub_repo_path: str = ""`; `find_sub_repo(root) -> Path | None`; `validate_monorepo(path, mono_repo=False) -> RepoInfo`; `inspect_repo(path, mono_repo=False)`. `RepoInfo` dataclass unchanged; `mono_repo`/`sub_repo_path` carried on `RepoInfoResponse` + per-`repo_id` record.

**Next task:** Task 2 — `POST /repos/inspect` accepts `mono_repo`, stores `sub_repo_path`/`mono_repo` per `repo_id`, returns them in `RepoInfoResponse`; `GET /repos/{id}/libraries` and `GET /libraries/{dep}/current` use stored resolved path. Tests (TDD red first).

**Ledger:**
- Task 1: complete (commits 1acfc6f..d262978, review clean). Backend: schemas + `validate.py` sub-repo discovery/validation + `selection.py` wire; 8 new tests, all pass; ruff check + format clean; full backend suite 622 passed. No remote ops.

